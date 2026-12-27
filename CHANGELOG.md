# CHANGELOG.md

> 按时间倒序排列，最新变更在最上面。
> 每个 Claude Code session 结束前必须更新此文件。
> 超过 500 行时，将旧内容移至 docs/changelog-archive/YYYY-MM.md

---

### 2026-12-27 Session via Claude（容器镜像与官方 Registry）

**Summary**: 加容器镜像、`server.json` 和发布流程，为进官方 MCP Registry 做准备（ADR-012）

**Changes**:
- 新增 `Dockerfile`、`.dockerignore`：`python:3.12-slim`，只装运行依赖，非 root 用户，默认命令 `python main.py mcp`；Trust Broker 的数据库默认写到 `/data`
- 新增 `server.json`：官方 Registry 的元数据，服务器名 `io.github.serena-ai-architect/hk-regtech-mcp`，包类型 `oci`
- 新增 `.github/workflows/container.yml`：PR 上构建镜像并实连；版本 tag 上推镜像到 GHCR，再用 OIDC 发布到 Registry
- 新增 `scripts/smoke_mcp.py`：用 MCP 客户端连上给定命令启动的服务，检查九个工具和一次 `check_hk_compliance` 调用
- `README.md`、`README_CN.md`：新增"在容器里运行"一节
- `DECISIONS.md`：ADR-012

**Why**: 官方 Registry 是其他目录的上游，进去需要一个公开的包或镜像。镜像这条路不用重组代码，也不用新账号

**Test status**: 本次环境没有容器运行时，镜像没有在本地构建。本地验证的是等价步骤：干净导出的源码加只装依赖的环境，`scripts/smoke_mcp.py` 通过（9 个工具，`check_hk_compliance` 返回 19 条里的 6 条），离线演示跑通，`TRUST_BROKER_DB` 环境变量生效。镜像构建本身由 PR 上的 CI 验证。**发布这一段（推 GHCR、发布到 Registry）要到第一次打 tag 才会真正运行**

**Next TODO**:
- [ ] 合并后打 tag `v0.2.1` 触发首次发布，看 Actions 里两个 job 是否都通过
- [ ] 首次发布后到 GHCR 确认镜像是公开的；如果是私有的，改成公开后重跑 publish job
- [ ] 发布成功后在 README 的容器一节补上 `ghcr.io` 的拉取命令，再考虑加 arm64

---

### 2026-12-27 Session via Claude

**Summary**: 分发准备：加 Apache-2.0 许可证，补 MCP 客户端配置示例、`glama.json`、包元数据；README 把受治理服务的工具数写准确

**Changes**:
- 新增 `LICENSE`（Apache License 2.0 标准文本）；`pyproject.toml` 加 `license`、`license-files`；两份 README 末尾加许可证一节
- `README.md`、`README_CN.md`：新增"接入 MCP 客户端"一节，给出不经治理层和受治理两种配置（`uv --directory … run python main.py mcp` / `mcp-governed`）；受治理服务的描述补上第十个工具 `resume_approved_action`
- 新增 `glama.json`：在 Glama 目录认领维护者身份用
- `pyproject.toml`：补 `readme`、`authors`、`keywords`、`[project.urls]`

**Why**: 仓库此前没有许可证、没有 topics，没有被任何 MCP 目录收录，访客也找不到客户端配置。这些是收录和首次试用的前置条件。本次不改任何运行逻辑

**Test status**: 152 个测试中 147 个通过，40/40 场景通过（5 个失败的测试需要访问 Yahoo Finance / SEC EDGAR，本次环境访问不了）。两段客户端配置都用 MCP 客户端实连过：不经治理层列出 9 个工具，`check_hk_compliance` 可调用；受治理列出 10 个工具，调用返回 `executed`

**Next TODO**:
- [ ] 在 GitHub 上设置 topics 和 About 描述（About 仍是旧定位）
- [ ] 提交目录：Glama、LobeHub、mcp.so、MCP Market
- [ ] `check_hk_compliance` 对不认识的 `activity_type`（例如 `banking`）返回空列表且无提示
- [ ] MCP 握手时自报的版本是 SDK 的版本号，不是项目版本

---

### 2026-12-25 Session via Claude

**Summary**: v0.2.1：修复 `get_technical_signals`，更正金管局讨论文件的映射和三条规则引用

**Changes**:
- `engines/technical.py` 重写：
  - 六个月窗口算不出 200 日均线时，原代码把 SMA50 当作 SMA200 输出并写 "death cross"。现在标记为 `available=false`，写明需要多少根日线，不参与总体信号
  - RSI、MACD 的 strong 分支原来永远走不到（先判断了弱阈值），已调整顺序
  - MACD 阈值由绝对差值改为占最新收盘价的百分比（0.25% / 0.75%）
  - 四个指标改为直接用 pandas 计算，去掉 `pandas-ta` 依赖 (`pyproject.toml`)
  - 计算与取数分开：`compute_technical_analysis(close, ticker, period)` 可离线调用，也可喂入其他数据源的日线
