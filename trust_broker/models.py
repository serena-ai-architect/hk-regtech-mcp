"""Data models for the Agent Registry and Trust Broker.

The shapes follow the vocabulary of the HKMA "Discussion Paper on Agentic A.I.
Governance in the Banking Sector" (November 2026): an approved intent, named
owners, a deployment record, a two-step materiality test, and records that let a
reviewer reconstruct what an agent did and under which authority.

The paper is a discussion paper, not a rule. See docs/hkma-mapping.md for how
each model maps to it and where this implementation makes its own choices.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, model_validator

# ── Enumerations ──────────────────────────────────────────────────────────────


class DeploymentStatus(StrEnum):
    """Lifecycle state of an agent deployment."""

    PROPOSED = "proposed"  # recorded at conception, cannot call tools
    ACTIVE = "active"  # in production within its approved intent
    RESTRICTED = "restricted"  # every call needs human approval
    SUSPENDED = "suspended"  # stopped; credentials revoked
    RETIRED = "retired"  # permanently withdrawn


class OversightMode(StrEnum):
    """How humans supervise the deployment."""

    HUMAN_IN_THE_LOOP = "human_in_the_loop"  # a person approves each gated action
    HUMAN_ON_THE_LOOP = "human_on_the_loop"  # a person monitors and can intervene
    HUMAN_IN_COMMAND = "human_in_command"  # a person sets limits and can withdraw


class Effect(StrEnum):
    """Outcome of a policy evaluation."""

    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTED = "executed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class CallStatus(StrEnum):
    """What the broker did with a tool call."""

    EXECUTED = "executed"
    DENIED = "denied"
    PENDING_APPROVAL = "pending_approval"
    ERROR = "error"


class TrustLabel(StrEnum):
    """Provenance label attached to every tool result handed back to an agent."""

    INTERNAL = "internal"
    UNTRUSTED_EXTERNAL = "untrusted_external"


# ── Ownership ─────────────────────────────────────────────────────────────────


class Owners(BaseModel):
    """Named people or functions behind a deployment.

    One accountable owner carries ultimate accountability. Technical and control
    owners hold roles but do not share it. The control owner must be independent
    of the people who design and run the agent.
    """

    accountable_owner: str
    business_owner: str
    technical_owner: str
    control_owner: str

    @model_validator(mode="after")
    def _control_owner_is_independent(self) -> Owners:
        if self.control_owner in {
            self.technical_owner,
            self.business_owner,
            self.accountable_owner,
        }:
            raise ValueError(
                "control_owner must be independent of the accountable, business and "
                "technical owners"
            )
        return self

    def all(self) -> set[str]:
        return {
            self.accountable_owner,
            self.business_owner,
            self.technical_owner,
            self.control_owner,
        }


# ── Approved intent ───────────────────────────────────────────────────────────


class ArgConstraint(BaseModel):
    """A deterministic check on one tool argument."""

    allowed_values: list[Any] | None = None
    max_value: float | None = None
    max_length: int | None = Field(
        default=None, description="Maximum length of a string or list argument"
    )
    required: bool = False


class ToolGrant(BaseModel):
    """Permission to use one tool, with its limits."""

    tool: str
    max_calls_per_minute: int | None = Field(default=None, ge=1)
    max_calls_per_day: int | None = Field(default=None, ge=1)
    requires_approval: bool = False
    constraints: dict[str, ArgConstraint] = Field(default_factory=dict)


class EgressApproval(BaseModel):
    """An external destination the deployment is approved to send data to."""

    recipient: str
    data_classes: list[str] = Field(default_factory=list)
    purpose: str = ""


class ApprovedIntent(BaseModel):
    """The business intent the agent is allowed to pursue, and its boundaries."""

    objective: str
    authorised_tasks: list[str] = Field(default_factory=list)
    tool_grants: list[ToolGrant] = Field(default_factory=list)
    data_classes_accessed: list[str] = Field(default_factory=list)
    external_data_egress: list[EgressApproval] = Field(default_factory=list)
    prohibited_activities: list[str] = Field(default_factory=list)
    escalation_triggers: list[str] = Field(default_factory=list)
    review_triggers: list[str] = Field(default_factory=list)
    oversight_mode: OversightMode = OversightMode.HUMAN_ON_THE_LOOP
    approvers: list[str] = Field(
        default_factory=list,
        description="People who may decide approval requests for this agent",
    )
    approved_by: str | None = None
    approved_at: datetime | None = None

    def grant_for(self, tool: str) -> ToolGrant | None:
        return next((g for g in self.tool_grants if g.tool == tool), None)

    def approved_recipients(self) -> set[str]:
        return {e.recipient for e in self.external_data_egress}


# ── Materiality (two-step test) ───────────────────────────────────────────────


class ReachAssessment(BaseModel):
    """Step 1: can the deployment affect positions, obligations or operations?"""

    positions: bool = Field(
        default=False,
        description="Moves funds, alters accounts or data, creates commitments, "
        "or determines entitlements",
    )
    obligations: bool = Field(
        default=False, description="Discharges a duty owed to an authority or market"
    )
    operations: bool = Field(
        default=False,
        description="Supports a critical operation, including monitoring that could fail silently",
    )
    significant: bool = Field(
        default=False,
        description="Reach is significant against the institution's own thresholds, "
        "taking pace into account",
    )
    inherits_reach_from: list[str] = Field(
        default_factory=list,
        description="Agents this deployment directs; it inherits their reach",
    )
    material_external_sharing_of_sensitive_data: bool = False


class OversightAssessment(BaseModel):
    """Step 2: does genuine per-action human approval stand before the harm?"""

    per_action_approval: bool = False
    approver_sees_substance: bool = False
    approver_can_reject: bool = False
    rejection_is_accepted: bool = False
    actions_pending_until_decided: bool = False
    staged_action_irreversible: bool = False

    @property
    def approval_is_genuine(self) -> bool:
        return (
            self.per_action_approval
            and self.approver_sees_substance
            and self.approver_can_reject
            and self.rejection_is_accepted
            and self.actions_pending_until_decided
        )


class MaterialityAssessment(BaseModel):
    reach: ReachAssessment = Field(default_factory=ReachAssessment)
    oversight: OversightAssessment = Field(default_factory=OversightAssessment)
    is_material: bool = False
    rationale: str = ""
    assessed_by: str | None = None
    assessed_at: datetime | None = None
    endorsed_by_control_owner: str | None = None
    next_review_date: date | None = None


# ── Deployment record ─────────────────────────────────────────────────────────


class Infrastructure(BaseModel):
    model: str = ""
    hosting: str = ""
    dependencies: list[str] = Field(default_factory=list)
    shared_components: list[str] = Field(default_factory=list)


class StopMechanism(BaseModel):
    description: str = ""
    safe_state: str = ""
    last_tested: date | None = None


class RetirementArrangements(BaseModel):
    credentials: str = "Revoked by the broker at retirement"
    memory_and_state: str = ""
    logs: str = "Audit log retained"
    data: str = ""


class AgentRecord(BaseModel):
    """One deployment record. This is the registry entry."""

    agent_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{2,62}$")
    name: str
    purpose: str
    intended_use: str = ""
    status: DeploymentStatus = DeploymentStatus.PROPOSED
    owners: Owners
    authorised_users: list[str] = Field(
        default_factory=list,
        description="Principals on whose behalf the agent may act",
    )
    intent: ApprovedIntent
    pending_intent: ApprovedIntent | None = Field(
        default=None,
        description="A proposed change that widens authority. Not in force until approved.",
    )
    pending_since: datetime | None = None
    pending_proposed_by: str | None = None
    pending_endorsed_by: str | None = None
    capabilities: list[str] = Field(default_factory=list)
    infrastructure: Infrastructure = Field(default_factory=Infrastructure)
    stop_mechanism: StopMechanism = Field(default_factory=StopMechanism)
    fallback: str = ""
    log_location: str = ""
    retirement: RetirementArrangements = Field(default_factory=RetirementArrangements)
    materiality: MaterialityAssessment = Field(default_factory=MaterialityAssessment)
    version: int = 1
    credential_epoch: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None


class HistoryEntry(BaseModel):
    """A change or suspension event kept against the record."""

    agent_id: str
    version: int
    at: datetime
    actor: str
    action: str
    detail: str = ""


# ── Runtime objects ───────────────────────────────────────────────────────────


class AgentClaims(BaseModel):
    """Verified contents of an agent credential."""

    agent_id: str
    principal: str
    epoch: int
    expires_at: datetime
    token_id: str


class ControlResult(BaseModel):
    """Result of one control in the harness."""

    control_id: str
    name: str
    passed: bool
    detail: str = ""


class Decision(BaseModel):
    effect: Effect
    reason: str
    controls: list[ControlResult] = Field(default_factory=list)

    def failed(self) -> list[ControlResult]:
        return [c for c in self.controls if not c.passed]


class ApprovalRequest(BaseModel):
    approval_id: str
    agent_id: str
    principal: str
    tool: str
    arguments: dict[str, Any]
    trace_id: str
    reason: str
    status: ApprovalStatus = ApprovalStatus.PENDING
    requested_at: datetime
    expires_at: datetime
    decided_by: str | None = None
    decided_at: datetime | None = None
    decision_note: str = ""


class Provenance(BaseModel):
    tool: str
    trust: TrustLabel
    external_sources: list[str] = Field(default_factory=list)
    note: str = ""


class BrokerResult(BaseModel):
    """What an agent receives back from the broker."""

    status: CallStatus
    trace_id: str
    tool: str
    reason: str = ""
    failed_controls: list[str] = Field(default_factory=list)
    approval_id: str | None = None
    output: Any = None
    provenance: Provenance | None = None


class AuditEvent(BaseModel):
    seq: int
    at: datetime
    event_type: str
    trace_id: str | None = None
    agent_id: str | None = None
    actor: str | None = None
    tool: str | None = None
    outcome: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    prev_hash: str
    hash: str
