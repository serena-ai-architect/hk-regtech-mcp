# Agent Registry and Trust Broker: design

This document explains what the Trust Broker is, how a tool call moves through it, and where the reference implementation stops short of a production system.

## The problem

An MCP server hands its tools to whichever agent connects. Nothing in the protocol records who owns that agent, what it is meant to do, which tools it should be limited to, or how to stop it. A bank that puts agents into production needs all four, and needs evidence afterwards of what each agent did and under whose authority.

The Trust Broker puts one checkpoint between agents and tools. An agent presents a credential and a request. The broker identifies the agent, loads its record from the registry, runs a fixed set of controls, and then executes the call, refuses it, or holds it for a named person to decide. Every step goes into a tamper-evident log.

```mermaid
flowchart LR
    A[AI agent] -- credential + tool call --> B[Trust Broker]
    B --> C{Harness<br/>TB-01 … TB-09}
    C -- allow --> T[MCP tool]
    C -- deny --> A
    C -- hold --> H[Approver]
    H -- approve / reject --> B
    T -- result + provenance label --> A
    R[(Agent Registry)] --- B
    L[(Audit log<br/>hash-chained)] --- B
    M[Monitor] -- restrict on drift --> R
    O[Owners and<br/>control function] -- register, approve,<br/>kill, resume --> R
```

## The parts

| Part | Module | What it does |
|------|--------|--------------|
| Agent Registry | `trust_broker/registry.py` | One versioned record per agent: purpose, owners, approved intent, materiality, stop mechanism, history. Enforces lifecycle gates. |
| Materiality test | `trust_broker/materiality.py` | Deterministic two-step test: reach, then oversight. |
| Identity | `trust_broker/identity.py` | Signed credentials binding agent, principal and credential epoch. |
| Tool catalogue | `trust_broker/catalogue.py` | Reviewed facts about each tool: does it write, where does data go, is its output external. |
| Harness | `trust_broker/policy.py` | Nine deterministic controls evaluated on every call. |
| Oversight | `trust_broker/oversight.py` | Per-action approval that is genuine: substance visible, rejectable, pending until decided, single use. |
| Monitor | `trust_broker/monitoring.py` | Activity figures and intent-drift detection, computed from the audit log. |
| Audit log | `trust_broker/audit.py` | Append-only, hash-chained events. Reconstructs any call. |
| Broker | `trust_broker/broker.py` | Ties the parts together; holds the kill switch. |
| Governance API | `trust_broker/api.py` | REST endpoints for owners, approvers and the control function. |
| Governed MCP server | `mcp_server/governed.py` | The same nine tools, reachable only through the broker. |

## How a call is decided

Controls run in a fixed order. The first blocking control that fails ends the call with a refusal naming that control. If all blocking controls pass, a gating control can still hold the call for approval.

| ID | Control | Type | Refuses or holds when |
|----|---------|------|-----------------------|
| TB-01 | Lifecycle status | blocking | The agent is proposed, suspended or retired |
| TB-02 | Agent identity | blocking | The credential is forged, expired, for another agent, or from a revoked epoch |
| TB-03 | Authorised principal | blocking | The person the agent acts for is not an authorised user |
| TB-04 | Least privilege | blocking | The tool is not in the approved intent, or not in the catalogue |
| TB-05 | Argument validation | blocking | Arguments do not fit the tool, or fall outside approved values and maxima |
| TB-06 | External boundary | blocking | The tool sends data to a recipient the intent does not approve |
| TB-07 | Velocity limit | blocking | The per-minute or per-day budget for the tool is used up |
| TB-08 | Review currency | gating | The materiality review date has passed |
| TB-09 | Approval gate | gating | The grant needs approval, the agent is restricted, or the tool writes under human-in-the-loop |

None of these controls reads a prompt or asks a model for a judgement. The same call against the same record gets the same answer.

When a human approves a held call, the blocking controls run again at execution time. An agent that was stopped, or whose grant was narrowed, after the approval was given is still refused.

## Lifecycle

```
PROPOSED ──activate──▶ ACTIVE ◀──activate── RESTRICTED ◀──resume── SUSPENDED
                         │  ╲                   ▲                      ▲
                         │   ╲──restrict────────┘                      │
                         └────────────────suspend (kill switch)────────┘
any state ──retire──▶ RETIRED
```

**Activation gate.** Only the accountable owner can activate, and only when the intent is approved by that owner, the materiality assessment is endorsed by the control owner and has a future review date, the stop mechanism, its safe state, the fallback and the log location are recorded, authorised users are named, and approvers are named where approval can be required. A material agent also needs a stop-mechanism test within the last twelve months.

