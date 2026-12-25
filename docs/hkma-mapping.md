# Mapping to the HKMA discussion paper on agentic AI governance

In November 2026 the HKMA published a *Discussion Paper on Agentic A.I. Governance in the Banking Sector*. The paper builds on the ART Framework announced in October 2026. This page maps each proposal in that paper to the part of this repository that implements it and the tests that exercise it.

**Read this first**

- The paper is a discussion paper. It asks for views and creates no obligations. Comments are due by 1 February 2027.
- This mapping is one reading of the paper, made to show how its proposals could work in code. It is not a compliance assessment, and nothing here has been reviewed by the HKMA.
- Section numbers refer to the November 2026 text and were rechecked against its table of contents in December 2026. The wording here is a paraphrase, so check it against the paper before quoting: [HKMA discussion paper (PDF)](https://www.hkma.gov.hk/media/eng/doc/key-information/press-release/2026/20261102e3a1.pdf).

## The five core elements

| Element in the paper | What the paper asks for, in brief | Implementation | Scenarios |
|---|---|---|---|
| Intent-anchored accountability | Each agent acts toward an approved business intent within delegated authority. Named people stay accountable; the control owner is independent. | `ApprovedIntent` and `Owners` in `models.py`. The intent records objective, tasks, tool grants, data accessed, data leaving, limits, prohibitions, escalation and review triggers, oversight mode. `Owners` rejects a control owner who is also another owner. | LC-01, LC-02, LC-08 |
| Lifecycle governance | Controls at design, activation, operation, material change and retirement. Stop and fallback tested. Retirement clears credentials, memory and access. | Lifecycle states and gates in `registry.py`: `activate`, `amend_intent`, `suspend`, `resume`, `retire`, `record_stop_test`. | LC-01 to LC-07 |
| Agent harness (7.1) | Limits enforced technically and not through prompts: least privilege, deterministic checks, limits, approval gates, velocity limits, and change controls that stop an agent extending its own authority. | Controls TB-01 to TB-09 in `policy.py`. Agents have no path to the registry; widening changes are held as pending intents. | BD-01 to BD-07, LC-03, LC-03b, AD-05 |
| Human oversight and intervention (7.2) | Human-in-the-loop, on-the-loop and in-command. A stop mechanism that reaches a safe state. Powers to restrict and to fall back. A formal approval step alone is not meaningful oversight. | `OversightMode`; `oversight.py` for approvals; `broker.kill`, `registry.restrict`, `registry.resume`. | OV-01 to OV-06, ST-01 to ST-04 |
| Traceability (7.3) | Records that reconstruct instructions, identities, tools and data used, permissions relied on, approvals, controls triggered and outcomes. | Hash-chained log in `audit.py`; `reconstruct(trace_id)`. | AD-04, ST-05, `test_trace_reconstructs_a_call` |

## Registry of material AI agents (section 8)

| Proposal | Implementation | Scenarios |
|---|---|---|
| A deployment record created at conception and updated at production, material change, suspension and retirement (7.3, 8.3) | `AgentRecord`, versioned on every change, with `agent_history`. | `test_every_registry_change_is_audited` |
| Entry contents: purpose and status; owners and authorised users; capabilities, access and data leaving the institution; infrastructure and dependencies; stop mechanism, fallback and log locations; change and suspension history and retirement arrangements; materiality assessment, rationale and next review date (7.3) | `registry.export_entry()` returns the record under these headings. Also at `GET /api/v1/governance/agents/{id}/registry-entry`. | `test_export_has_every_registry_heading` |
| Contents of a notification to the HKMA: accountability, visibility, human oversight and intervention, operating boundaries and safeguards, and a technical overview (8.2, Exhibit 3) | No export in this layout. `export_entry()` holds the source data for most of it. See "Not covered". | |
| Two-step materiality test. Step 1, reach: positions, obligations, operations, judged for significance, with reach inherited from directed agents. Step 2, oversight: genuine per-action approval, and whether the staged action is irreversible (8.1) | `materiality.assess_materiality()`. Binary result with the deciding step in the rationale. | MT-01 |
| Approval is genuine only if the approver sees the substance, can reject, the rejection is accepted, and the action stays pending (8.1) | `OversightAssessment.approval_is_genuine` for the assessment. `ApprovalService` behaves this way at run time. | OV-01, OV-02, OV-04 |
| An independent control owner endorses the materiality assessment (8.1) | `registry.assess_materiality()` refuses anyone but the control owner. | LC-08 |
| Reassess after a material change (8.1) | A widening change cannot come into force until the control owner has reassessed. | LC-03 |
| Stop mechanism and fallback retested at least annually and after material change (8.3) | Activation gate for material agents requires a test within twelve months. | LC-06 |
| Review dates kept current (8.3) | TB-08 holds calls for approval once the review date passes; `registry.reviews_due()`. | LC-05 |

## Interactions beyond the institution (section 9)

| Proposal | Implementation | Scenarios |
|---|---|---|
| External connections approved in advance (9.1) | Each tool declares its external recipients in the catalogue. TB-06 refuses a call unless the intent approves every one. | BD-06 |
| External content treated as untrusted input (9.1) | Provenance label on every result. | AD-03 |
| Know Your Agent: verify an agent's identity, its principal and its delegated authority (9.3) | Credential binds agent, principal and epoch (TB-02, TB-03). Delegated authority is the registry record. | ID-01 to ID-05, AD-06 |

## Not covered

| Proposal | Status |
|---|---|
| Notification to the HKMA, before or after deployment (8.2) | A process between the institution and the supervisor. `export_entry` produces the content; nothing sends it. |
| A sector-wide registry, central or decentralised (8.3) | Out of scope. This is an institution's internal registry. |
| Shared models and dependencies assessed collectively (8.1) | `Infrastructure.shared_components` records them. No collective assessment. |
| Different forms of external agent interaction; accepting and executing instructions from external agents (9.2, 9.4) | Not built. The broker governs an institution's own agents calling tools. |
| Shared responsibility frameworks (9.5) | Not built. |
| Notification contents in the Exhibit 3 layout, including the technical overview (8.2) | Partly. The record holds owners, purpose, oversight, boundaries, the tools catalogue, identity, execution controls and logging. There is no export in the Exhibit 3 layout, no model registry, no dependency map, and no fields for data storage or retention. |
| Annual attestation by the accountable owner; independent validation; internal audit (8.3) | Not built. An attestation exists at retirement only. |
| Evidence of stop-mechanism tests: activation, timing, in-flight actions, fallback continuity (7.2, 8.3) | Partly. `record_stop_test` stores the date, and any named owner can record it. The result of the test is not stored. |
| Five agentic incident types (8.3) | Not classified. Off-intent attempts raise a drift alert and every refusal is logged, but nothing records an incident. A failed stop and a silent failure of a monitoring agent are not detected. |
| Versioned records of tools, permissions and data access (7.1) | Partly. Agent records are versioned. Tool catalogue entries have no version, reviewer or review date. |
| Testing under stressed or adversarial conditions | The scenario suite is a start: 40 scenarios. It is not a red-team exercise against a live model. |
| Vendor due diligence, contracts, exit planning | Organisational. Not a code matter. |

## Where this could inform a response to the paper

The paper asks questions that a working implementation can speak to. These are the ones this repository bears on.

| Question | What building this showed |
|---|---|
| 7A. Should controls be technically enforceable, and what evidence shows permissions stay within approved authority? | Every decision event lists each control and its result, so "permissions stayed within approval" becomes a query over the log. The control that needed the most care was change control: a per-call approval gate is weak if the person who can edit the approver list is not separated from the person who approves. |
| 7B. How can genuine approval and timely stop be assured? | Approval has to be re-checked at execution, not only at decision time. Otherwise an action approved before a stop can still run after it (ST-02). |
| 7C. What should a deployment record contain, and what does it cost to maintain? | The record here has about twenty top-level fields, and most are written once. The recurring cost is the materiality reassessment on each widening change, which argues for making narrowing changes free of re-approval. |
| 8A. Is per-action approval a valid second step? | Only with the conditions the paper lists (the approver sees the substance and can reject, a rejection is accepted, the action stays pending), plus one the paper implies: the approver must not be the initiator (OV-04). |
| 8C. What notification content is proportionate? | The headings in `export_entry` can be produced automatically from the internal record, so a notification need not be a separate document. |
| 9B. What arrangements would authenticate agents and their principals? | Binding the principal into the credential means every log line names both the agent and the person it acted for. Epoch-based revocation gives a stop that does not depend on reaching the agent. |
