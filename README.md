# hk-regtech-mcp

**An Agent Registry and Trust Broker for MCP tools, with Hong Kong regulatory tools behind it.**

MCP gives an agent tools. It does not record who owns the agent, what it is approved to do, or how to stop it. This project adds that layer. Every tool call passes one checkpoint that identifies the agent, checks the call against an approved intent, and then runs it, refuses it, or holds it for a named person. Every step lands in a tamper-evident log.

The design follows the vocabulary of the HKMA's November 2026 *Discussion Paper on Agentic A.I. Governance in the Banking Sector*: approved intent, named owners, an agent harness, human oversight, traceability, and a registry of material agents. [docs/hkma-mapping.md](docs/hkma-mapping.md) maps each proposal to code and tests, and says what is not covered.

[中文说明](README_CN.md)

## See it in two minutes

No API keys, no database server, no network.

```bash
git clone https://github.com/serena-ai-architect/hk-regtech-mcp.git
cd hk-regtech-mcp
uv venv --python python3.12 && source .venv/bin/activate
uv pip install -e ".[dev]"

python -m trust_broker demo
```

The demo registers a compliance research agent and walks through ten steps:

1. Activation is refused until every lifecycle gate is met.
2. The owner approves the intent and the independent control owner endorses materiality.
3. A call inside the intent runs, and the result carries a provenance label.
4. A gated action is held until a named person approves it. The approval works once.
5. A velocity limit stops the fourth call in a minute.
6. Three attempts to reach past the intent trigger an alert, and the monitor restricts the agent.
7. The control owner uses the kill switch: credentials are revoked and held actions cancelled.
8. Resuming takes two people, and the agent returns under supervision.
9. The audit log reconstructs a call, then detects an edit made directly in the database.
10. The registry entry is printed under the headings a supervisor would ask for.

## How it works

```
agent ──credential + call──▶ Trust Broker ──▶ harness (TB-01 … TB-09) ──▶ MCP tool
                                  │                  │
                                  ▼                  ├── deny  → agent
                           Agent Registry            └── hold  → approver → resume
                                  │
                                  ▼
                        Audit log (hash-chained) ──▶ Monitor ──▶ restrict on drift
```

| ID | Control | Refuses or holds when |
|----|---------|-----------------------|
| TB-01 | Lifecycle status | The agent is proposed, suspended or retired |
| TB-02 | Agent identity | The credential is forged, expired or revoked |
| TB-03 | Authorised principal | The person the agent acts for is not an authorised user |
| TB-04 | Least privilege | The tool is outside the approved intent |
| TB-05 | Argument validation | Arguments fall outside approved values and limits |
| TB-06 | External boundary | The tool sends data to a recipient the intent does not approve |
| TB-07 | Velocity limit | The per-minute or per-day budget is used up |
| TB-08 | Review currency | The materiality review is overdue (held for approval) |
| TB-09 | Approval gate | The action needs a human decision (held for approval) |

The controls are deterministic code. None of them reads a prompt or asks a model for a judgement.

Design notes: [docs/trust-broker.md](docs/trust-broker.md). That document also lists the gaps between this reference implementation and a production system.

## What is tested

```bash
python -m evals.run                    # 40 scenarios, results table
python -m pytest tests/ -v             # full suite
```

The scenario suite covers identity, boundary controls, human oversight, stop and fallback, lifecycle and change control, adversarial and stressed conditions, and the materiality test. Results: [docs/scenarios.md](docs/scenarios.md).

Some examples of what the scenarios assert:

- An action approved before the kill switch does not run after it.
- A technical owner cannot add themselves as an approver and wave a call through.
- A burst of 200 concurrent calls cannot outrun a limit of 5.
- Editing or deleting a past audit event is detected at the exact event.

A few of the older tests call Yahoo Finance and SEC EDGAR and need network access. Everything about the Trust Broker runs offline.

## Run the governed MCP server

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

Point any MCP client at that command. The agent sees the same nine tools with the same parameters, plus `resume_approved_action` for a call that was held and has since been approved. Each call returns a broker result: `executed`, `denied`, `pending_approval` or `error`.

Stop the agent from another terminal at any time:

```bash
python -m trust_broker kill compliance-research-agent --actor technology.risk.manager --reason "drill"
```

The human side is also available over REST under `/api/v1/governance` (registry, approvals, kill switch, monitoring, audit). Start it with `uvicorn main:app` and set `TRUST_BROKER_ADMIN_KEY`.

## Connect an MCP client

Do the install steps under "See it in two minutes" first. Then add the server to the client's MCP configuration. Claude Desktop, Claude Code and Cursor take this shape; other clients take the same command and arguments. Replace the path with where you cloned the repository.

```json
{
  "mcpServers": {
    "hk-regtech": {
      "command": "uv",
      "args": ["--directory", "/absolute/path/to/hk-regtech-mcp", "run", "python", "main.py", "mcp"]
    }
  }
}
```

This starts the nine tools without governance. The three Hong Kong compliance tools answer with no keys and no database. A first call to try: `check_hk_compliance` with `ticker` `0005.HK` and `activity_type` `ai_deployment`.

