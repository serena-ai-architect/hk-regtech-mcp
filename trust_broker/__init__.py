"""Agent Registry and Trust Broker for MCP tools.

A governance layer that sits between an AI agent and the tools it calls:

    agent ──credential──▶ TrustBroker ──▶ policy harness ──▶ MCP tool
                              │                │
                              ▼                ▼
                        Agent Registry    Audit log (hash-chained)

See docs/trust-broker.md for the design and docs/hkma-mapping.md for how each
part maps to the HKMA discussion paper on agentic AI governance.
"""

from trust_broker.broker import TrustBroker
from trust_broker.models import AgentRecord, BrokerResult, CallStatus, DeploymentStatus

__all__ = ["AgentRecord", "BrokerResult", "CallStatus", "DeploymentStatus", "TrustBroker"]
__version__ = "0.2.0"
