"""The agent harness: deterministic controls evaluated on every tool call.

Limits are enforced in code, outside the model. Nothing here reads a prompt or
asks an LLM for an opinion, so the same call against the same record always
gets the same answer, and each answer names the control that produced it.

Controls run in a fixed order. A failed blocking control ends in DENY. If every
blocking control passes, a gating control can still turn the result into
REQUIRE_APPROVAL, which holds the action until a named human decides.

    TB-01  Lifecycle status        blocking
    TB-02  Agent identity          blocking
    TB-03  Authorised principal    blocking
    TB-04  Least privilege         blocking
    TB-05  Argument validation     blocking
    TB-06  External boundary       blocking
    TB-07  Velocity limit          blocking
    TB-08  Review currency         gating
    TB-09  Approval gate           gating
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from trust_broker.audit import AuditLog
from trust_broker.catalogue import ToolSpec
from trust_broker.db import Clock, utc_now
from trust_broker.models import (
    AgentClaims,
    AgentRecord,
    ArgConstraint,
    ControlResult,
    Decision,
    DeploymentStatus,
    Effect,
    OversightMode,
)

DECISION_EVENT = "TOOL_CALL_DECISION"
# Outcomes that use up velocity budget. A call resumed after approval was
# already counted when the approval was requested.
COUNTED_OUTCOMES = (Effect.ALLOW.value, Effect.REQUIRE_APPROVAL.value)

CONTROL_NAMES = {
    "TB-01": "Lifecycle status",
    "TB-02": "Agent identity",
    "TB-03": "Authorised principal",
    "TB-04": "Least privilege",
    "TB-05": "Argument validation",
    "TB-06": "External boundary",
    "TB-07": "Velocity limit",
    "TB-08": "Review currency",
    "TB-09": "Approval gate",
}


def _result(control_id: str, passed: bool, detail: str = "") -> ControlResult:
    return ControlResult(
        control_id=control_id, name=CONTROL_NAMES[control_id], passed=passed, detail=detail
    )


def check_constraint(name: str, value: Any, constraint: ArgConstraint) -> str | None:
    """Return a description of the violation, or None if the value is acceptable."""
    if value is None:
        return f"'{name}' is required" if constraint.required else None
    if constraint.allowed_values is not None and value not in constraint.allowed_values:
        return f"'{name}'={value!r} is not one of {constraint.allowed_values}"
    if constraint.max_value is not None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return f"'{name}' must be a number"
        if value > constraint.max_value:
            return f"'{name}'={value} exceeds the maximum {constraint.max_value:g}"
    if constraint.max_length is not None:
        if not isinstance(value, (str, list, tuple, dict)):
            return f"'{name}' must have a length"
        if len(value) > constraint.max_length:
            return f"'{name}' has length {len(value)}, above the maximum {constraint.max_length}"
    return None


class PolicyEngine:
    def __init__(self, audit: AuditLog, clock: Clock = utc_now) -> None:
        self._audit = audit
        self._clock = clock

    def evaluate(
        self,
        record: AgentRecord,
        claims: AgentClaims,
        tool: str,
        spec: ToolSpec | None,
        arguments: dict[str, Any],
        *,
        approved_by: str | None = None,
    ) -> Decision:
        """Evaluate one tool call against the agent's record.

        Args:
            record: The agent's current registry record.
            claims: Claims from a credential whose signature and expiry were verified.
            tool: Name of the tool the agent wants to call.
            spec: Catalogue entry for the tool, or None if it is not catalogued.
            arguments: The arguments the agent supplied.
            approved_by: Set when a human has approved this exact call. The
                blocking controls still run; only the gating controls are satisfied.
        """
        controls: list[ControlResult] = []

        def deny(reason: str) -> Decision:
            return Decision(effect=Effect.DENY, reason=reason, controls=controls)

        # TB-01 Lifecycle status
        if record.status not in (DeploymentStatus.ACTIVE, DeploymentStatus.RESTRICTED):
            controls.append(_result("TB-01", False, f"agent is {record.status.value}"))
            return deny(f"Agent is {record.status.value} and may not call tools")
        controls.append(_result("TB-01", True, record.status.value))

        # TB-02 Agent identity
        if claims.agent_id != record.agent_id:
            controls.append(_result("TB-02", False, "credential belongs to another agent"))
            return deny("Credential does not belong to this agent")
        if claims.epoch != record.credential_epoch:
            controls.append(
                _result(
                    "TB-02",
                    False,
                    f"credential epoch {claims.epoch} was revoked; "
                    f"current epoch is {record.credential_epoch}",
                )
            )
            return deny("Credential has been revoked")
        controls.append(_result("TB-02", True, f"token {claims.token_id}"))

        # TB-03 Authorised principal
        if claims.principal not in record.authorised_users:
            controls.append(
                _result("TB-03", False, f"'{claims.principal}' is not an authorised user")
            )
            return deny("The principal is not authorised to use this agent")
        controls.append(_result("TB-03", True, claims.principal))

        # TB-04 Least privilege
        grant = record.intent.grant_for(tool)
        if grant is None:
            controls.append(_result("TB-04", False, f"'{tool}' is outside the approved intent"))
            return deny(f"Tool '{tool}' is not granted by the approved intent")
        if spec is None:
            controls.append(_result("TB-04", False, f"'{tool}' is not in the tool catalogue"))
            return deny(f"Tool '{tool}' is not in the tool catalogue")
        controls.append(_result("TB-04", True, "tool granted"))

        # TB-05 Argument validation
        try:
            bound = spec.bind(arguments)
        except TypeError as exc:
            controls.append(_result("TB-05", False, f"arguments do not fit the tool: {exc}"))
            return deny("Arguments do not match the tool's parameters")
        violations = [
            v
            for name, constraint in grant.constraints.items()
            if (v := check_constraint(name, bound.get(name), constraint)) is not None
        ]
        if violations:
            controls.append(_result("TB-05", False, "; ".join(violations)))
            return deny("Arguments are outside the approved limits: " + "; ".join(violations))
        controls.append(_result("TB-05", True, f"{len(grant.constraints)} constraint(s) checked"))

        # TB-06 External boundary
        unapproved = sorted(set(spec.external_destinations) - record.intent.approved_recipients())
        if unapproved:
            controls.append(
                _result("TB-06", False, "unapproved external recipients: " + ", ".join(unapproved))
            )
            return deny(
                "Tool sends data to external recipients the intent does not approve: "
                + ", ".join(unapproved)
            )
        controls.append(
            _result(
                "TB-06",
                True,
                ", ".join(spec.external_destinations) or "no external recipients",
            )
        )

        # TB-07 Velocity limit (skipped for a call already counted when approval was requested)
        if approved_by is None:
            breach = self._velocity_breach(record.agent_id, tool, grant)
            if breach:
                controls.append(_result("TB-07", False, breach))
                return deny(f"Velocity limit reached: {breach}")
            controls.append(_result("TB-07", True, "within limits"))
        else:
            controls.append(_result("TB-07", True, "counted when approval was requested"))

        # Gating controls. Human approval of this exact call satisfies both.
        if approved_by is not None:
            controls.append(_result("TB-08", True, f"approved by {approved_by}"))
            controls.append(_result("TB-09", True, f"approved by {approved_by}"))
            return Decision(
                effect=Effect.ALLOW, reason=f"Approved by {approved_by}", controls=controls
            )

        gate_reasons: list[str] = []

        # TB-08 Review currency
        review = record.materiality.next_review_date
        if review is not None and review < self._clock().date():
            controls.append(_result("TB-08", False, f"review was due {review.isoformat()}"))
            gate_reasons.append("materiality review is overdue")
        else:
            controls.append(_result("TB-08", True, "review is current"))

        # TB-09 Approval gate
        gate = self._approval_gate(record, grant.requires_approval, spec)
        if gate:
            controls.append(_result("TB-09", False, gate))
            gate_reasons.append(gate)
        else:
            controls.append(_result("TB-09", True, "no approval needed"))

        if gate_reasons:
            return Decision(
                effect=Effect.REQUIRE_APPROVAL,
                reason="Human approval needed: " + "; ".join(gate_reasons),
                controls=controls,
            )
        return Decision(effect=Effect.ALLOW, reason="All controls passed", controls=controls)

    @staticmethod
    def _approval_gate(record: AgentRecord, grant_requires: bool, spec: ToolSpec) -> str | None:
        if record.status == DeploymentStatus.RESTRICTED:
            return "agent is restricted, so every call needs approval"
        if grant_requires:
            return f"'{spec.name}' is granted only with per-call approval"
        if spec.writes and record.intent.oversight_mode == OversightMode.HUMAN_IN_THE_LOOP:
            return f"'{spec.name}' changes state and oversight is human-in-the-loop"
        return None

    def _velocity_breach(self, agent_id: str, tool: str, grant: Any) -> str | None:
        now = self._clock()
        for limit, window, label in (
            (grant.max_calls_per_minute, timedelta(minutes=1), "minute"),
            (grant.max_calls_per_day, timedelta(days=1), "day"),
        ):
            if limit is None:
                continue
            used = self._audit.count(
                agent_id=agent_id,
                event_type=DECISION_EVENT,
                outcomes=COUNTED_OUTCOMES,
                since=now - window,
                tool=tool,
            )
            if used >= limit:
                return f"{used} of {limit} calls to '{tool}' used in the last {label}"
        return None
