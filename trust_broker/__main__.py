"""Command line for the Trust Broker.

    python -m trust_broker keygen
    python -m trust_broker register <record.json> --actor <an owner>
    python -m trust_broker approve-intent <agent_id> --actor <accountable owner>
    python -m trust_broker assess <agent_id> --file <record.json> --assessed-by <name> \\
        --endorsed-by <control owner> --next-review 2027-06-30
    python -m trust_broker stop-test <agent_id> --actor <owner> --on 2026-12-18
    python -m trust_broker activate <agent_id> --actor <accountable owner>
    python -m trust_broker token <agent_id> <principal> --actor <technical owner>
    python -m trust_broker approvals [--agent <agent_id>]
    python -m trust_broker decide <approval_id> --approver <name> (--approve | --reject)
    python -m trust_broker kill <agent_id> --actor <name> --reason "..."
    python -m trust_broker export <agent_id>
    python -m trust_broker monitor <agent_id>
    python -m trust_broker verify
    python -m trust_broker demo

The kill command works straight against the store, so an agent can be stopped
from a terminal even when the API is down.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import sys
from datetime import date, timedelta
from pathlib import Path

from trust_broker.models import (
    AgentRecord,
    ApprovalStatus,
    OversightAssessment,
    ReachAssessment,
)
from trust_broker.oversight import ApprovalError
from trust_broker.registry import RegistryError


def _print(value: object) -> None:
    print(json.dumps(value, indent=2, default=str, ensure_ascii=False))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="trust_broker", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("keygen", help="Generate a signing key and an admin key")
    sub.add_parser("demo", help="Run the offline walkthrough")
    sub.add_parser("verify", help="Verify the audit hash chain")

    p = sub.add_parser("register", help="Register an agent from a JSON record")
    p.add_argument("file", type=Path)
    p.add_argument("--actor", required=True)

    p = sub.add_parser("approve-intent", help="Accountable owner approves the intent")
    p.add_argument("agent_id")
    p.add_argument("--actor", required=True)

    p = sub.add_parser("assess", help="Record the two-step materiality test")
    p.add_argument("agent_id")
    p.add_argument("--file", type=Path, required=True, help="Record JSON holding reach/oversight")
    p.add_argument("--assessed-by", required=True)
    p.add_argument("--endorsed-by", required=True, help="Must be the control owner")
    p.add_argument("--next-review", required=True, type=date.fromisoformat)

    p = sub.add_parser("stop-test", help="Record a test of the stop mechanism")
    p.add_argument("agent_id")
    p.add_argument("--actor", required=True)
    p.add_argument("--on", required=True, type=date.fromisoformat)

    p = sub.add_parser("activate", help="Move a deployment to ACTIVE")
    p.add_argument("agent_id")
    p.add_argument("--actor", required=True)

    p = sub.add_parser("token", help="Issue an agent credential")
    p.add_argument("agent_id")
    p.add_argument("principal")
    p.add_argument("--actor", required=True)
    p.add_argument("--ttl-hours", type=float, default=8.0, help="Credential lifetime (default 8)")

    p = sub.add_parser("approvals", help="List approval requests")
    p.add_argument("--agent")
    p.add_argument("--all", action="store_true", help="Include decided requests")

    p = sub.add_parser("decide", help="Approve or reject a held action")
    p.add_argument("approval_id")
    p.add_argument("--approver", required=True)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--approve", action="store_true")
    group.add_argument("--reject", action="store_true")
    p.add_argument("--note", default="")

    p = sub.add_parser("kill", help="Stop an agent and revoke its credentials")
    p.add_argument("agent_id")
    p.add_argument("--actor", required=True)
    p.add_argument("--reason", required=True)

    p = sub.add_parser("export", help="Print the registry entry")
    p.add_argument("agent_id")

    p = sub.add_parser("monitor", help="Print the monitoring snapshot")
    p.add_argument("agent_id")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)

    if args.command == "keygen":
        print(f"TRUST_BROKER_SIGNING_KEY={secrets.token_urlsafe(48)}")
        print(f"TRUST_BROKER_ADMIN_KEY={secrets.token_urlsafe(32)}")
        return 0
    if args.command == "demo":
        from trust_broker.demo import run_demo

        asyncio.run(run_demo())
        return 0

    from trust_broker.runtime import NotConfiguredError, get_broker

    try:
        broker = get_broker()
    except NotConfiguredError as exc:
        print(exc, file=sys.stderr)
        return 2

    try:
        if args.command == "register":
            record = AgentRecord.model_validate_json(args.file.read_text())
            saved = broker.registry.register(record, args.actor)
            _print({"agent_id": saved.agent_id, "status": saved.status.value})
        elif args.command == "approve-intent":
            saved = broker.registry.approve_intent(args.agent_id, args.actor)
            _print({"agent_id": saved.agent_id, "intent_approved_by": saved.intent.approved_by})
        elif args.command == "assess":
            data = json.loads(args.file.read_text()).get("materiality", {})
            saved = broker.registry.assess_materiality(
                args.agent_id,
                ReachAssessment(**data.get("reach", {})),
                OversightAssessment(**data.get("oversight", {})),
                assessed_by=args.assessed_by,
                endorsed_by=args.endorsed_by,
                next_review_date=args.next_review,
            )
            _print(
                {
                    "is_material": saved.materiality.is_material,
                    "rationale": saved.materiality.rationale,
                }
            )
        elif args.command == "stop-test":
            broker.registry.record_stop_test(args.agent_id, args.actor, args.on)
            _print({"agent_id": args.agent_id, "stop_mechanism_tested": args.on})
        elif args.command == "activate":
            saved = broker.registry.activate(args.agent_id, args.actor)
            _print({"agent_id": saved.agent_id, "status": saved.status.value})
        elif args.command == "token":
            print(
                broker.issue_credential(
                    args.agent_id,
                    args.principal,
                    actor=args.actor,
                    ttl=timedelta(hours=args.ttl_hours),
                )
            )
        elif args.command == "approvals":
            status = None if args.all else ApprovalStatus.PENDING
            _print(
                [
                    r.model_dump(mode="json")
                    for r in broker.approvals.list_requests(agent_id=args.agent, status=status)
                ]
            )
        elif args.command == "decide":
            decided = broker.decide_approval(
                args.approval_id, approver=args.approver, approve=args.approve, note=args.note
            )
            _print({"approval_id": decided.approval_id, "status": decided.status.value})
        elif args.command == "kill":
            _print(broker.kill(args.agent_id, actor=args.actor, reason=args.reason))
        elif args.command == "export":
            _print(broker.registry.export_entry(args.agent_id))
        elif args.command == "monitor":
            _print(broker.monitor.snapshot(args.agent_id))
        elif args.command == "verify":
            result = broker.audit.verify_chain()
            _print(result.model_dump())
            return 0 if result.ok else 1
    except (RegistryError, ApprovalError) as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
