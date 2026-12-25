"""Human approval of individual agent actions.

An approval here is meant to be genuine, in the sense the materiality test uses:

  * the approver sees the substance: the request carries the tool, the exact
    arguments and the reason approval was needed;
  * the approver can reject, and a rejection is final for that request;
  * the action stays pending until decided, and nothing runs in the meantime;
  * the approver is a named person on the agent's record and is not the
    principal who initiated the action.

An approved request can be executed once. Requests expire if nobody decides.
"""

from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Any

from trust_broker.audit import AuditLog
from trust_broker.db import Clock, Database, utc_now
from trust_broker.models import AgentRecord, ApprovalRequest, ApprovalStatus

DEFAULT_APPROVAL_TTL = timedelta(hours=4)


class ApprovalError(Exception):
    """An approval operation was refused."""


class ApprovalService:
    def __init__(
        self,
        db: Database,
        audit: AuditLog,
        clock: Clock = utc_now,
        ttl: timedelta = DEFAULT_APPROVAL_TTL,
    ) -> None:
        self._db = db
        self._audit = audit
        self._clock = clock
        self._ttl = ttl

    def request(
        self,
        *,
        agent_id: str,
        principal: str,
        tool: str,
        arguments: dict[str, Any],
        trace_id: str,
        reason: str,
    ) -> ApprovalRequest:
        """Hold an action for a human decision."""
        now = self._clock()
        req = ApprovalRequest(
            approval_id="apr_" + secrets.token_hex(6),
            agent_id=agent_id,
            principal=principal,
            tool=tool,
            arguments=arguments,
            trace_id=trace_id,
            reason=reason,
            requested_at=now,
            expires_at=now + self._ttl,
        )
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO approvals (approval_id, agent_id, status, request) VALUES (?,?,?,?)",
                (req.approval_id, req.agent_id, req.status.value, req.model_dump_json()),
            )
            self._audit.append(
                "APPROVAL_REQUESTED",
                trace_id=trace_id,
                agent_id=agent_id,
                actor=principal,
                tool=tool,
                outcome=ApprovalStatus.PENDING.value,
                payload={
                    "approval_id": req.approval_id,
                    "reason": reason,
                    "expires_at": req.expires_at,
                },
            )
        return req

    def get(self, approval_id: str) -> ApprovalRequest:
        rows = self._db.query("SELECT request FROM approvals WHERE approval_id = ?", (approval_id,))
        if not rows:
            raise ApprovalError(f"No approval request with id '{approval_id}'")
        req = ApprovalRequest.model_validate_json(rows[0]["request"])
        if req.status == ApprovalStatus.PENDING and req.expires_at <= self._clock():
            req = self._set_status(req, ApprovalStatus.EXPIRED, actor="system:expiry", note="")
        return req

    def list_requests(
        self, *, agent_id: str | None = None, status: ApprovalStatus | None = None
    ) -> list[ApprovalRequest]:
        if agent_id is None:
            rows = self._db.query("SELECT approval_id FROM approvals ORDER BY rowid")
        else:
            rows = self._db.query(
                "SELECT approval_id FROM approvals WHERE agent_id = ? ORDER BY rowid", (agent_id,)
            )
        requests = [self.get(r["approval_id"]) for r in rows]
        return [r for r in requests if status is None or r.status == status]

    def decide(
        self,
        approval_id: str,
        *,
        approver: str,
        approve: bool,
        record: AgentRecord,
        note: str = "",
    ) -> ApprovalRequest:
        """Approve or reject a pending request.

        Raises:
            ApprovalError: If the request is not pending, or the approver is not
                a named approver for the agent, or is the principal who asked.
        """
        req = self.get(approval_id)
        if req.status != ApprovalStatus.PENDING:
            raise ApprovalError(f"Request is {req.status.value}, not pending")
        if req.agent_id != record.agent_id:
            raise ApprovalError("Request does not belong to this agent")
        if approver not in record.intent.approvers:
            raise ApprovalError(f"'{approver}' is not a named approver for {record.agent_id}")
        if approver == req.principal:
            raise ApprovalError("The principal who initiated an action cannot approve it")
        status = ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED
        return self._set_status(req, status, actor=approver, note=note)

    def mark_executed(self, approval_id: str) -> ApprovalRequest:
        """Consume an approval so it cannot be used a second time."""
        with self._db.transaction():
            req = self.get(approval_id)
            if req.status != ApprovalStatus.APPROVED:
                raise ApprovalError(f"Request is {req.status.value}, not approved")
            return self._set_status(
                req, ApprovalStatus.EXECUTED, actor=req.decided_by or "", note=req.decision_note
            )

    def cancel_for_agent(self, agent_id: str, actor: str, reason: str) -> int:
        """Cancel everything still open for an agent. Used when it is stopped."""
        cancelled = 0
        with self._db.transaction():
            for req in self.list_requests(agent_id=agent_id):
                if req.status in (ApprovalStatus.PENDING, ApprovalStatus.APPROVED):
                    self._set_status(req, ApprovalStatus.CANCELLED, actor=actor, note=reason)
                    cancelled += 1
        return cancelled

    def _set_status(
        self, req: ApprovalRequest, status: ApprovalStatus, *, actor: str, note: str
    ) -> ApprovalRequest:
        decided = status in (ApprovalStatus.APPROVED, ApprovalStatus.REJECTED)
        updated = req.model_copy(
            update={
                "status": status,
                "decided_by": actor if decided else req.decided_by,
                "decided_at": self._clock() if decided else req.decided_at,
                "decision_note": note if decided else req.decision_note,
            }
        )
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE approvals SET status = ?, request = ? WHERE approval_id = ?",
                (updated.status.value, updated.model_dump_json(), updated.approval_id),
            )
            self._audit.append(
                "APPROVAL_DECIDED" if decided else "APPROVAL_CLOSED",
                trace_id=req.trace_id,
                agent_id=req.agent_id,
                actor=actor,
                tool=req.tool,
                outcome=status.value,
                payload={"approval_id": req.approval_id, "note": note},
            )
        return updated
