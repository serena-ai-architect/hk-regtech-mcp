"""Monitoring of agent behaviour against its approved intent.

Everything here is computed from the audit log, so the numbers a supervisor sees
and the evidence behind them are the same data.

Drift detection watches for an agent repeatedly reaching past its intent: asking
for tools it was not granted, arguments outside its limits, or external
recipients it was not approved to use. A few of those in a short window is a
signal that the agent, its prompt, or something feeding it has changed. The
monitor raises an alert and, if configured, restricts the agent so that every
further call needs a human.
"""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from typing import Any

from pydantic import BaseModel

from trust_broker.audit import AuditLog
from trust_broker.db import Clock, utc_now
from trust_broker.models import DeploymentStatus
from trust_broker.policy import DECISION_EVENT
from trust_broker.registry import AgentRegistry, RegistryError

MONITOR_ACTOR = "system:monitor"
ALERT_EVENT = "ALERT"
# Denials that mean the agent tried to act outside its approved intent.
OFF_INTENT_CONTROLS = ("TB-04", "TB-05", "TB-06")


class MonitorConfig(BaseModel):
    drift_threshold: int = 3
    drift_window: timedelta = timedelta(minutes=10)
    auto_restrict: bool = True


class Alert(BaseModel):
    agent_id: str
    kind: str
    detail: str
    action_taken: str = "none"


class Monitor:
    def __init__(
        self,
        audit: AuditLog,
        registry: AgentRegistry,
        clock: Clock = utc_now,
        config: MonitorConfig | None = None,
    ) -> None:
        self._audit = audit
        self._registry = registry
        self._clock = clock
        self.config = config or MonitorConfig()

    def check_drift(self, agent_id: str) -> Alert | None:
        """Raise one alert when off-intent attempts reach the threshold in the window."""
        since = self._clock() - self.config.drift_window
        attempts = [
            e
            for e in self._audit.events(agent_id=agent_id, event_type=DECISION_EVENT, since=since)
            if e.outcome == "deny"
            and any(c in OFF_INTENT_CONTROLS for c in e.payload.get("failed_controls", []))
        ]
        if len(attempts) < self.config.drift_threshold:
            return None
        already = [
            e
            for e in self._audit.events(agent_id=agent_id, event_type=ALERT_EVENT, since=since)
            if e.outcome == "intent_drift"
        ]
        if already:
            return None

        tools = sorted({e.tool for e in attempts if e.tool})
        alert = Alert(
            agent_id=agent_id,
            kind="intent_drift",
            detail=(
                f"{len(attempts)} attempts outside the approved intent in "
                f"{int(self.config.drift_window.total_seconds() // 60)} minutes "
                f"(tools: {', '.join(tools)})"
            ),
        )
        if self.config.auto_restrict:
            try:
                record = self._registry.get(agent_id)
                if record.status == DeploymentStatus.ACTIVE:
                    self._registry.restrict(agent_id, MONITOR_ACTOR, alert.detail)
                    alert.action_taken = "restricted"
            except RegistryError:
                alert.action_taken = "restrict_failed"
        self._audit.append(
            ALERT_EVENT,
            agent_id=agent_id,
            actor=MONITOR_ACTOR,
            outcome=alert.kind,
            payload={"detail": alert.detail, "action_taken": alert.action_taken},
        )
        return alert

    def snapshot(self, agent_id: str, window: timedelta = timedelta(hours=1)) -> dict[str, Any]:
        """Activity summary for one agent over a recent window."""
        since = self._clock() - window
        decisions = self._audit.events(agent_id=agent_id, event_type=DECISION_EVENT, since=since)
        results = self._audit.events(agent_id=agent_id, event_type="TOOL_CALL_RESULT", since=since)
        alerts = self._audit.events(agent_id=agent_id, event_type=ALERT_EVENT, since=since)

        by_outcome = Counter(e.outcome for e in decisions)
        by_tool = Counter(e.tool for e in decisions if e.tool)
        failed_controls: Counter[str] = Counter()
        for e in decisions:
            failed_controls.update(e.payload.get("failed_controls", []))
        durations = [e.payload["duration_ms"] for e in results if "duration_ms" in e.payload]
        record = self._registry.get(agent_id)
        return {
            "agent_id": agent_id,
            "status": record.status.value,
            "window_minutes": int(window.total_seconds() // 60),
            "decisions": {
                "total": len(decisions),
                "allow": by_outcome.get("allow", 0) + by_outcome.get("allow_approved", 0),
                "deny": by_outcome.get("deny", 0),
                "require_approval": by_outcome.get("require_approval", 0),
            },
            "calls_by_tool": dict(by_tool),
            "failed_controls": dict(failed_controls),
            "off_intent_attempts": sum(failed_controls[c] for c in OFF_INTENT_CONTROLS),
            "tool_errors": sum(1 for e in results if e.outcome == "error"),
            "avg_duration_ms": round(sum(durations) / len(durations), 1) if durations else None,
            "alerts": [{"kind": e.outcome, "at": e.at.isoformat(), **e.payload} for e in alerts],
            "review_overdue": (
                record.materiality.next_review_date is not None
                and record.materiality.next_review_date < self._clock().date()
            ),
        }
