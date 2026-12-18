# CHANGELOG.md

> 按时间倒序排列，最新变更在最上面。
> 每个 Claude Code session 结束前必须更新此文件。
> 超过 500 行时，将旧内容移至 docs/changelog-archive/YYYY-MM.md

---

### 2026-12-18 Session via Claude

**Summary**: 升级为 Agent 登记册 + Trust Broker 参考实现（v0.2.0），对照金管局 2026 年 11 月 agentic AI 治理讨论文件

**Changes**:
- 新增 `trust_broker/` 包：登记册与生命周期关卡 (`registry.py`)、两步重要性测试 (`materiality.py`)、agent 凭证 (`identity.py`)、工具目录 (`catalogue.py`)、九个确定性控制 TB-01…TB-09 (`policy.py`)、逐笔人工审批 (`oversight.py`)、监控与意图偏离检测 (`monitoring.py`)、哈希链审计日志 (`audit.py`)、broker 与 kill switch (`broker.py`)、治理 REST API (`api.py`)、CLI (`__main__.py`)、离线演示 (`demo.py`)
- 新增受治理的 MCP server：原有九个工具全部经过 broker (`mcp_server/governed.py`)，`python main.py mcp-governed`
- 新增场景测试集 40 个场景 (`evals/`)，以及 `tests/test_scenarios.py`、`tests/test_trust_broker.py`、`tests/test_governance_api.py`
- 新增示例 agent 登记记录 (`examples/agents/compliance-research-agent.json`)
- 新增文档：设计说明 (`docs/trust-broker.md`)、与金管局讨论文件的对照 (`docs/hkma-mapping.md`)、场景结果 (`docs/scenarios.md`)
- 规则库新增 4 条并加入 IA：ART Framework、agentic AI 讨论文件 (Project SAGE)、GenA.I. Sandbox++、IA AI Cohort Programme；规则新增可选字段 `source_url`、`status` (`engines/hk_rules_data.py`, `engines/hk_regulatory.py`, `db/models.py`)
- 修复：MCP SDK 固定为 v1 (`pyproject.toml`)，否则全新安装会装到 2.x 而无法启动
- 修复：没有 PostgreSQL 时 FastAPI 也能启动，合规工具和治理 API 不依赖它 (`main.py`)
- 清理旧名称 fin-intel-mcp (`main.py`, `config.py`)；README 重写，新增 `README_CN.md`

**Why**: 原版本是面试 demo 级别。金管局 10–11 月连续发布 ART Framework 和 agentic AI 治理讨论文件后，"agent 登记册 + harness + 人工监督 + 可追溯"成了银行正在读的词汇，这个仓库要能逐条对上

**Test status**: 离线测试 121 个通过；另有 6 个旧测试需要访问 Yahoo Finance / SEC EDGAR

**Next TODO**:
- [ ] 逐条核对 `hk_rules_data.py` 中 2026-12 之前的旧规则引用（没有 `source_url` 的条目）。面向风险条线的读者会查这些引用
- [ ] `search_hkex_filings` 仍是演示数据，接入真实数据源或在工具描述里说明
- [ ] 迁移到 MCP SDK v2 (`MCPServer`)
- [ ] 把 broker 拆成独立网关进程（MCP proxy），工具只能通过它访问
- [ ] 审批与 kill switch 的最小 Web 界面
- [ ] README 里两个相关项目链接仍指向旧账号名，确认是否需要更新
- [ ] 15 分钟英文演示录屏

**Decisions Made**: ADR-007, ADR-008, ADR-009, ADR-010

---

### 2026-03-20 Session via Claude Code

**Summary**: 项目重命名 fin-intel-mcp → hk-regtech-mcp，突出 HK 合规定位

**Changes**:
- 项目名改为 `hk-regtech-mcp`，pyproject.toml 更新 (`pyproject.toml`)
- 所有文档引用更新 (`README.md`, `README_CN.md`)

**Why**: 与 agentic-analyst 一起重命名，强调 compliance-as-infrastructure 差异化

**Next TODO**:
- [ ] AWS 部署 (EC2 + Docker)
- [ ] PyPI 发布
- [ ] Claude Desktop MCP 配置教程

**Decisions Made**: 无

---

### 2026-03-18 Session via Claude Code

**Summary**: HK 合规工具实现 — compliance-as-infrastructure pattern

**Changes**:
- 3 个 HK compliance tools: check_hk_compliance, search_hkex_filings, assess_cross_border_risk (`engines/hk_regulatory.py`)
- 结构化规则数据库: 15 rules (HKMA/SFC/PDPO/HKEX) + 6 cross-border factors (`engines/hk_rules_data.py`)
- MCP server 注册 3 个新工具 (`mcp_server/server.py`)
- 6 个新 Pydantic models: ComplianceRule, ComplianceCheckResult, HKEXFiling, HKEXFilingResult, CrossBorderRiskFactor, CrossBorderRiskResult (`db/models.py`)

**Why**: 面试差异化核心 — 将 HK 监管规则编码为可组合工具

**Decisions Made**: ADR-004 (structured rules over LLM-generated compliance)

---

### 2026-03-10 Session via Claude Code

**Summary**: 测试 + SEC EDGAR 修复 + parser 改进 + README

**Changes**:
- 3 个测试文件: test_rag_pipeline.py (10 tests), test_technical.py (4 tests), test_ingestion.py (6 tests) (`tests/`)
- SEC EDGAR client 修复: CIK 解析、filing URL 构建 (`ingestion/sec_edgar.py`)
- HTML parser 改进: XBRL 清理、SEC boilerplate 移除 (`ingestion/parser.py`)
- README 完整文档 (`README.md`, `README_CN.md`)

**Why**: 测试覆盖 + 文档完善

---

### 2026-02 Initial Build

**Summary**: 项目初始架构 — Python/FastAPI MCP Server for financial intelligence

**Changes**:
- FastAPI + MCP dual-mode 入口 (`main.py`)
- Hybrid RAG pipeline: chunker, embedder, retriever (BM25+vector+RRF), reranker, generator (`rag/`)
- 6 个 MCP 工具定义 (`mcp_server/server.py`)
- Sentiment engine: FinBERT + DeepSeek fallback (`engines/sentiment.py`)
- Technical engine: yfinance + pandas-ta (`engines/technical.py`)
- SEC EDGAR ingestion pipeline (`ingestion/`)
- PostgreSQL + pgvector schema (`db/vector_store.py`)
- 13 Pydantic models (`db/models.py`)
- Langfuse observability (`observability/langfuse_setup.py`)
- SSE streaming (`streaming/sse.py`)
- Pydantic settings (`config.py`)

**Decisions Made**: ADR-001 through ADR-003, ADR-005, ADR-006

---

### 2026-03-24 Current TODO

- [ ] AWS 部署 (EC2 + Docker Compose)
- [ ] PyPI 发布 (`pip install hk-regtech-mcp`)
- [ ] Claude Desktop MCP 配置教程（README 加一段）
- [ ] HKEX ESS API 接入（替代 demo data）
- [ ] HKMA RSS feed 自动更新规则
- [ ] 更多测试覆盖（HK compliance tools unit tests）

---

<!-- Add new entries above this line -->
