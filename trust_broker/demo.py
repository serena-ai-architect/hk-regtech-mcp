"""Offline walkthrough of the Agent Registry and Trust Broker.

    python -m trust_broker demo

Runs entirely in memory with the bundled compliance tools. It needs no API keys,
no database server and no network. Each step shows one control doing its job.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from trust_broker.broker import TrustBroker
from trust_broker.catalogue import build_bundled_catalogue
from trust_broker.models import (
    AgentRecord,
    BrokerResult,
    OversightAssessment,
    ReachAssessment,
    ToolGrant,
)
from trust_broker.oversight import ApprovalError
from trust_broker.registry import GateNotMetError, NotPermittedError

EXAMPLE = Path(__file__).resolve().parent.parent / "examples/agents/compliance-research-agent.json"

ACCOUNTABLE = "head.of.compliance.advisory"
TECHNICAL = "ai.platform.lead"
CONTROL = "technology.risk.manager"
APPROVER = "senior.compliance.officer"
ANALYST = "analyst.chan"
AGENT = "compliance-research-agent"


def step(number: int, title: str) -> None:
    print(f"\n{'─' * 78}\n{number}. {title}\n{'─' * 78}")


def show(label: str, result: BrokerResult) -> None:
    line = f"  {label:<46} → {result.status.value.upper()}"
    if result.failed_controls:
        line += f"  [{', '.join(result.failed_controls)}]"
    print(line)
    if result.reason:
        print(f"      {result.reason}")


async def run_demo() -> None:
    broker = TrustBroker(build_bundled_catalogue())
    registry = broker.registry

    # ── 1 ────────────────────────────────────────────────────────────────────
    step(1, "Register the agent. It cannot run until every lifecycle gate is met.")
    record = AgentRecord.model_validate_json(EXAMPLE.read_text())
    # A deliberate mistake for step 6: a market-data tool is granted, but nobody
    # approved sending data to the market-data provider.
    record.intent.tool_grants.append(ToolGrant(tool="get_technical_signals"))
    registry.register(record, TECHNICAL)
    print(f"  Registered '{AGENT}' as {registry.get(AGENT).status.value.upper()}")
    try:
        registry.activate(AGENT, ACCOUNTABLE)
    except GateNotMetError as exc:
        print("  Activation refused. Unmet conditions:")
        for gap in exc.unmet:
            print(f"    - {gap}")

    # ── 2 ────────────────────────────────────────────────────────────────────
    step(2, "Owner approves the intent; the independent control owner endorses materiality.")
    registry.approve_intent(AGENT, ACCOUNTABLE)
    today = broker.clock().date()
    assessed = registry.assess_materiality(
        AGENT,
        ReachAssessment(),  # research only: no reach over positions, obligations or operations
        OversightAssessment(),
        assessed_by=TECHNICAL,
        endorsed_by=CONTROL,
        next_review_date=today + timedelta(days=180),
    )
    print(f"  Material: {assessed.materiality.is_material}")
    print(f"  {assessed.materiality.rationale}")
    registry.record_stop_test(AGENT, CONTROL, today)
    registry.activate(AGENT, ACCOUNTABLE)
    print(f"  Status: {registry.get(AGENT).status.value.upper()}")

    # ── 3 ────────────────────────────────────────────────────────────────────
    step(3, "A call inside the approved intent runs, and the result carries provenance.")
    token = broker.issue_credential(AGENT, ANALYST, actor=TECHNICAL)
    result = await broker.call(
        token, "check_hk_compliance", {"ticker": "0700.HK", "activity_type": "ai_deployment"}
    )
    show("check_hk_compliance(ai_deployment)", result)
    rules = json.loads(result.output)["rules"]
    print(f"      {len(rules)} rules returned; provenance = {result.provenance.trust.value}")

    # ── 4 ────────────────────────────────────────────────────────────────────
    step(4, "A gated action is held until a named human approves it. Approval works once.")
    held = await broker.call(
        token,
        "assess_cross_border_risk",
        {"ticker": "0700.HK", "source_jurisdiction": "HK", "target_jurisdiction": "CN"},
    )
    show("assess_cross_border_risk(HK→CN)", held)
    show("agent tries to run it before a decision", await broker.resume(token, held.approval_id))
    try:
        broker.decide_approval(held.approval_id, approver=ANALYST, approve=True)
    except ApprovalError as exc:
        print(f"  The requesting analyst tries to approve it → refused: {exc}")
    broker.decide_approval(
        held.approval_id, approver=APPROVER, approve=True, note="Needed for the Tencent review"
    )
    print(f"  {APPROVER} approves")
    show("agent resumes the approved action", await broker.resume(token, held.approval_id))
    show("agent replays the same approval", await broker.resume(token, held.approval_id))

    # ── 5 ────────────────────────────────────────────────────────────────────
    step(5, "Velocity limit: 3 calls a minute to check_hk_compliance.")
    for n in (2, 3, 4):
        result = await broker.call(
            token, "check_hk_compliance", {"ticker": "0005.HK", "activity_type": "data_privacy"}
        )
        show(f"call {n} this minute", result)

    # ── 6 ────────────────────────────────────────────────────────────────────
    step(6, "The agent reaches past its intent three times. The monitor restricts it.")
    show(
        "ingest_document (tool never granted)",
        await broker.call(token, "ingest_document", {"ticker": "NVDA"}),
    )
    show(
        "assess_cross_border_risk(HK→US)",
        await broker.call(
            token,
            "assess_cross_border_risk",
            {"ticker": "0700.HK", "source_jurisdiction": "HK", "target_jurisdiction": "US"},
        ),
    )
    show(
        "get_technical_signals (egress not approved)",
        await broker.call(token, "get_technical_signals", {"ticker": "0700.HK"}),
    )
    snapshot = broker.monitor.snapshot(AGENT)
    for alert in snapshot["alerts"]:
        print(f"  ALERT {alert['kind']}: {alert['detail']} → action: {alert['action_taken']}")
    print(f"  Status: {registry.get(AGENT).status.value.upper()}")
    waiting = await broker.call(token, "search_hkex_filings", {"ticker": "0700.HK"})
    show("search_hkex_filings (was allowed before)", waiting)

    # ── 7 ────────────────────────────────────────────────────────────────────
    step(7, "Kill switch: the control owner stops the agent.")
    outcome = broker.kill(AGENT, actor=CONTROL, reason="Investigating the intent-drift alert")
    print(
        f"  Status {outcome['status'].upper()}, credentials revoked, "
        f"{outcome['approvals_cancelled']} held action(s) cancelled, logs preserved"
    )
    print(f"  Fallback: {outcome['fallback']}")
    show(
        "agent calls a tool after the stop",
        await broker.call(
            token, "check_hk_compliance", {"ticker": "0700.HK", "activity_type": "listing"}
        ),
    )
    show("agent resumes the cancelled action", await broker.resume(token, waiting.approval_id))

    # ── 8 ────────────────────────────────────────────────────────────────────
    step(8, "Resuming takes two people, and the agent comes back under supervision.")
    try:
        registry.resume(AGENT, TECHNICAL, CONTROL, "Looks fine to me")
    except NotPermittedError as exc:
        print(f"  The technical owner tries alone → refused: {exc}")
    registry.resume(AGENT, ACCOUNTABLE, CONTROL, "Root cause: prompt change, rolled back")
    print(
        f"  Accountable owner resumes with the control owner's endorsement → "
        f"{registry.get(AGENT).status.value.upper()}"
    )
    show(
        "the old credential is tried again",
        await broker.call(
            token, "check_hk_compliance", {"ticker": "0700.HK", "activity_type": "listing"}
        ),
    )

    # ── 9 ────────────────────────────────────────────────────────────────────
    step(9, "The audit log reconstructs a call and detects tampering.")
    check = broker.audit.verify_chain()
    print(f"  Hash chain intact: {check.ok} ({check.events_checked} events)")
    print(f"  Trace {held.trace_id[:12]}… (the approved cross-border assessment):")
    for event in broker.audit.reconstruct(held.trace_id):
        print(
            f"    #{event.seq:<3} {event.event_type:<20} {event.outcome or '':<16} by {event.actor}"
        )
    target = broker.audit.reconstruct(held.trace_id)[0].seq
    with broker.db.transaction() as conn:
        conn.execute("UPDATE audit_log SET outcome = 'allow' WHERE seq = ?", (target,))
    check = broker.audit.verify_chain()
    print(f"  Someone edits event #{target} in the database to say 'allow'.")
    print(f"  Hash chain intact: {check.ok}. {check.detail}")

    # ── 10 ───────────────────────────────────────────────────────────────────
    step(10, "The registry entry, as a supervisor would read it.")
    entry = registry.export_entry(AGENT)
    for heading, body in entry.items():
        if heading == "change_and_suspension_history":
            print(f"  {heading}:")
            for item in body:
                print(f"    v{item['version']:<2} {item['action']:<20} {item['actor']}")
        elif isinstance(body, dict):
            print(f"  {heading}: {', '.join(body.keys())}")
        else:
            print(f"  {heading}: {body}")
    print()


if __name__ == "__main__":
    import asyncio

    asyncio.run(run_demo())
