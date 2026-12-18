"""Builds the process-wide broker from environment settings."""

from __future__ import annotations

from functools import lru_cache

from config import settings
from trust_broker.broker import TrustBroker
from trust_broker.catalogue import build_bundled_catalogue
from trust_broker.db import Database
from trust_broker.identity import MIN_SECRET_BYTES


class NotConfiguredError(RuntimeError):
    """A required Trust Broker setting is missing."""


def signing_secret() -> bytes:
    key = settings.trust_broker_signing_key.encode()
    if len(key) < MIN_SECRET_BYTES:
        raise NotConfiguredError(
            "TRUST_BROKER_SIGNING_KEY is not set or is shorter than 32 characters. "
            "Generate one with: python -m trust_broker keygen"
        )
    return key


@lru_cache(maxsize=1)
def get_broker() -> TrustBroker:
    """The broker for this process, backed by the configured SQLite file."""
    return TrustBroker(
        build_bundled_catalogue(),
        db=Database(settings.trust_broker_db),
        signing_secret=signing_secret(),
    )