- `db/models.py`：`TechnicalIndicator.available`；`TechnicalAnalysis` 新增 `data_source`、`price_basis`、`currency`、`bars`、`first_bar`、`last_bar`、`notes`、`disclaimer`
- 新增 `tests/test_technical_compute.py`：25 个离线测试
- `trust_broker/models.py`、`trust_broker/materiality.py`：`OversightAssessment` 新增 `rejection_is_accepted`，对应讨论文件 8.1 节"拒绝被接受"这一条件；MT-01 增加第八个用例，并标明前四个用例出自 Exhibit 2 (`evals/scenarios.py`, `examples/agents/compliance-research-agent.json`, `docs/scenarios.md`)
- `docs/hkma-mapping.md`：
  - 讨论文件建基于 ART 框架，不属于 Project SAGE（两者同日发布，是两件事）
  - 记录字段清单的章节号由 8.2 改为 7.3；新增一行说明 8.2 / Exhibit 3 的通知内容
  - 7A、8A 两个问题的转述按原文收紧
  - "Not covered" 新增五项：Exhibit 3 结构的导出、问责人年度声明、停止机制测试证据、五类事件、工具目录版本
- `engines/hk_rules_data.py`：讨论文件标题去掉 "(Project SAGE)"；核对并更正三条引用，补 `source_url`
  - 《稳定币条例》(Cap. 656)：2025-05-30 刊宪，2025-08-01 生效（原写"2025 年 3 月刊宪"）
  - 证监会通函：《Use of generative AI language models》，2024-11-12（原写 2025 年，标题和摘要也不准确）
  - 私隐专员公署：*Guidance on the Ethical Development and Use of Artificial Intelligence*（2021 年 8 月）和 *Artificial Intelligence: Model Personal Data Protection Framework*（2024 年 6 月）是两份文件（原来合成一条并写作 2024 年）
- 版本号 0.2.1 (`pyproject.toml`, `main.py`, `trust_broker/__init__.py`)；`AGENTS.md`、`CLAUDE.md` 同步

**Why**: 腾讯 WorkBuddy 的来信点名要用 0700.HK 六个月日线对比 `get_technical_signals`，而这正是原代码出错的窗口。映射文档和规则引用是面试官和风险条线读者会核对的部分

**Test status**: 152 个测试中 147 个通过，40/40 场景通过。5 个失败的测试需要访问 Yahoo Finance / SEC EDGAR，本次环境访问不了。**`get_technical_signals` 的联网取数路径这次没有实跑**，只验证了离线计算

**Next TODO**:
- [ ] 本机联网实跑：`python -c "import asyncio; from engines.technical import get_technical_signals as f; print(asyncio.run(f('0700.HK','6mo')).model_dump_json(indent=2))"`，确认取数、`currency` 字段和日线数量
- [ ] 其余旧规则引用仍未核对。疑点：TM-G-1 的 "(Rev. 2024)"、HKMA-VA-01 的通函名称与年份、HKEX ESG 指引的现行名称、Open API 的 "(2018-2025)"
- [ ] `search_hkex_filings` 仍是演示数据，接入真实数据源或在工具描述里说明
- [ ] 映射文档 "Not covered" 新增的五项：先做 Exhibit 3 结构的 `export_notification()`
- [ ] 迁移到 MCP SDK v2 (`MCPServer`)
- [ ] 把 broker 拆成独立网关进程（MCP proxy），工具只能通过它访问
- [ ] 审批与 kill switch 的最小 Web 界面
- [ ] README 里两个相关项目链接仍指向旧账号名，确认是否需要更新
- [ ] 15 分钟英文演示录屏

**Decisions Made**: ADR-011

---

### 2026-12-18 Session via Claude

**Summary**: 升级为 Agent 登记册 + Trust Broker 参考实现（v0.2.0），对照金管局 2026 年 11 月 agentic AI 治理讨论文件

**Changes**:
- 新增 `trust_broker/` 包：登记册与生命周期关卡 (`registry.py`)、两步重要性测试 (`materiality.py`)、agent 凭证 (`identity.py`)、工具目录 (`catalogue.py`)、九个确定性控制 TB-01…TB-09 (`policy.py`)、逐笔人工审批 (`oversight.py`)、监控与意图偏离检测 (`monitoring.py`)、哈希链审计日志 (`audit.py`)、broker 与 kill switch (`broker.py`)、治理 REST API (`api.py`)、CLI (`__main__.py`)、离线演示 (`demo.py`)
- 新增受治理的 MCP server：原有九个工具全部经过 broker (`mcp_server/governed.py`)，`python main.py mcp-governed`
- 新增场景测试集 40 个场景 (`evals/`)，以及 `tests/test_scenarios.py`、`tests/test_trust_broker.py`、`tests/test_governance_api.py`
- 新增示例 agent 登记记录 (`examples/agents/compliance-research-agent.json`)
- 新增文档：设计说明 (`docs/trust-broker.md`)、与金管局讨论文件的对照 (`docs/hkma-mapping.md`)、场景结果 (`docs/scenarios.md`)
- 规则库新增 4 条并加入 IA：ART Framework、agentic AI 讨论文件、GenA.I. Sandbox++、IA AI Cohort Programme；规则新增可选字段 `source_url`、`status` (`engines/hk_rules_data.py`, `engines/hk_regulatory.py`, `db/models.py`)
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