**Change control.** A change that only narrows an agent's authority applies at once. A change that widens it (a new tool, a raised limit, a relaxed constraint, a new external recipient, weaker oversight, a removed prohibition, a new approver) is stored as a pending intent and gives the agent nothing. The approved intent stays in force until the control owner has reassessed materiality and the accountable owner has approved the change. This closes the obvious route around approvals, where a technical owner adds themselves as an approver.

**Stopping.** `kill` suspends the agent, bumps its credential epoch so every issued credential is dead, and cancels every action that is waiting for or holding an approval. All of this happens in one transaction and the log is kept. Any named owner or approver can stop an agent. The CLI command works straight against the store, so it does not depend on the API being up.

**Resuming.** The accountable owner resumes, with the control owner's endorsement. The agent returns as RESTRICTED, where every call needs approval, and needs new credentials. Going back to ACTIVE takes the normal activation gate.

**Retirement.** The accountable owner retires the agent with an attestation of how memory, state and data were handled. Credentials are revoked and the record becomes read-only.

## Segregation of duties

| Action | Who |
|--------|-----|
| Register, propose a change, issue credentials | A named owner (credentials: technical or accountable owner) |
| Approve the intent, activate, resume, retire | Accountable owner |
| Endorse materiality, endorse a resume | Control owner, who must not be the accountable, business or technical owner |
| Approve a held action | A named approver who is not the principal that initiated it |
| Stop or restrict | Any named owner or approver; the monitor, for restriction |

## The audit log

Each event stores the hash of the previous event. Changing or deleting a past event breaks every hash after it, and `verify_chain` reports the first event that does not match.

For one tool call the log holds: the agent, the principal and the credential id; the tool and arguments; every control that ran, with its result; the decision; any approval request and who decided it; and the outcome, with duration and a digest of the output. Tool output itself is not stored.

`reconstruct(trace_id)` returns that sequence for one call.

## Monitoring

The monitor reads the audit log, so its figures and the evidence behind them are the same data. It reports decisions by outcome, calls by tool, which controls failed, tool errors, durations and overdue reviews.

It also watches for intent drift: refusals under TB-04, TB-05 or TB-06 mean the agent tried to act outside what was approved. Three in ten minutes (configurable) raises one alert and moves an ACTIVE agent to RESTRICTED. Velocity refusals are not counted as drift.

## Content from outside

Every result carries a provenance label. Output from a tool that returns external content is marked `untrusted_external` with a note that it is data and not instructions. The label is advice to the agent. The boundary is the harness: an instruction injected through external content still cannot reach a tool the agent was never granted.

## Running it

```bash
python -m trust_broker demo      # offline walkthrough, no keys or services
python -m evals.run              # scenario suite
python -m pytest tests/test_scenarios.py tests/test_trust_broker.py tests/test_governance_api.py
```

To run the governed MCP server for a real agent:

```bash
python -m trust_broker keygen >> .env
A=compliance-research-agent
python -m trust_broker register examples/agents/$A.json --actor ai.platform.lead
python -m trust_broker approve-intent $A --actor head.of.compliance.advisory
python -m trust_broker assess $A --file examples/agents/$A.json \
    --assessed-by ai.platform.lead --endorsed-by technology.risk.manager --next-review 2027-06-30
python -m trust_broker activate $A --actor head.of.compliance.advisory
export TRUST_BROKER_AGENT_TOKEN=$(python -m trust_broker token $A analyst.chan --actor ai.platform.lead)
python main.py mcp-governed
```

## What this is not

This is a reference implementation. It shows the controls working end to end and is small enough to read in an afternoon. These are the gaps between it and something a bank could run:

| Area | Here | Production |
|------|------|------------|
| Human identity | Actor names are passed in. The API checks one shared admin key. | SSO, with the actor taken from the signed-in identity and roles from the bank's entitlement system. |
| Agent identity | HMAC-signed tokens with a shared secret. | Workload identity: mTLS, OAuth 2.1 client credentials or SPIFFE, with keys in an HSM. |
| Storage | One SQLite file. | The bank's database, with the audit log shipped to write-once storage and the chain head anchored externally. |
| Enforcement point | In the same process as the tools. | A separate gateway, so that tools cannot be reached except through it. |
| Stopping | Blocks every new call. A call already handed to a tool finishes. | Cancellation of in-flight work and compensation for partial effects, per tool. |
| Argument checks | Allowed values, maxima, lengths. | Schema validation and business limits per tool, such as transaction and exposure limits. |
| Data leaving | Declared per tool in the catalogue. | Verified at the network layer and by DLP, not only declared. |
| Tool output | Stored as a digest. | Retained or redacted under the bank's records policy. |
| Notification | `export_entry` produces the record. | A process for notifying the supervisor and keeping the notification current. |
| Scale | Single node. | Distributed rate limiting and concurrent writers. |

Not built at all: accepting instructions from external agents, shared-responsibility arrangements with vendors, a model registry, and clearing an agent's memory at retirement (the record holds an attestation only).
