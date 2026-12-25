"""Agent Registry: one deployment record per agent, with lifecycle gates.

The registry is the system of record for what each agent is for, who owns it,
what it may touch, how to stop it, and whether it is material. Records are
created at conception and updated at production, at each change, at suspension
and at retirement. Every change is versioned and written to the audit log.

Lifecycle:

    PROPOSED ──activate──▶ ACTIVE ◀──activate── RESTRICTED ◀──resume── SUSPENDED
                             │  ╲                   ▲                      ▲
                             │   ╲──restrict────────┘                      │
                             └────────────────suspend (kill switch)────────┘
    any state ──retire──▶ RETIRED

Agents cannot change their own record. Every method here takes a human actor.
A change that widens an agent's authority is held as a pending intent: the
intent already in force keeps applying until the control owner has reassessed
materiality and the accountable owner has approved the change.
"""

from __future__ import annotations

import json
from datetime import date, timedelta

from trust_broker.audit import AuditLog, digest
from trust_broker.db import Clock, Database, iso, utc_now
from trust_broker.materiality import assess_materiality
from trust_broker.models import (
    AgentRecord,
    ApprovedIntent,
    DeploymentStatus,
    HistoryEntry,
    OversightAssessment,
    OversightMode,
    ReachAssessment,
    ToolGrant,
)

SYSTEM_ACTOR_PREFIX = "system:"
STOP_TEST_MAX_AGE = timedelta(days=365)

_OVERSIGHT_STRENGTH = {
    OversightMode.HUMAN_IN_COMMAND: 0,
    OversightMode.HUMAN_ON_THE_LOOP: 1,
    OversightMode.HUMAN_IN_THE_LOOP: 2,
}


class RegistryError(Exception):
    """A registry operation was refused."""


class AgentNotFoundError(RegistryError):
    pass


class NotPermittedError(RegistryError):
    """The actor does not hold the role this operation needs."""


class GateNotMetError(RegistryError):
    """A lifecycle gate has unmet conditions."""

    def __init__(self, unmet: list[str]) -> None:
        super().__init__("Lifecycle gate not met: " + "; ".join(unmet))
        self.unmet = unmet


def _limit_widened(old: int | None, new: int | None) -> bool:
    """A limit is wider when it is removed or raised."""
    if old is None:
        return False
    return new is None or new > old


def grant_widening(old: ToolGrant, new: ToolGrant) -> list[str]:
    """Describe every way `new` gives more authority than `old` for one tool."""
    found: list[str] = []
    if old.requires_approval and not new.requires_approval:
        found.append(f"{new.tool}: approval requirement removed")
    if _limit_widened(old.max_calls_per_minute, new.max_calls_per_minute):
        found.append(f"{new.tool}: per-minute limit raised or removed")
    if _limit_widened(old.max_calls_per_day, new.max_calls_per_day):
        found.append(f"{new.tool}: per-day limit raised or removed")
    for arg, old_c in old.constraints.items():
        new_c = new.constraints.get(arg)
        if new_c is None:
            found.append(f"{new.tool}.{arg}: constraint removed")
            continue
        if old_c.allowed_values is not None and (
            new_c.allowed_values is None
            or not set(map(str, new_c.allowed_values)) <= set(map(str, old_c.allowed_values))
        ):
            found.append(f"{new.tool}.{arg}: allowed values widened")
        if old_c.max_value is not None and (
            new_c.max_value is None or new_c.max_value > old_c.max_value
        ):
            found.append(f"{new.tool}.{arg}: maximum value raised or removed")
        if old_c.max_length is not None and (
            new_c.max_length is None or new_c.max_length > old_c.max_length
        ):
            found.append(f"{new.tool}.{arg}: maximum length raised or removed")
        if old_c.required and not new_c.required:
            found.append(f"{new.tool}.{arg}: no longer required")
    return found


