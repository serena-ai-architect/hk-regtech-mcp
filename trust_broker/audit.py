"""Append-only, hash-chained audit log.

Each event stores the hash of the one before it, so editing or deleting a past
event breaks every hash after it. `verify_chain` recomputes the chain and
reports the first event that does not match.

The log records enough to reconstruct a call: who asked, on whose behalf, which
tool and arguments, which controls ran, what was decided, who approved, and what
came back (as a digest, not the content).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from trust_broker.db import Clock, Database, iso, utc_now
from trust_broker.models import AuditEvent

GENESIS_HASH = "0" * 64


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def digest(value: Any) -> str:
    """Stable SHA-256 digest of any JSON-serialisable value."""
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def _event_hash(fields: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(fields).encode()).hexdigest()


class ChainVerification(BaseModel):
    ok: bool
    events_checked: int
    first_bad_seq: int | None = None
    detail: str = ""


class AuditLog:
    def __init__(self, db: Database, clock: Clock = utc_now) -> None:
        self._db = db
        self._clock = clock

    def append(
        self,
        event_type: str,
        *,
        trace_id: str | None = None,
        agent_id: str | None = None,
        actor: str | None = None,
        tool: str | None = None,
        outcome: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> AuditEvent:
        """Add one event to the end of the chain."""
        payload = json.loads(canonical_json(payload or {}))
        with self._db.transaction() as conn:
            last = conn.execute(
                "SELECT seq, hash FROM audit_log ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            seq = (last["seq"] + 1) if last else 1
            prev_hash = last["hash"] if last else GENESIS_HASH
            at = self._clock()
            fields = {
                "seq": seq,
                "at": iso(at),
                "event_type": event_type,
                "trace_id": trace_id,
                "agent_id": agent_id,
                "actor": actor,
                "tool": tool,
                "outcome": outcome,
                "payload": payload,
                "prev_hash": prev_hash,
            }
            event_hash = _event_hash(fields)
            conn.execute(
                "INSERT INTO audit_log (seq, at, event_type, trace_id, agent_id, actor, tool, "
                "outcome, payload, prev_hash, hash) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    seq,
                    iso(at),
                    event_type,
                    trace_id,
                    agent_id,
                    actor,
                    tool,
                    outcome,
                    canonical_json(payload),
                    prev_hash,
                    event_hash,
                ),
            )
        return AuditEvent(**fields, hash=event_hash)

    def events(
        self,
        *,
        agent_id: str | None = None,
        trace_id: str | None = None,
        event_type: str | None = None,
        tool: str | None = None,
        since: datetime | None = None,
        limit: int | None = None,
    ) -> list[AuditEvent]:
        """Return events in order, filtered by any combination of fields."""
        clauses: list[str] = []
        params: list[Any] = []
        for column, value in (
            ("agent_id", agent_id),
            ("trace_id", trace_id),
            ("event_type", event_type),
            ("tool", tool),
        ):
            if value is not None:
                clauses.append(f"{column} = ?")
                params.append(value)
        if since is not None:
            clauses.append("at >= ?")
            params.append(iso(since))
        sql = "SELECT * FROM audit_log"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY seq"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        return [self._row_to_event(r) for r in self._db.query(sql, tuple(params))]

    def count(
        self,
        *,
        agent_id: str,
        event_type: str,
        outcomes: tuple[str, ...],
        since: datetime,
        tool: str | None = None,
    ) -> int:
        """Count events for one agent since a point in time. Used for velocity limits."""
        marks = ",".join("?" for _ in outcomes)
        sql = (
            "SELECT COUNT(*) AS n FROM audit_log WHERE agent_id = ? AND event_type = ? "
            f"AND outcome IN ({marks}) AND at >= ?"
        )
        params: list[Any] = [agent_id, event_type, *outcomes, iso(since)]
        if tool is not None:
            sql += " AND tool = ?"
            params.append(tool)
        return int(self._db.query(sql, tuple(params))[0]["n"])

    def reconstruct(self, trace_id: str) -> list[AuditEvent]:
        """Everything recorded for one call, from request to outcome."""
        return self.events(trace_id=trace_id)

    def verify_chain(self) -> ChainVerification:
        """Recompute every hash and confirm each event points at its predecessor."""
        prev_hash = GENESIS_HASH
        expected_seq = 1
        checked = 0
        for row in self._db.query("SELECT * FROM audit_log ORDER BY seq"):
            if row["seq"] != expected_seq:
                return ChainVerification(
                    ok=False,
                    events_checked=checked,
                    first_bad_seq=expected_seq,
                    detail=f"event {expected_seq} is missing",
                )
            fields = {
                "seq": row["seq"],
                "at": row["at"],
                "event_type": row["event_type"],
                "trace_id": row["trace_id"],
                "agent_id": row["agent_id"],
                "actor": row["actor"],
                "tool": row["tool"],
                "outcome": row["outcome"],
                "payload": json.loads(row["payload"]),
                "prev_hash": row["prev_hash"],
            }
            if row["prev_hash"] != prev_hash or _event_hash(fields) != row["hash"]:
                return ChainVerification(
                    ok=False,
                    events_checked=checked,
                    first_bad_seq=row["seq"],
                    detail=f"event {row['seq']} does not match its recorded hash",
                )
            prev_hash = row["hash"]
            expected_seq += 1
            checked += 1
        return ChainVerification(ok=True, events_checked=checked)

    @staticmethod
    def _row_to_event(row: Any) -> AuditEvent:
        return AuditEvent(
            seq=row["seq"],
            at=datetime.fromisoformat(row["at"]),
            event_type=row["event_type"],
            trace_id=row["trace_id"],
            agent_id=row["agent_id"],
            actor=row["actor"],
            tool=row["tool"],
            outcome=row["outcome"],
            payload=json.loads(row["payload"]),
            prev_hash=row["prev_hash"],
            hash=row["hash"],
        )
