"""Unit tests for Trust Broker building blocks — no database server or network required."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from evals.scenarios import AGENT, CONTROL, OWNER, TECH, USER, Lab
from trust_broker.audit import GENESIS_HASH, AuditLog, digest
from trust_broker.catalogue import ToolSpec, build_bundled_catalogue
from trust_broker.db import Database, iso
from trust_broker.identity import CredentialError, CredentialIssuer
from trust_broker.models import (
    AgentRecord,
    ApprovedIntent,
    ArgConstraint,
    EgressApproval,
    OversightMode,
    ToolGrant,
)
from trust_broker.policy import check_constraint
from trust_broker.registry import intent_widening

EXAMPLE = Path(__file__).parent.parent / "examples/agents/compliance-research-agent.json"


class TestCredentials:
    def test_round_trip(self):
        issuer = CredentialIssuer(b"k" * 32)
        token, issued = issuer.issue("agent-one", "alice", epoch=3)
        claims = issuer.verify(token)
        assert (claims.agent_id, claims.principal, claims.epoch) == ("agent-one", "alice", 3)
        assert claims.token_id == issued.token_id

    def test_tampered_payload_is_rejected(self):
        issuer = CredentialIssuer(b"k" * 32)
        token, _ = issuer.issue("agent-one", "alice", epoch=0)
        other, _ = issuer.issue("agent-two", "alice", epoch=0)
        spliced = other.split(".")[0] + "." + token.split(".")[1]
        with pytest.raises(CredentialError):
            issuer.verify(spliced)

    @pytest.mark.parametrize("bad", ["", "abc", "a.b.c", "!!!.???", "e30.签名", "e30.\udcff", None])
    def test_malformed_tokens_are_rejected(self, bad):
        with pytest.raises(CredentialError):
            CredentialIssuer(b"k" * 32).verify(bad)

    def test_short_secret_is_refused(self):
        with pytest.raises(ValueError):
            CredentialIssuer(b"short")

    def test_peek_never_raises(self):
        assert CredentialIssuer.peek_agent_id("garbage") is None
        token, _ = CredentialIssuer(b"k" * 32).issue("agent-one", "alice", epoch=0)
        assert CredentialIssuer.peek_agent_id(token) == "agent-one"


class TestConstraints:
    @pytest.mark.parametrize(
        ("value", "constraint", "ok"),
        [
            (5, ArgConstraint(max_value=10), True),
            (10, ArgConstraint(max_value=10), True),
            (10.5, ArgConstraint(max_value=10), False),
            ("10", ArgConstraint(max_value=10), False),
            (True, ArgConstraint(max_value=10), False),
            ("HK", ArgConstraint(allowed_values=["HK", "CN"]), True),
            ("hk", ArgConstraint(allowed_values=["HK", "CN"]), False),
            ("abc", ArgConstraint(max_length=3), True),
            (["a", "b", "c", "d"], ArgConstraint(max_length=3), False),
            (None, ArgConstraint(max_value=10), True),
            (None, ArgConstraint(required=True), False),
        ],
    )
    def test_check_constraint(self, value, constraint, ok):
        assert (check_constraint("arg", value, constraint) is None) is ok


class TestWideningDetection:
    def base(self) -> ApprovedIntent:
        return ApprovedIntent(
            objective="research",
            tool_grants=[
                ToolGrant(
                    tool="lookup",
                    max_calls_per_minute=5,
                    requires_approval=True,
                    constraints={
                        "top_k": ArgConstraint(max_value=10),
                        "region": ArgConstraint(allowed_values=["HK", "CN"]),
                    },
                )
            ],
            external_data_egress=[EgressApproval(recipient="vendor", data_classes=["public"])],
            prohibited_activities=["filing"],
            oversight_mode=OversightMode.HUMAN_IN_THE_LOOP,
            approvers=["a"],
        )

    def test_identical_intent_is_not_widening(self):
        assert intent_widening(self.base(), self.base()) == []

    def test_rewording_the_objective_is_not_widening(self):
        new = self.base()
        new.objective = "regulatory research"
        assert intent_widening(self.base(), new) == []

    @pytest.mark.parametrize(
        "change",
        [
            lambda i: i.tool_grants.append(ToolGrant(tool="post")),
            lambda i: setattr(i.tool_grants[0], "requires_approval", False),
            lambda i: setattr(i.tool_grants[0], "max_calls_per_minute", 6),
            lambda i: setattr(i.tool_grants[0], "max_calls_per_minute", None),
            lambda i: i.tool_grants[0].constraints.pop("top_k"),
            lambda i: setattr(i.tool_grants[0].constraints["top_k"], "max_value", 11),
            lambda i: i.tool_grants[0].constraints["region"].allowed_values.append("US"),
            lambda i: setattr(i.tool_grants[0].constraints["region"], "allowed_values", None),
            lambda i: i.external_data_egress.append(EgressApproval(recipient="other")),
            lambda i: i.external_data_egress[0].data_classes.append("customer"),
            lambda i: setattr(i, "oversight_mode", OversightMode.HUMAN_ON_THE_LOOP),
            lambda i: i.prohibited_activities.clear(),
            lambda i: i.approvers.append("b"),
        ],
    )
    def test_each_widening_is_detected(self, change):
        new = self.base()
        change(new)
        assert len(intent_widening(self.base(), new)) == 1

    @pytest.mark.parametrize(
        "change",
        [
            lambda i: i.tool_grants.clear(),
            lambda i: setattr(i.tool_grants[0], "max_calls_per_minute", 2),
            lambda i: setattr(i.tool_grants[0].constraints["top_k"], "max_value", 3),
            lambda i: i.tool_grants[0].constraints["region"].allowed_values.remove("CN"),
            lambda i: i.external_data_egress.clear(),
            lambda i: i.prohibited_activities.append("trading"),
            lambda i: i.approvers.clear(),
        ],
    )
    def test_narrowing_is_not_flagged(self, change):
        new = self.base()
        change(new)
        assert intent_widening(self.base(), new) == []


class TestAuditLog:
    def test_chain_links_each_event_to_the_one_before(self):
        audit = AuditLog(Database())
        first = audit.append("A", payload={"n": 1})
        second = audit.append("B", payload={"n": 2})
        assert first.prev_hash == GENESIS_HASH
        assert second.prev_hash == first.hash
        assert audit.verify_chain().events_checked == 2

    def test_empty_log_verifies(self):
        assert AuditLog(Database()).verify_chain().ok

    def test_digest_ignores_key_order(self):
        assert digest({"a": 1, "b": [1, 2]}) == digest({"b": [1, 2], "a": 1})
        assert digest({"a": 1}) != digest({"a": 2})

    def test_log_survives_reopening_the_file(self, tmp_path):
        path = str(tmp_path / "tb.db")
        AuditLog(Database(path)).append("A", payload={"n": 1})
        reopened = AuditLog(Database(path))
        reopened.append("B")
        assert reopened.verify_chain().events_checked == 2

    def test_timestamps_are_fixed_width_and_utc(self):
        whole_second = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
        assert iso(whole_second) == "2026-12-18T09:00:00.000000+00:00"
        assert iso(whole_second) < iso(whole_second + timedelta(microseconds=1))
        with pytest.raises(ValueError):
            iso(datetime(2026, 12, 18, 9, 0))


class TestRegistryEntry:
    async def test_export_has_every_registry_heading(self):
        lab = Lab()
        lab.go_live()
        entry = lab.broker.registry.export_entry(AGENT)
        assert set(entry) >= {
            "purpose_and_status",
            "owners_and_users",
            "capabilities_and_access",
            "infrastructure_and_dependencies",
            "stop_fallback_and_logs",
            "change_and_suspension_history",
            "retirement_arrangements",
            "materiality",
        }
        actions = [h["action"] for h in entry["change_and_suspension_history"]]
        assert actions == ["registered", "intent_approved", "materiality_assessed", "activated"]
        json.dumps(entry)  # must be serialisable as-is

    async def test_every_registry_change_is_audited(self):
        lab = Lab()
        lab.go_live()
        lab.broker.kill(AGENT, actor=CONTROL, reason="test")
        history = lab.broker.registry.history(AGENT)
        audited = [
            e
            for e in lab.broker.audit.events(agent_id=AGENT)
            if e.event_type in ("AGENT_CHANGED", "STATUS_CHANGED")
        ]
        assert len(audited) == len(history)
        assert lab.broker.registry.get(AGENT).version == len(history)

    async def test_trace_reconstructs_a_call(self):
        lab = Lab()
        token = lab.go_live()
        result = await lab.broker.call(token, "lookup", {"topic": "ai", "top_k": 3})
        decision, outcome = lab.broker.audit.reconstruct(result.trace_id)
        assert decision.actor == USER and decision.tool == "lookup"
        assert decision.payload["arguments"] == {"topic": "ai", "top_k": 3}
        assert [c["control_id"] for c in decision.payload["controls"]] == [
            f"TB-0{n}" for n in range(1, 10)
        ]
        assert outcome.outcome == "success"
        assert outcome.payload["output_digest"] == digest(result.output)
        assert "output" not in outcome.payload, "tool output is stored as a digest only"


class TestBundledCatalogue:
    def test_example_record_is_valid_and_only_grants_catalogued_tools(self):
        record = AgentRecord.model_validate_json(EXAMPLE.read_text())
        catalogue = build_bundled_catalogue()
        assert {g.tool for g in record.intent.tool_grants} <= set(catalogue)
        for grant in record.intent.tool_grants:
            needed = set(catalogue[grant.tool].external_destinations)
            assert needed <= record.intent.approved_recipients()

    def test_catalogue_covers_every_tool_on_the_server(self):
        import asyncio

        from mcp_server.server import mcp_server

        on_server = {t.name for t in asyncio.run(mcp_server.list_tools())}
        assert on_server == set(build_bundled_catalogue())

    def test_bind_applies_defaults_and_rejects_unknown_arguments(self):
        async def tool(a: str, b: int = 2) -> str:
            return a * b

        spec = ToolSpec("tool", tool)
        assert spec.bind({"a": "x"}) == {"a": "x", "b": 2}
        with pytest.raises(TypeError):
            spec.bind({"a": "x", "c": 1})

    async def test_example_agent_runs_against_the_real_compliance_tools(self):
        lab = Lab()
        from trust_broker.broker import TrustBroker
        from trust_broker.models import OversightAssessment, ReachAssessment

        broker = TrustBroker(build_bundled_catalogue(), clock=lab.clock)
        record = AgentRecord.model_validate_json(EXAMPLE.read_text())
        reg = broker.registry
        reg.register(record, record.owners.technical_owner)
        reg.approve_intent(record.agent_id, record.owners.accountable_owner)
        reg.assess_materiality(
            record.agent_id,
            ReachAssessment(),
            OversightAssessment(),
            assessed_by=record.owners.technical_owner,
            endorsed_by=record.owners.control_owner,
            next_review_date=lab.clock().date() + timedelta(days=90),
        )
        reg.activate(record.agent_id, record.owners.accountable_owner)
        token = broker.issue_credential(
            record.agent_id, "analyst.chan", actor=record.owners.technical_owner
        )
        result = await broker.call(
            token, "check_hk_compliance", {"ticker": "0700.HK", "activity_type": "ai_deployment"}
        )
        assert result.status.value == "executed"
        assert json.loads(result.output)["rules"]
        refused = await broker.call(
            token,
            "check_hk_compliance",
            {"ticker": "AAPL", "activity_type": "x", "jurisdiction": "US"},
        )
        assert refused.failed_controls == ["TB-05"]


def test_owner_names_used_in_scenarios_are_distinct():
    assert len({OWNER, TECH, CONTROL, USER}) == 4
