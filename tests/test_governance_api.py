"""Governance REST API and governed MCP server — uses a temporary SQLite file, no network."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from config import settings
from trust_broker import runtime

EXAMPLE = Path(__file__).parent.parent / "examples/agents/compliance-research-agent.json"
AGENT = "compliance-research-agent"
ADMIN_KEY = "test-admin-key"

OWNER = "head.of.compliance.advisory"
TECH = "ai.platform.lead"
CONTROL = "technology.risk.manager"
APPROVER = "senior.compliance.officer"
ANALYST = "analyst.chan"


@pytest.fixture
def configured(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "trust_broker_db", str(tmp_path / "tb.db"))
    monkeypatch.setattr(settings, "trust_broker_signing_key", "k" * 48)
    monkeypatch.setattr(settings, "trust_broker_admin_key", ADMIN_KEY)
    runtime.get_broker.cache_clear()
    yield
    runtime.get_broker.cache_clear()


@pytest.fixture
def client(configured):
    from main import app

    return TestClient(app)  # not used as a context manager: skips the PostgreSQL lifespan


def as_(actor: str) -> dict[str, str]:
    return {"X-Admin-Key": ADMIN_KEY, "X-Actor": actor}


def go_live(client: TestClient) -> str:
    """Take the example agent from registration to a credential, over HTTP."""
    base = f"/api/v1/governance/agents/{AGENT}"
    record = json.loads(EXAMPLE.read_text())
    assert (
        client.post("/api/v1/governance/agents", json=record, headers=as_(TECH)).status_code == 201
    )
    assert client.post(f"{base}/intent/approve", headers=as_(OWNER)).status_code == 200
    body = {
        "reach": {},
        "oversight": {},
        "assessed_by": TECH,
        "next_review_date": "2099-01-01",
    }
    assessed = client.post(f"{base}/materiality", json=body, headers=as_(CONTROL))
    assert assessed.json()["is_material"] is False
    assert client.post(f"{base}/activate", headers=as_(OWNER)).status_code == 200
    issued = client.post(f"{base}/credentials", json={"principal": ANALYST}, headers=as_(TECH))
    return issued.json()["token"]


class TestAccess:
    def test_requests_without_the_admin_key_are_refused(self, client):
        assert client.get("/api/v1/governance/agents").status_code == 401
        wrong = {"X-Admin-Key": "nope", "X-Actor": OWNER}
        assert client.get("/api/v1/governance/agents", headers=wrong).status_code == 401

    def test_api_is_disabled_when_no_admin_key_is_set(self, client, monkeypatch):
        monkeypatch.setattr(settings, "trust_broker_admin_key", "")
        assert client.get("/api/v1/governance/agents", headers=as_(OWNER)).status_code == 503

    def test_callers_cannot_pose_as_a_system_actor(self, client):
        response = client.get("/api/v1/governance/agents", headers=as_("system:monitor"))
        assert response.status_code == 400

    def test_unknown_agent_is_404(self, client):
        assert client.get("/api/v1/governance/agents/nope", headers=as_(OWNER)).status_code == 404


class TestLifecycleOverHttp:
    def test_activation_reports_unmet_gates(self, client):
        record = json.loads(EXAMPLE.read_text())
        client.post("/api/v1/governance/agents", json=record, headers=as_(TECH))
        gaps = client.get(f"/api/v1/governance/agents/{AGENT}/activation-gaps", headers=as_(TECH))
        assert len(gaps.json()["unmet"]) == 3
        refused = client.post(f"/api/v1/governance/agents/{AGENT}/activate", headers=as_(OWNER))
        assert refused.status_code == 409 and refused.json()["detail"]["unmet"]

    def test_only_the_control_owner_can_endorse_materiality(self, client):
        record = json.loads(EXAMPLE.read_text())
        client.post("/api/v1/governance/agents", json=record, headers=as_(TECH))
        body = {"reach": {}, "oversight": {}, "assessed_by": TECH, "next_review_date": "2099-01-01"}
        response = client.post(
            f"/api/v1/governance/agents/{AGENT}/materiality", json=body, headers=as_(TECH)
        )
        assert response.status_code == 403

    async def test_full_flow_approval_kill_and_audit(self, client):
        token = go_live(client)
        broker = runtime.get_broker()

        ran = await broker.call(
            token, "check_hk_compliance", {"ticker": "0700.HK", "activity_type": "ai_deployment"}
        )
        assert ran.status.value == "executed"

        held = await broker.call(token, "assess_cross_border_risk", {"ticker": "0700.HK"})
        pending = client.get("/api/v1/governance/approvals", headers=as_(APPROVER)).json()
        assert [p["approval_id"] for p in pending] == [held.approval_id]
        assert pending[0]["arguments"] == {"ticker": "0700.HK"}

        not_approver = client.post(
            f"/api/v1/governance/approvals/{held.approval_id}/decision",
            json={"approve": True},
            headers=as_(TECH),
        )
        assert not_approver.status_code == 409
        decided = client.post(
            f"/api/v1/governance/approvals/{held.approval_id}/decision",
            json={"approve": True, "note": "ok"},
            headers=as_(APPROVER),
        )
        assert decided.json()["status"] == "approved"
        assert (await broker.resume(token, held.approval_id)).status.value == "executed"

        killed = client.post(
            f"/api/v1/governance/agents/{AGENT}/kill",
            json={"reason": "drill"},
            headers=as_(CONTROL),
        )
        assert killed.json()["status"] == "suspended"
        after = await broker.call(
            token, "check_hk_compliance", {"ticker": "0700.HK", "activity_type": "listing"}
        )
        assert after.status.value == "denied"

        snapshot = client.get(
            f"/api/v1/governance/agents/{AGENT}/monitoring", headers=as_(CONTROL)
        ).json()
        assert snapshot["status"] == "suspended" and snapshot["decisions"]["deny"] == 1

        entry = client.get(
            f"/api/v1/governance/agents/{AGENT}/registry-entry", headers=as_(CONTROL)
        ).json()
        assert entry["purpose_and_status"]["deployment_status"] == "suspended"

        verify = client.get("/api/v1/governance/audit/verify", headers=as_(CONTROL)).json()
        assert verify["ok"] and verify["events_checked"] > 10
        trace = client.get(
            "/api/v1/governance/audit", params={"trace_id": held.trace_id}, headers=as_(CONTROL)
        ).json()
        assert [e["event_type"] for e in trace][:3] == [
            "TOOL_CALL_DECISION",
            "APPROVAL_REQUESTED",
            "APPROVAL_DECIDED",
        ]

    def test_widening_the_intent_is_held_for_approval(self, client):
        go_live(client)
        record = client.get(f"/api/v1/governance/agents/{AGENT}", headers=as_(TECH)).json()
        intent = record["intent"]
        intent["tool_grants"].append({"tool": "ingest_document"})
        response = client.put(
            f"/api/v1/governance/agents/{AGENT}/intent", json=intent, headers=as_(TECH)
        ).json()
        assert response["pending_approval"] and not response["in_force"]
        assert response["widened"] == ["ingest_document: new tool granted"]
        assert response["status"] == "active"


class TestGovernedMcpServer:
    async def test_same_tools_and_schemas_as_the_ungoverned_server(self, configured):
        from mcp_server.governed import build_governed_server
        from mcp_server.server import mcp_server

        governed = build_governed_server(runtime.get_broker(), "unused")
        plain = {t.name: t.inputSchema for t in await mcp_server.list_tools()}
        wrapped = {t.name: t.inputSchema for t in await governed.list_tools()}
        assert set(wrapped) == set(plain) | {"resume_approved_action"}
        for name, schema in plain.items():
            assert wrapped[name]["properties"] == schema["properties"], name
            assert wrapped[name].get("required") == schema.get("required"), name

    async def test_calls_go_through_the_broker(self, client):
        from mcp_server.governed import _govern

        token = go_live(client)
        broker = runtime.get_broker()
        check = _govern(broker, token, broker.tools["check_hk_compliance"])
        ingest = _govern(broker, token, broker.tools["ingest_document"])

        ran = json.loads(await check(ticker="0700.HK", activity_type="ai_deployment"))
        assert ran["status"] == "executed" and ran["provenance"]["trust"] == "internal"
        assert json.loads(ran["output"])["rules"]

        refused = json.loads(await ingest(ticker="NVDA"))
        assert refused["status"] == "denied" and refused["failed_controls"] == ["TB-04"]

        forged = _govern(broker, "not-a-token", broker.tools["check_hk_compliance"])
        assert json.loads(await forged(ticker="x", activity_type="y"))["status"] == "denied"