def intent_widening(old: ApprovedIntent, new: ApprovedIntent) -> list[str]:
    """Describe every way `new` gives the agent more authority than `old`.

    An empty list means the change only narrows or rewords the intent.
    """
    found: list[str] = []
    for grant in new.tool_grants:
        previous = old.grant_for(grant.tool)
        if previous is None:
            found.append(f"{grant.tool}: new tool granted")
        else:
            found.extend(grant_widening(previous, grant))
    for recipient in sorted(new.approved_recipients() - old.approved_recipients()):
        found.append(f"egress to {recipient}: new external recipient")
    old_egress = {e.recipient: set(e.data_classes) for e in old.external_data_egress}
    for egress in new.external_data_egress:
        extra = set(egress.data_classes) - old_egress.get(
            egress.recipient, set(egress.data_classes)
        )
        if extra:
            found.append(f"egress to {egress.recipient}: new data classes {sorted(extra)}")
    if _OVERSIGHT_STRENGTH[new.oversight_mode] < _OVERSIGHT_STRENGTH[old.oversight_mode]:
        found.append(
            f"oversight weakened from {old.oversight_mode.value} to {new.oversight_mode.value}"
        )
    for item in old.prohibited_activities:
        if item not in new.prohibited_activities:
            found.append(f"prohibition removed: {item}")
    for approver in sorted(set(new.approvers) - set(old.approvers)):
        found.append(f"new approver: {approver}")
    return found


