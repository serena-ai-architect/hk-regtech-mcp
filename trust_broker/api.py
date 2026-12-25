"""Governance REST API: the human side of the Trust Broker.

Agents do not use this API. It is for owners, approvers and control functions:
registering and approving deployments, deciding held actions, stopping an agent,
and reading the registry, monitoring and audit records.

Authentication here is a deliberate stub. Requests carry a shared admin key
(X-Admin-Key) and name the acting person in X-Actor. A real deployment would put
this behind the institution's SSO and derive the actor from the signed-in
identity; the role checks in the registry would stay as they are.
"""

from __future__ import annotations

import hmac
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel

from config import settings
from trust_broker.broker import TrustBroker
from trust_broker.models import (
    AgentRecord,
    ApprovalStatus,
    ApprovedIntent,
    DeploymentStatus,
    OversightAssessment,
    ReachAssessment,
)
from trust_broker.oversight import ApprovalError
from trust_broker.registry import (
    SYSTEM_ACTOR_PREFIX,
    AgentNotFoundError,
    GateNotMetError,
    NotPermittedError,
    RegistryError,
)
from trust_broker.runtime import NotConfiguredError, get_broker

router = APIRouter(prefix="/api/v1/governance", tags=["governance"])


def broker_dep() -> TrustBroker:
    try:
        return get_broker()
    except NotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def actor_dep(
    x_admin_key: Annotated[str | None, Header()] = None,
    x_actor: Annotated[str | None, Header()] = None,
) -> str:
    """Check the admin key and return the acting person's name."""
    expected = settings.trust_broker_admin_key
    if not expected:
        raise HTTPException(status_code=503, detail="Governance API is disabled: no admin key set")
    if not x_admin_key or not hmac.compare_digest(x_admin_key.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Invalid admin key")
    if not x_actor or x_actor.startswith(SYSTEM_ACTOR_PREFIX):
        raise HTTPException(status_code=400, detail="X-Actor must name a person")
    return x_actor


Broker = Annotated[TrustBroker, Depends(broker_dep)]
Actor = Annotated[str, Depends(actor_dep)]


def _guard(fn, *args: Any, **kwargs: Any) -> Any:
    """Run a broker or registry operation and translate refusals into HTTP errors."""
    try:
        return fn(*args, **kwargs)
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except NotPermittedError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GateNotMetError as exc:
        raise HTTPException(status_code=409, detail={"unmet": exc.unmet}) from exc
    except (RegistryError, ApprovalError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


# ── Request bodies ────────────────────────────────────────────────────────────


class MaterialityBody(BaseModel):
    reach: ReachAssessment
    oversight: OversightAssessment
    assessed_by: str
    next_review_date: date


class ReasonBody(BaseModel):
    reason: str


class ResumeBody(BaseModel):
    endorsed_by: str
    reason: str


class RetireBody(BaseModel):
    attestation: str


class CredentialBody(BaseModel):
    principal: str


class DecisionBody(BaseModel):
    approve: bool
    note: str = ""


class StopTestBody(BaseModel):
    tested_on: date


# ── Registry ──────────────────────────────────────────────────────────────────


@router.post("/agents", status_code=201)
def register_agent(record: AgentRecord, broker: Broker, actor: Actor) -> AgentRecord:
    """Create a deployment record at conception. It starts as PROPOSED."""
    return _guard(broker.registry.register, record, actor)


@router.get("/agents")
def list_agents(
    broker: Broker, actor: Actor, status: DeploymentStatus | None = None
) -> list[dict[str, Any]]:
    return [
        {
            "agent_id": r.agent_id,
            "name": r.name,
            "status": r.status.value,
            "is_material": r.materiality.is_material,
            "accountable_owner": r.owners.accountable_owner,
            "next_review_date": r.materiality.next_review_date,
            "version": r.version,
        }
        for r in broker.registry.list_agents(status)
    ]


@router.get("/agents/{agent_id}")
def get_agent(agent_id: str, broker: Broker, actor: Actor) -> AgentRecord:
    return _guard(broker.registry.get, agent_id)


@router.get("/agents/{agent_id}/registry-entry")
def registry_entry(agent_id: str, broker: Broker, actor: Actor) -> dict[str, Any]:
    """The record under the headings a supervisory registry asks for."""
    return _guard(broker.registry.export_entry, agent_id)


@router.get("/agents/{agent_id}/activation-gaps")
def activation_gaps(agent_id: str, broker: Broker, actor: Actor) -> dict[str, Any]:
    record = _guard(broker.registry.get, agent_id)
    return {"agent_id": agent_id, "unmet": broker.registry.activation_gaps(record)}


@router.post("/agents/{agent_id}/intent/approve")
def approve_intent(agent_id: str, broker: Broker, actor: Actor) -> AgentRecord:
    return _guard(broker.registry.approve_intent, agent_id, actor)


@router.put("/agents/{agent_id}/intent")
def amend_intent(
    agent_id: str, intent: ApprovedIntent, broker: Broker, actor: Actor
) -> dict[str, Any]:
    """Change the intent. A change that widens authority is held until re-approved."""
    record, widened = _guard(broker.registry.amend_intent, agent_id, intent, actor)
    return {
        "status": record.status.value,
        "version": record.version,
        "widened": widened,
        "in_force": not widened,
        "pending_approval": record.pending_intent is not None,
    }


@router.delete("/agents/{agent_id}/intent/pending")
def withdraw_pending_intent(agent_id: str, broker: Broker, actor: Actor) -> AgentRecord:
    return _guard(broker.registry.withdraw_pending_intent, agent_id, actor)


@router.post("/agents/{agent_id}/materiality")
def assess_materiality(
    agent_id: str, body: MaterialityBody, broker: Broker, actor: Actor
) -> dict[str, Any]:
    """Record the two-step materiality test. The caller must be the control owner."""
    record = _guard(
        broker.registry.assess_materiality,
        agent_id,
        body.reach,
        body.oversight,
        assessed_by=body.assessed_by,
        endorsed_by=actor,
        next_review_date=body.next_review_date,
    )
    return {
        "is_material": record.materiality.is_material,
        "rationale": record.materiality.rationale,
    }


@router.post("/agents/{agent_id}/stop-test")
def record_stop_test(
    agent_id: str, body: StopTestBody, broker: Broker, actor: Actor
) -> AgentRecord:
    return _guard(broker.registry.record_stop_test, agent_id, actor, body.tested_on)


@router.post("/agents/{agent_id}/activate")
def activate(agent_id: str, broker: Broker, actor: Actor) -> AgentRecord:
    return _guard(broker.registry.activate, agent_id, actor)


@router.post("/agents/{agent_id}/credentials")
def issue_credential(
    agent_id: str, body: CredentialBody, broker: Broker, actor: Actor
) -> dict[str, str]:
    """Issue a credential. The token is shown once and is not stored."""
    token = _guard(broker.issue_credential, agent_id, body.principal, actor=actor)
    return {"agent_id": agent_id, "principal": body.principal, "token": token}


# ── Intervention ──────────────────────────────────────────────────────────────


@router.post("/agents/{agent_id}/restrict")
def restrict(agent_id: str, body: ReasonBody, broker: Broker, actor: Actor) -> AgentRecord:
    return _guard(broker.registry.restrict, agent_id, actor, body.reason)


@router.post("/agents/{agent_id}/kill")
def kill(agent_id: str, body: ReasonBody, broker: Broker, actor: Actor) -> dict[str, Any]:
    """Stop the agent: suspend, revoke credentials, cancel open approvals."""
    return _guard(broker.kill, agent_id, actor=actor, reason=body.reason)


@router.post("/agents/{agent_id}/resume")
def resume(agent_id: str, body: ResumeBody, broker: Broker, actor: Actor) -> AgentRecord:
    return _guard(broker.registry.resume, agent_id, actor, body.endorsed_by, body.reason)


@router.post("/agents/{agent_id}/retire")
def retire(agent_id: str, body: RetireBody, broker: Broker, actor: Actor) -> AgentRecord:
    return _guard(broker.retire, agent_id, actor=actor, attestation=body.attestation)


# ── Approvals ─────────────────────────────────────────────────────────────────


@router.get("/approvals")
def list_approvals(
    broker: Broker,
    actor: Actor,
    agent_id: str | None = None,
    status: ApprovalStatus | None = ApprovalStatus.PENDING,
) -> list[dict[str, Any]]:
    return [
        r.model_dump(mode="json")
        for r in broker.approvals.list_requests(agent_id=agent_id, status=status)
    ]


@router.post("/approvals/{approval_id}/decision")
def decide(approval_id: str, body: DecisionBody, broker: Broker, actor: Actor) -> dict[str, Any]:
    request = _guard(
        broker.decide_approval,
        approval_id,
        approver=actor,
        approve=body.approve,
        note=body.note,
    )
    return request.model_dump(mode="json")


# ── Monitoring and audit ──────────────────────────────────────────────────────


@router.get("/agents/{agent_id}/monitoring")
def monitoring(agent_id: str, broker: Broker, actor: Actor) -> dict[str, Any]:
    return _guard(broker.monitor.snapshot, agent_id)


@router.get("/reviews-due")
def reviews_due(broker: Broker, actor: Actor) -> list[dict[str, Any]]:
    return [
        {"agent_id": r.agent_id, "next_review_date": r.materiality.next_review_date}
        for r in broker.registry.reviews_due()
    ]


@router.get("/audit")
def audit_events(
    broker: Broker,
    actor: Actor,
    agent_id: str | None = None,
    trace_id: str | None = None,
    event_type: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    events = broker.audit.events(
        agent_id=agent_id, trace_id=trace_id, event_type=event_type, limit=min(limit, 1000)
    )
    return [e.model_dump(mode="json") for e in events]


@router.get("/audit/verify")
def audit_verify(broker: Broker, actor: Actor) -> dict[str, Any]:
    """Recompute the hash chain and report whether the log is intact."""
    return broker.audit.verify_chain().model_dump()
