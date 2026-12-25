# CLAUDE.md — hk-regtech-mcp

## Project Identity

**hk-regtech-mcp**: Agent 登记册 + Trust Broker，后接 HK RegTech MCP 工具。9 个可组合 MCP 工具（6 金融智能 + 3 HK 合规），全部可经治理层（身份、意图、审批、kill switch、审计）访问。

**定位**：独立 Skill Layer，不绑定特定 orchestrator。上层 [agentic-analyst](../agentic-analyst/) 是参考实现之一。

## Tech Stack

- **Language**: Python 3.12
- **Framework**: FastAPI + MCP SDK (mcp[cli] v1, pinned <2)
- **Governance store**: SQLite (stdlib) for registry, approvals, audit log
- **Database**: PostgreSQL + pgvector (Supabase)
- **RAG**: Hybrid retrieval (BM25 + vector + RRF fusion)
- **Embeddings**: OpenAI text-embedding-3-small (1536-dim)
- **LLM (RAG generation)**: DeepSeek-V3
- **Sentiment**: FinBERT (local, via transformers) / DeepSeek fallback
- **Technical Analysis**: yfinance + pandas (RSI, MACD, Bollinger, MA; formulas in `engines/technical.py`)
- **Ingestion**: SEC EDGAR API + HTML parser
- **Observability**: Langfuse (all tool calls traced)
- **Streaming**: Server-Sent Events (SSE)
- **Testing**: pytest + pytest-asyncio (152 tests; 5 need network access) + 40-scenario suite in `evals/`
- **Linting**: Ruff (Python 3.12, line-length 100)

## MCP Tools (9 total)

| Tool | Category |
|------|----------|
| search_sec_filings | Financial (RAG) |
| search_earnings_calls | Financial (RAG) |
| analyze_sentiment | Financial (FinBERT) |
| get_technical_signals | Financial (yfinance) |
| ingest_document | Financial (SEC EDGAR) |
| query_knowledge_base | Financial (RAG) |
| check_hk_compliance | HK Compliance |
| search_hkex_filings | HK Compliance |
| assess_cross_border_risk | HK Compliance |

## Current Focus (as of 2026-12-25)

- **v0.2.1**: `get_technical_signals` 修复（数据不足的指标标记为不可用、输出带数据来源，见 ADR-011）；映射文档和三条规则引用已更正

- **v0.2.0**: Agent 登记册 + Trust Broker 参考实现已完成（`trust_broker/`），对照金管局 2026-11 agentic AI 治理讨论文件；设计见 `docs/trust-broker.md`
- HK compliance tools：structured rules database, 19 rules（HKMA/SFC/IA/PDPO/HKEX）, 6 cross-border factors
- **Next**: 核对其余旧规则引用（无 `source_url` 的条目）；本机联网实跑 `get_technical_signals`
- **Next**: broker 拆成独立网关进程；审批 / kill switch 的最小 Web 界面
- **Next**: 迁移 MCP SDK v2；HKEX 真实数据替代 demo data
- 新增 MCP 工具时必须同时登记到 `trust_broker/catalogue.py`

## Session Protocol

### Start of Session
1. Read `AGENTS.md` to understand architecture, tools, and pipelines.
2. Read `CHANGELOG.md` (latest TODO section) to understand current state and next steps.
3. Confirm understanding before proceeding.

### During Work
- For any architectural decision, document it in `DECISIONS.md` before implementing.

### End of Session (MANDATORY)
Update `CHANGELOG.md` with:
- What changed (summary + file list)
- Why it changed
- What to do next (TODO for next session)
- If architecture changed → also update `AGENTS.md`
- If a design decision was made → also update `DECISIONS.md`

## File Roles

| File | Role | Update Frequency |
|------|------|-----------------|
| `CLAUDE.md` | Identity + stack + protocol + preferences (auto-loaded) | When phase changes |
| `AGENTS.md` | Architecture + tools + pipelines + DB schema | When architecture changes |
| `CHANGELOG.md` | Session changes + TODO (relay baton between sessions) | Every session end |
| `DECISIONS.md` | ADRs — why A not B (prevents re-debating) | When decisions made |

## Coding Preferences

- Type hints on all functions
- Pydantic models for all data structures
- Async-first (asyncpg, httpx, FastAPI)
- Google-style docstrings
- Error handling: raise descriptive exceptions, don't swallow errors silently
- Tests: pytest with `@pytest.mark.asyncio` for async functions