class AgentRegistry:
    def __init__(self, db: Database, audit: AuditLog, clock: Clock = utc_now) -> None:
        self._db = db
        self._audit = audit
        self._clock = clock

    # ── Reads ────────────────────────────────────────────────────────────────

    def get(self, agent_id: str) -> AgentRecord:
        rows = self._db.query("SELECT record FROM agents WHERE agent_id = ?", (agent_id,))
        if not rows:
            raise AgentNotFoundError(f"No agent registered with id '{agent_id}'")
        return AgentRecord.model_validate_json(rows[0]["record"])

    def list_agents(self, status: DeploymentStatus | None = None) -> list[AgentRecord]:
        if status is None:
            rows = self._db.query("SELECT record FROM agents ORDER BY agent_id")
        else:
            rows = self._db.query(
                "SELECT record FROM agents WHERE status = ? ORDER BY agent_id", (status.value,)
            )
        return [AgentRecord.model_validate_json(r["record"]) for r in rows]

    def history(self, agent_id: str) -> list[HistoryEntry]:
        rows = self._db.query(
            "SELECT agent_id, version, at, actor, action, detail FROM agent_history "
            "WHERE agent_id = ? ORDER BY id",
            (agent_id,),
        )
        return [HistoryEntry(**dict(r)) for r in rows]

    def reviews_due(self, on: date | None = None) -> list[AgentRecord]:
        """Live deployments whose materiality review date has passed."""
        today = on or self._clock().date()
        return [
            r
            for r in self.list_agents()
            if r.status in (DeploymentStatus.ACTIVE, DeploymentStatus.RESTRICTED)
            and r.materiality.next_review_date is not None
            and r.materiality.next_review_date < today
        ]

    # ── Conception ───────────────────────────────────────────────────────────

    def register(self, record: AgentRecord, actor: str) -> AgentRecord:
        """Create the record at conception. It starts PROPOSED with no approvals."""
        if self._db.query("SELECT 1 FROM agents WHERE agent_id = ?", (record.agent_id,)):
            raise RegistryError(f"Agent '{record.agent_id}' is already registered")
        now = self._clock()
        intent = record.intent.model_copy(update={"approved_by": None, "approved_at": None})
        materiality = record.materiality.model_copy(update={"endorsed_by_control_owner": None})
        record = record.model_copy(
            update={
                "status": DeploymentStatus.PROPOSED,
                "version": 1,
                "credential_epoch": 0,
                "created_at": now,
                "updated_at": now,
                "intent": intent,
                "materiality": materiality,
                "pending_intent": None,
                "pending_since": None,
                "pending_proposed_by": None,
                "pending_endorsed_by": None,
            }
        )
        with self._db.transaction():
            self._save(record, insert=True)
            self._record_change(record, actor, "registered", "Record created at conception")
        return record

    # ── Approvals that gate production ───────────────────────────────────────

    def approve_intent(self, agent_id: str, actor: str) -> AgentRecord:
        """The accountable owner approves the intent.

        With no change pending, this approves the intent as written. With a
        change pending, it brings the pending intent into force, and only if the
        control owner has reassessed materiality since the change was proposed.
        """
        record = self.get(agent_id)
        self._require_live(record)
        if actor != record.owners.accountable_owner:
            raise NotPermittedError("Only the accountable owner can approve the intent")
        now = self._clock()
        if record.pending_intent is None:
            intent = record.intent.model_copy(update={"approved_by": actor, "approved_at": now})
            return self._update(record, {"intent": intent}, actor, "intent_approved", "")

        if record.pending_endorsed_by != record.owners.control_owner:
            raise GateNotMetError(
                ["the control owner has not reassessed materiality since the change was proposed"]
            )
        intent = record.pending_intent.model_copy(update={"approved_by": actor, "approved_at": now})
        return self._update(
            record,
            {
                "intent": intent,
                "pending_intent": None,
                "pending_since": None,
                "pending_proposed_by": None,
                "pending_endorsed_by": None,
            },
            actor,
            "intent_change_approved",
            f"Proposed by {record.pending_proposed_by}; now in force",
        )

    def assess_materiality(
        self,
        agent_id: str,
        reach: ReachAssessment,
        oversight: OversightAssessment,
        *,
        assessed_by: str,
        endorsed_by: str,
        next_review_date: date,
    ) -> AgentRecord:
        """Record a materiality assessment endorsed by the independent control owner."""
        record = self.get(agent_id)
        self._require_live(record)
        if endorsed_by != record.owners.control_owner:
            raise NotPermittedError("Only the control owner can endorse the materiality assessment")
        is_material, rationale = assess_materiality(reach, oversight)
        materiality = record.materiality.model_copy(
            update={
                "reach": reach,
                "oversight": oversight,
                "is_material": is_material,
                "rationale": rationale,
                "assessed_by": assessed_by,
                "assessed_at": self._clock(),
                "endorsed_by_control_owner": endorsed_by,
                "next_review_date": next_review_date,
            }
        )
        updates: dict = {"materiality": materiality}
        detail = f"material={is_material}. {rationale}"
        if record.pending_intent is not None:
            # The control owner is assessing the deployment as it would be after the change.
            updates["pending_endorsed_by"] = endorsed_by
            detail += " Covers the pending intent change."
        return self._update(record, updates, endorsed_by, "materiality_assessed", detail)

    def record_stop_test(self, agent_id: str, actor: str, tested_on: date) -> AgentRecord:
        """Record that the stop mechanism and fallback were tested."""
        record = self.get(agent_id)
        self._require_owner(record, actor)
        stop = record.stop_mechanism.model_copy(update={"last_tested": tested_on})
        return self._update(
            record, {"stop_mechanism": stop}, actor, "stop_tested", tested_on.isoformat()
        )

    def activation_gaps(self, record: AgentRecord) -> list[str]:
        """Conditions still unmet before this record may go ACTIVE."""
        gaps: list[str] = []
        if record.intent.approved_by != record.owners.accountable_owner:
            gaps.append("intent is not approved by the accountable owner")
        if not record.intent.tool_grants:
            gaps.append("intent grants no tools")
        if record.materiality.endorsed_by_control_owner != record.owners.control_owner:
            gaps.append("materiality assessment is not endorsed by the control owner")
        if record.materiality.next_review_date is None:
            gaps.append("no next review date is set")
        elif record.materiality.next_review_date < self._clock().date():
            gaps.append("materiality review date has passed")
        if not record.stop_mechanism.description or not record.stop_mechanism.safe_state:
            gaps.append("stop mechanism and its safe state are not described")
        if not record.fallback:
            gaps.append("no fallback arrangement is described")
        if not record.log_location:
            gaps.append("log location is not recorded")
        if not record.authorised_users:
            gaps.append("no authorised users are named")
        needs_approvers = record.intent.oversight_mode == OversightMode.HUMAN_IN_THE_LOOP or any(
            g.requires_approval for g in record.intent.tool_grants
        )
        if needs_approvers and not record.intent.approvers:
            gaps.append("approval is required but no approvers are named")
        if record.materiality.is_material:
            tested = record.stop_mechanism.last_tested
            if tested is None or self._clock().date() - tested > STOP_TEST_MAX_AGE:
                gaps.append("material deployment: stop mechanism not tested in the last 12 months")
        return gaps

    def activate(self, agent_id: str, actor: str) -> AgentRecord:
        """Move a PROPOSED or RESTRICTED deployment to ACTIVE if every gate is met."""
        record = self.get(agent_id)
        if record.status not in (DeploymentStatus.PROPOSED, DeploymentStatus.RESTRICTED):
            raise RegistryError(f"Cannot activate from status '{record.status.value}'")
        if actor != record.owners.accountable_owner:
            raise NotPermittedError("Only the accountable owner can activate a deployment")
        gaps = self.activation_gaps(record)
        if gaps:
            raise GateNotMetError(gaps)
        return self._update(
            record,
            {"status": DeploymentStatus.ACTIVE},
            actor,
            "activated",
            "All activation gates met",
            event="STATUS_CHANGED",
        )

    # ── Change control ───────────────────────────────────────────────────────

    def amend_intent(
        self, agent_id: str, new_intent: ApprovedIntent, actor: str
    ) -> tuple[AgentRecord, list[str]]:
        """Change the intent.

        A change that only narrows authority takes effect at once. A change that
        widens it is stored as a pending intent and changes nothing the agent can
        do: the intent in force stays in force until the control owner has
        reassessed materiality and the accountable owner calls `approve_intent`.

        Before production (PROPOSED) there is nothing in force to protect, so the
        intent is replaced and its approvals are cleared.

        Returns:
            The updated record and the list of widenings found.
        """
        record = self.get(agent_id)
        self._require_live(record)
        self._require_owner(record, actor)
        unapproved = new_intent.model_copy(update={"approved_by": None, "approved_at": None})

        if record.status == DeploymentStatus.PROPOSED:
            updated = self._update(
                record,
                {
                    "intent": unapproved,
                    "materiality": record.materiality.model_copy(
                        update={"endorsed_by_control_owner": None}
                    ),
                },
                actor,
                "intent_amended",
                "Changed before production; approvals cleared",
            )
            return updated, []

        widened = intent_widening(record.intent, new_intent)
        if widened:
            updated = self._update(
                record,
                {
                    "pending_intent": unapproved,
                    "pending_since": self._clock(),
                    "pending_proposed_by": actor,
                    "pending_endorsed_by": None,
                },
                actor,
                "intent_change_proposed",
                "Material change held for re-approval: " + "; ".join(widened),
            )
            return updated, widened

        in_force = new_intent.model_copy(
            update={
                "approved_by": record.intent.approved_by,
                "approved_at": record.intent.approved_at,
            }
        )
        updated = self._update(
            record,
            {"intent": in_force},
            actor,
            "intent_narrowed",
            "Authority narrowed or unchanged",
        )
        return updated, []

    def withdraw_pending_intent(self, agent_id: str, actor: str) -> AgentRecord:
        """Drop a proposed change without applying it."""
        record = self.get(agent_id)
        self._require_owner(record, actor)
        if record.pending_intent is None:
            raise RegistryError("No change is pending")
        return self._update(
            record,
            {
                "pending_intent": None,
                "pending_since": None,
                "pending_proposed_by": None,
                "pending_endorsed_by": None,
            },
            actor,
            "intent_change_withdrawn",
            "",
        )

    # ── Intervention ─────────────────────────────────────────────────────────

    def restrict(self, agent_id: str, actor: str, reason: str) -> AgentRecord:
        """Put an ACTIVE deployment under per-call human approval."""
        record = self.get(agent_id)
        if record.status != DeploymentStatus.ACTIVE:
            raise RegistryError(f"Cannot restrict from status '{record.status.value}'")
        self._require_stop_authority(record, actor)
        return self._update(
            record,
            {"status": DeploymentStatus.RESTRICTED},
            actor,
            "restricted",
            reason,
            event="STATUS_CHANGED",
        )

    def suspend(self, agent_id: str, actor: str, reason: str) -> AgentRecord:
        """Stop the deployment and revoke every credential it holds."""
        record = self.get(agent_id)
        if record.status in (DeploymentStatus.SUSPENDED, DeploymentStatus.RETIRED):
            raise RegistryError(f"Agent is already {record.status.value}")
        self._require_stop_authority(record, actor)
        return self._update(
            record,
            {
                "status": DeploymentStatus.SUSPENDED,
                "credential_epoch": record.credential_epoch + 1,
            },
            actor,
            "suspended",
            reason,
            event="STATUS_CHANGED",
        )

    def resume(self, agent_id: str, actor: str, endorsed_by: str, reason: str) -> AgentRecord:
        """Bring a SUSPENDED deployment back under supervision.

        The accountable owner resumes it and the control owner must endorse. It
        returns as RESTRICTED, not ACTIVE: every call needs approval until the
        accountable owner activates it again through the normal gate.
        """
        record = self.get(agent_id)
        if record.status != DeploymentStatus.SUSPENDED:
            raise RegistryError("Only a suspended agent can be resumed")
        if actor != record.owners.accountable_owner:
            raise NotPermittedError("Only the accountable owner can resume a deployment")
        if endorsed_by != record.owners.control_owner:
            raise NotPermittedError("Resuming needs the control owner's endorsement")
        return self._update(
            record,
            {"status": DeploymentStatus.RESTRICTED},
            actor,
            "resumed",
            f"Endorsed by {endorsed_by}. {reason}",
            event="STATUS_CHANGED",
        )

    def rotate_credentials(self, agent_id: str, actor: str, reason: str) -> AgentRecord:
        """Invalidate every credential issued so far without changing status."""
        record = self.get(agent_id)
        self._require_live(record)
        self._require_owner(record, actor)
        return self._update(
            record,
            {"credential_epoch": record.credential_epoch + 1},
            actor,
            "credentials_rotated",
            reason,
            event="CREDENTIAL_REVOKED",
        )

    def retire(self, agent_id: str, actor: str, attestation: str) -> AgentRecord:
        """Withdraw the deployment for good and revoke its credentials.

        Args:
            attestation: The owner's statement of how memory, state and data were
                cleared or retained. Stored against the record.
        """
        record = self.get(agent_id)
        if record.status == DeploymentStatus.RETIRED:
            raise RegistryError("Agent is already retired")
        if actor != record.owners.accountable_owner:
            raise NotPermittedError("Only the accountable owner can retire a deployment")
        if not attestation.strip():
            raise RegistryError("Retirement needs an attestation covering memory, state and data")
        return self._update(
            record,
            {
                "status": DeploymentStatus.RETIRED,
                "credential_epoch": record.credential_epoch + 1,
            },
            actor,
            "retired",
            attestation,
            event="STATUS_CHANGED",
        )

    # ── Registry entry view ──────────────────────────────────────────────────

    def export_entry(self, agent_id: str) -> dict:
        """The record laid out under the headings a supervisory registry asks for."""
        r = self.get(agent_id)
        history = self.history(agent_id)
        return {
            "agent_id": r.agent_id,
            "name": r.name,
            "purpose_and_status": {
                "purpose": r.purpose,
                "intended_use": r.intended_use,
                "deployment_status": r.status.value,
                "record_version": r.version,
                "change_pending_approval": r.pending_intent is not None,
            },
            "owners_and_users": {
                **r.owners.model_dump(),
                "authorised_users": r.authorised_users,
            },
            "capabilities_and_access": {
                "capabilities": r.capabilities,
                "objective": r.intent.objective,
                "tools": [g.model_dump(exclude_defaults=True) for g in r.intent.tool_grants],
                "data_classes_accessed": r.intent.data_classes_accessed,
                "data_leaving_the_institution": [
                    e.model_dump() for e in r.intent.external_data_egress
                ],
                "prohibited_activities": r.intent.prohibited_activities,
                "oversight_mode": r.intent.oversight_mode.value,
            },
            "infrastructure_and_dependencies": r.infrastructure.model_dump(),
            "stop_fallback_and_logs": {
                "stop_mechanism": r.stop_mechanism.model_dump(mode="json"),
                "fallback": r.fallback,
                "log_location": r.log_location,
            },
            "change_and_suspension_history": [h.model_dump(mode="json") for h in history],
            "retirement_arrangements": r.retirement.model_dump(),
            "materiality": {
                "is_material": r.materiality.is_material,
                "rationale": r.materiality.rationale,
                "endorsed_by_control_owner": r.materiality.endorsed_by_control_owner,
                "next_review_date": (
                    r.materiality.next_review_date.isoformat()
                    if r.materiality.next_review_date
                    else None
                ),
            },
        }

    # ── Internals ────────────────────────────────────────────────────────────

    @staticmethod
    def _require_live(record: AgentRecord) -> None:
        if record.status == DeploymentStatus.RETIRED:
            raise RegistryError("A retired agent cannot be changed")

    @staticmethod
    def _require_owner(record: AgentRecord, actor: str) -> None:
        if actor not in record.owners.all():
            raise NotPermittedError(f"'{actor}' is not a named owner of {record.agent_id}")

    @staticmethod
    def _require_stop_authority(record: AgentRecord, actor: str) -> None:
        allowed = record.owners.all() | set(record.intent.approvers)
        if actor not in allowed and not actor.startswith(SYSTEM_ACTOR_PREFIX):
            raise NotPermittedError(
                f"'{actor}' has no authority to stop or restrict {record.agent_id}"
            )

    def _update(
        self,
        record: AgentRecord,
        updates: dict,
        actor: str,
        action: str,
        detail: str,
        *,
        event: str = "AGENT_CHANGED",
    ) -> AgentRecord:
        updated = record.model_copy(
            update={**updates, "version": record.version + 1, "updated_at": self._clock()}
        )
        with self._db.transaction():
            self._save(updated, insert=False)
            self._record_change(updated, actor, action, detail, event=event)
        return updated

    def _save(self, record: AgentRecord, *, insert: bool) -> None:
        body = record.model_dump_json()
        with self._db.transaction() as conn:
            if insert:
                conn.execute(
                    "INSERT INTO agents (agent_id, status, record, updated_at) VALUES (?,?,?,?)",
                    (record.agent_id, record.status.value, body, iso(record.updated_at)),
                )
            else:
                conn.execute(
                    "UPDATE agents SET status = ?, record = ?, updated_at = ? WHERE agent_id = ?",
                    (record.status.value, body, iso(record.updated_at), record.agent_id),
                )

    def _record_change(
        self,
        record: AgentRecord,
        actor: str,
        action: str,
        detail: str,
        *,
        event: str = "AGENT_CHANGED",
    ) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO agent_history (agent_id, version, at, actor, action, detail) "
                "VALUES (?,?,?,?,?,?)",
                (record.agent_id, record.version, iso(self._clock()), actor, action, detail),
            )
        self._audit.append(
            event,
            agent_id=record.agent_id,
            actor=actor,
            outcome=action,
            payload={
                "version": record.version,
                "status": record.status.value,
                "credential_epoch": record.credential_epoch,
                "detail": detail,
                "record_digest": _digest_record(record),
            },
        )


def _digest_record(record: AgentRecord) -> str:
    return digest(json.loads(record.model_dump_json()))
