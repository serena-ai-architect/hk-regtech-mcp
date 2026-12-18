"""Agent credentials ("Know Your Agent").

A credential binds three things: which agent is calling, which human or system
principal it acts for, and which credential epoch it was issued under. The
registry bumps the epoch when an agent is suspended, retired or rotated, which
invalidates every credential issued before that moment.

Tokens are HMAC-SHA256 signed. That keeps this reference implementation free of
external services. A bank would replace this module with its own workload
identity (mTLS, OAuth 2.1 client credentials, or SPIFFE) and keep the same
claims.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from datetime import UTC, datetime, timedelta

from trust_broker.db import Clock, utc_now
from trust_broker.models import AgentClaims

DEFAULT_TTL = timedelta(hours=8)
MIN_SECRET_BYTES = 32


class CredentialError(Exception):
    """The credential is malformed, forged or expired."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class CredentialIssuer:
    def __init__(self, secret: bytes, clock: Clock = utc_now) -> None:
        if len(secret) < MIN_SECRET_BYTES:
            raise ValueError(f"Signing secret must be at least {MIN_SECRET_BYTES} bytes")
        self._secret = secret
        self._clock = clock

    @staticmethod
    def generate_secret() -> bytes:
        return secrets.token_bytes(MIN_SECRET_BYTES)

    def issue(
        self,
        agent_id: str,
        principal: str,
        epoch: int,
        ttl: timedelta = DEFAULT_TTL,
    ) -> tuple[str, AgentClaims]:
        """Sign a credential. Returns the token and the claims inside it."""
        claims = AgentClaims(
            agent_id=agent_id,
            principal=principal,
            epoch=epoch,
            expires_at=self._clock() + ttl,
            token_id=secrets.token_hex(8),
        )
        body = _b64(
            json.dumps(
                {
                    "agent_id": claims.agent_id,
                    "principal": claims.principal,
                    "epoch": claims.epoch,
                    "exp": claims.expires_at.timestamp(),
                    "jti": claims.token_id,
                },
                sort_keys=True,
            ).encode()
        )
        return f"{body}.{self._sign(body)}", claims

    def verify(self, token: str) -> AgentClaims:
        """Check signature and expiry.

        This does not check the epoch against the registry; the policy harness
        does that, because it needs the current record.

        Raises:
            CredentialError: If the token is malformed, forged or expired.
        """
        try:
            body, signature = token.split(".")
        except (ValueError, AttributeError) as exc:
            raise CredentialError("Credential is malformed") from exc
        expected = self._sign(body).encode()
        if not hmac.compare_digest(signature.encode("utf-8", "replace"), expected):
            raise CredentialError("Credential signature is not valid")
        try:
            data = json.loads(_unb64(body))
            claims = AgentClaims(
                agent_id=data["agent_id"],
                principal=data["principal"],
                epoch=int(data["epoch"]),
                expires_at=datetime.fromtimestamp(float(data["exp"]), UTC),
                token_id=data["jti"],
            )
        except (KeyError, ValueError, TypeError, OverflowError, OSError) as exc:
            raise CredentialError("Credential payload is malformed") from exc
        if claims.expires_at <= self._clock():
            raise CredentialError("Credential has expired")
        return claims

    @staticmethod
    def peek_agent_id(token: str) -> str | None:
        """Read the claimed agent id without trusting it. For logging rejected calls."""
        try:
            value = json.loads(_unb64(token.split(".")[0])).get("agent_id")
            return value if isinstance(value, str) else None
        except Exception:
            return None

    def _sign(self, body: str) -> str:
        return _b64(hmac.new(self._secret, body.encode(), hashlib.sha256).digest())