For the governed server, complete "Run the governed MCP server" above, then change the last argument and pass the agent token:

```json
{
  "mcpServers": {
    "hk-regtech-governed": {
      "command": "uv",
      "args": ["--directory", "/absolute/path/to/hk-regtech-mcp", "run", "python", "main.py", "mcp-governed"],
      "env": { "TRUST_BROKER_AGENT_TOKEN": "<output of: python -m trust_broker token ...>" }
    }
  }
}
```

## Run in a container

```bash
docker build -t hk-regtech-mcp .

docker run -i --rm hk-regtech-mcp                                         # the nine tools over stdio
docker run --rm --entrypoint python hk-regtech-mcp -m trust_broker demo   # the offline walkthrough
```

Client configuration for the image:

```json
{
  "mcpServers": {
    "hk-regtech": {
      "command": "docker",
      "args": ["run", "-i", "--rm", "hk-regtech-mcp"]
    }
  }
}
```

The Trust Broker writes its SQLite file to `/data` inside the container; mount a volume there to keep the registry and the audit log between runs. Each version tag builds the image, pushes it to `ghcr.io/serena-ai-architect/hk-regtech-mcp` and publishes `server.json` to the official MCP Registry (see [DECISIONS.md](DECISIONS.md), ADR-012).

## The tools behind the broker

| Tool | Description | Sends data to |
|------|-------------|---------------|
| `check_hk_compliance` | Hong Kong regulatory requirements for a company or activity (HKMA, SFC, IA, PDPO, HKEX) | nowhere |
| `search_hkex_filings` | HKEX announcements and filings (demo data in this release) | nowhere |
| `assess_cross_border_risk` | Cross-border risk factors, Hong Kong, Mainland and international | nowhere |
| `search_sec_filings` | Hybrid RAG over SEC 10-K, 10-Q and 8-K filings | OpenAI embeddings, DeepSeek |
| `search_earnings_calls` | RAG over earnings call transcripts | OpenAI embeddings, DeepSeek |
| `query_knowledge_base` | General RAG over all ingested documents | OpenAI embeddings, DeepSeek |
| `analyze_sentiment` | Financial sentiment (FinBERT, or an LLM fallback) | DeepSeek |
| `get_technical_signals` | RSI, MACD, Bollinger Bands, moving averages | Yahoo Finance |
| `ingest_document` | Fetch an SEC filing into the knowledge base | SEC EDGAR, OpenAI embeddings |

The "sends data to" column is what the External boundary control (TB-06) enforces: an agent whose intent does not approve a recipient cannot use a tool that needs it.

Regulatory rules are structured data in `engines/hk_rules_data.py`, not prompt text. Entries added in December 2026 carry a `source_url` and a `status` (`in_force`, `consultation` or `programme`). Earlier entries have not been re-checked against the regulators' current text, and this data is not legal advice.

The RAG tools need PostgreSQL with pgvector plus OpenAI and DeepSeek keys; see `.env.example`. The three compliance tools and the whole Trust Broker need none of that. Run without governance using `python main.py mcp`.

## Project structure

```
hk-regtech-mcp/
├── trust_broker/                # Agent Registry + Trust Broker
│   ├── models.py                # Record, intent, owners, materiality, decisions
│   ├── registry.py              # Lifecycle gates, change control, registry entry
│   ├── materiality.py           # Two-step materiality test
│   ├── identity.py              # Agent credentials (Know Your Agent)
│   ├── catalogue.py             # Reviewed facts about each tool
│   ├── policy.py                # The harness: controls TB-01 … TB-09
│   ├── oversight.py             # Per-action human approval
│   ├── monitoring.py            # Activity figures and intent-drift detection
│   ├── audit.py                 # Hash-chained audit log
│   ├── broker.py                # The checkpoint; kill switch
│   ├── api.py                   # Governance REST API
│   ├── demo.py                  # Offline walkthrough
│   └── __main__.py              # CLI
├── mcp_server/
│   ├── server.py                # Nine MCP tools
│   └── governed.py              # The same tools behind the broker
├── evals/                       # Scenario suite
├── examples/agents/             # Example agent record
├── docs/                        # Design, HKMA mapping, scenario results
├── engines/                     # HK regulatory rules, sentiment, technical analysis
├── rag/  ingestion/  db/        # RAG pipeline, SEC EDGAR ingestion, pgvector
└── tests/
```

## Tech stack

Python 3.12, FastAPI, the MCP Python SDK (v1), Pydantic, SQLite for the Trust Broker, PostgreSQL with pgvector for RAG, Langfuse for tracing.

## Part of a larger set

1. **[AdWing](https://github.com/serenahappyhacking/AdWing.ai)**: ad copy generation (TypeScript, LangGraph.js)
2. **[Agentic Analyst](https://github.com/serenahappyhacking/agentic-analyst)**: multi-agent investment analysis (TypeScript, LangGraph.js), the first consumer of these tools
3. **hk-regtech-mcp**: governed tool layer (Python, FastAPI, MCP). This repository.

## License

Apache License 2.0. See [LICENSE](LICENSE).
