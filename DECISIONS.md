# DECISIONS.md — Architecture Decision Records

> 按时间倒序排列，最新决策在最上面。
> 每条记录回答一个核心问题：为什么选 A 而不选 B？

---

### ADR-012: Publish to the official MCP Registry as a container image on GHCR

**Date**: 2026-12
**Status**: Accepted

**Context**
官方 MCP Registry 只存元数据，要求服务器对应一个公开的包或镜像，并在其中写入服务器名来验证归属。Glama、PulseMCP 等目录以它为上游。本仓库的代码按"克隆后在仓库目录里运行"组织：顶层包名是 `db`、`rag`、`engines`、`mcp_server` 等，入口是根目录的 `main.py` 和 `config.py`。

**Decision**
1. 以容器镜像发布，托管在 GHCR（`ghcr.io/serena-ai-architect/hk-regtech-mcp`），`server.json` 用 `registryType: oci`。
2. 归属验证用 Dockerfile 里的 `io.modelcontextprotocol.server.name` 标签，值与 `server.json` 的 `name` 一致。
3. 发布由版本 tag 触发（如 `v0.2.1`）：GitHub Actions 先推镜像，再用 OIDC 登录 Registry 发布，不需要另存密钥。
4. PR 上只构建镜像，并用 MCP 客户端实连一次，不发布任何东西。
5. 首版只发 `linux/amd64`，不带 provenance 和 SBOM 证明，让 tag 指向单一镜像清单。

**Alternatives Considered**
- 发布到 PyPI: 可以用 `uvx` 一行运行 → Rejected（暂时）：要先把顶层包收进一个命名空间并改所有导入，否则会把 `db`、`rag` 这类通用名字装进使用者的环境；另外需要 PyPI 账号和令牌
- MCPB 包挂在 GitHub Release: 不需要容器 → Rejected：依赖较重（pandas、yfinance 等），打包体积和平台差异都要另行处理
- 只进第三方目录，不进官方 Registry: 不用做任何打包 → Rejected：其他目录以官方 Registry 为上游，少了它就只能逐个手工提交
- 多平台镜像（amd64 + arm64）: Apple 芯片上原生运行 → Deferred：多平台 tag 是镜像索引。先确认 Registry 的归属验证在单一清单上通过，再加 arm64

**Consequences**
- 走这条路的使用者需要 Docker；不想用容器的人仍按 README 克隆运行
- 镜像装的是全部运行依赖（不含 `[ml]`），体积较大
- Trust Broker 的 SQLite 文件在容器里默认写到 `/data`（`TRUST_BROKER_DB`），要保留就得挂卷
- 首次发布后要确认 GHCR 上的镜像是公开的，否则 Registry 读不到标签
- arm64 机器靠模拟运行 amd64 镜像，启动较慢

---

### ADR-011: Technical signals report what could not be calculated, and MACD is measured against price

**Date**: 2026-12
**Status**: Accepted

**Context**
`get_technical_signals` 在默认的六个月窗口（约 125 根日线）上算不出 200 日均线。原代码在这种情况下把 SMA50 的值当作 SMA200 输出，并附上 "death cross" 的结论。另外两处问题：RSI 和 MACD 的判断先检查弱阈值，"strong" 分支永远走不到；MACD 用绝对差值 0.5 / 1.5 作阈值，对 550 港元的股票和 20 美元的股票含义完全不同。输出里也没有数据来源、所用日线范围和复权方式，无法和另一家数据源逐项比对。

**Decision**
1. 数据不够就明说：指标标记为 `available=false`，描述里写明需要多少根日线、实际有多少，不参与总体信号的计票，也不做估算。
2. 先检查强阈值，再检查弱阈值。
3. MACD 柱值按最新收盘价的百分比判断：超过 0.25% 为 buy / sell，超过 0.75% 为 strong。这两个数是把原来的 0.5 / 1.5 按 200 元左右的股价换算得来的。
4. 计算（`compute_technical_analysis`）和取数分开，输出带上数据来源、价格口径、日线数量、首末日期、币种和免责声明。
5. 四个指标直接用 pandas 计算，去掉 `pandas-ta` 依赖。公式写在 `engines/technical.py` 里：RSI 用 Wilder 平滑；MACD 的 EMA 从第一根日线起递推；布林带用总体标准差（ddof=0）。

**Alternatives Considered**
- 数据不够时自动拉更长的窗口: 用户不用操心 → Rejected：调用方要的是六个月，悄悄换窗口会让结果和别的数据源对不上
- 保留 MACD 绝对阈值，只调整判断顺序: 改动最小 → Rejected：高价股几乎永远是 strong，低价股几乎永远是 neutral
- 去掉 buy / sell 标签，只给数值: 最稳妥 → Rejected：会破坏现有输出结构；改为在输出里加免责声明
- 继续用 `pandas-ta`: 少写几十行 → Rejected：它的默认值随版本变化（0.3 的布林带用总体标准差，0.4 改成样本标准差，参数名也改了），0.3.14b 在 numpy 2 上无法导入。同一段代码在不同安装上会给出不同数字

**Consequences**
- 六个月窗口的总体信号由 RSI、MACD、布林带三项决定，输出的 `notes` 会说明均线未参与
- 计算部分可以离线测试，也可以喂入其他来源的日线做对比
- 和其他数据源对比时，差异的来源可以逐项说明：EMA 起算方式、标准差口径、复权方式，以及部分平台把 MACD 柱显示为 2×(DIF−DEA)
- 阈值仍是演示用的经验值，没有做过回测；输出带 "Not investment advice"

---

### ADR-010: Pin MCP SDK to v1 (`mcp<2`)

**Date**: 2026-12
**Status**: Accepted

**Context**
`pyproject.toml` 原来写的是 `mcp[cli]>=1.6.0`，没有上限。MCP Python SDK 2.x 把 `FastMCP` 改名为 `MCPServer` 并改了其他 API，全新安装会装到 2.x，`from mcp.server.fastmcp import FastMCP` 直接报错，服务起不来。

**Decision**
固定为 `mcp[cli]>=1.6.0,<2`。迁移到 v2 单独做。

**Alternatives Considered**
- 这次一起迁移到 v2: 一步到位 → Rejected：与 Trust Broker 无关，混在一起难以评审；v2 API 还需要对着迁移指南逐项核对

**Consequences**
- 全新 clone 可以正常安装运行
- TODO：按官方迁移指南升级到 `MCPServer`

---

### ADR-009: Widening changes are held as a pending intent

**Date**: 2026-12
**Status**: Accepted

**Context**
intent 变更有两种：收窄权限和放宽权限。第一版设计是"放宽后 agent 降为 RESTRICTED，每次调用都要人工审批"。写场景测试时发现漏洞：审批人名单本身就在 intent 里，技术负责人可以把自己加成审批人，再批准自己加的新工具。

**Decision**
放宽权限的变更存为 `pending_intent`，不改变 agent 当前能做的任何事。已批准的 intent 继续生效，直到 (1) 控制负责人重新做重要性评估，(2) 问责负责人批准。收窄权限的变更立即生效，不需要重新审批。新增审批人也算放宽。

**Alternatives Considered**
- 放宽后降为 RESTRICTED: 简单 → Rejected：上面的自我授权漏洞
- 所有变更都要重新审批: 最严 → Rejected：收窄权限是降低风险的操作，不应该有摩擦，否则没人愿意收窄

**Consequences**
- `AgentRecord` 多四个 pending 字段
- 场景 LC-03、LC-03b、LC-04 覆盖
- 对应讨论文件中"防止 agent 扩大自身权限的变更控制"和"重大变更后重新评估重要性"

---

### ADR-008: Deterministic harness, no LLM in the decision path

**Date**: 2026-12
**Status**: Accepted

**Context**
工具调用是否放行，可以用规则判断，也可以让一个 LLM "guardrail" 判断。

**Decision**
九个控制（TB-01 … TB-09）全部是确定性代码，按固定顺序执行。每个决定都记录是哪个控制给出的。

**Alternatives Considered**
- LLM guardrail 判断调用是否符合意图: 能处理模糊情况 → Rejected：同一调用可能得到不同结果，无法向审计解释，而且 guardrail 本身可被 prompt injection 攻击
- OPA / Cedar 等策略引擎: 成熟 → Rejected（暂时）：多一个外部依赖和一门策略语言；参考实现里九个控制用 Python 写更容易读。生产环境值得换

**Consequences**
- 同样的调用 + 同样的登记记录 = 同样的结果，可测试
- 处理不了"这个参数的语义是否符合业务意图"这类判断，这类情况走人工审批（TB-09）
- 外部内容只打来源标签，不做内容过滤

---

### ADR-007: Trust Broker as an in-process layer on SQLite with HMAC credentials

**Date**: 2026-12
**Status**: Accepted

**Context**
要把 demo 级的 MCP server 升级成能展示 agent 治理的参考实现：登记册、harness、人工审批、kill switch、审计日志。目标是别人 clone 下来两分钟内能跑通，不需要任何外部服务。

**Decision**
- 新增 `trust_broker/` 包，与 MCP 工具同进程。`mcp_server/governed.py` 把原有九个工具包一层，全部经过 broker
- 存储用标准库 `sqlite3`，所有写操作走一个串行事务
- agent 凭证用 HMAC-SHA256 签名的 token，绑定 agent、委托人、凭证 epoch；吊销靠 epoch 自增
- 审计日志做哈希链
- 人的身份是 stub：CLI 传 `--actor`，REST 用一个共享 admin key + `X-Actor`

**Alternatives Considered**
- 独立网关进程（MCP proxy）: 更接近生产架构 → Rejected（暂时）：部署复杂度上去了，demo 跑不起来的概率也上去了。`docs/trust-broker.md` 明确写了这是与生产的差距
- PostgreSQL 存储: 与现有 RAG 共用 → Rejected：Trust Broker 和三个合规工具本来不需要数据库服务，不想为了治理层引入这个依赖
- JWT + 非对称密钥: 更标准 → Rejected（暂时）：多一个依赖；claims 结构保持兼容，以后可以换

**Consequences**
- `python -m trust_broker demo` 零依赖离线运行
- 单节点；kill switch 拦得住新调用，拦不住已经交给工具的调用
- 所有与生产的差距集中列在 `docs/trust-broker.md` 的 "What this is not"

---

### ADR-006: Optional ML dependencies via [ml] extra

**Date**: 2026-03
**Status**: Accepted

**Context**
FinBERT 和 CrossEncoder reranker 依赖 transformers + torch（~2GB），在轻量部署场景（Docker, CI）不需要。

**Decision**
将 transformers, torch, sentence-transformers 放入 `[ml]` optional extra。安装 `pip install hk-regtech-mcp` 只装核心依赖，`pip install hk-regtech-mcp[ml]` 才装 ML 模型。

**Alternatives Considered**
- 全部作为必需依赖: 简单但安装重 → Rejected：Docker image 从 ~200MB 膨胀到 ~2.5GB
- 完全移除本地 ML，全用 LLM API: 无本地依赖 → Rejected：FinBERT 情绪分析质量高于 LLM prompt，且离线可用

**Consequences**
- Sentiment engine 自动 fallback：FinBERT 不可用 → DeepSeek LLM
- Reranker 自动 fallback：CrossEncoder 不可用 → RRF scores
- `pyproject.toml` 的 `[project.optional-dependencies]` 管理

---

### ADR-005: FastAPI dual-mode (REST + MCP stdio)

**Date**: 2026-03
**Status**: Accepted

**Context**
需要同时支持：(1) Claude Desktop / MCP 客户端通过 stdio 调用；(2) Web 应用通过 HTTP API 调用。

**Decision**
`main.py` 根据命令行参数切换：`python main.py mcp` 启动 MCP stdio server，否则启动 FastAPI HTTP server。两者共享相同的 engine 和 db 层。

**Alternatives Considered**
- 分离为两个独立服务: 解耦但重复代码 → Rejected：engine/db/config 完全相同，分离后维护成本翻倍
- 只做 MCP，不做 REST: MCP 专注 → Rejected：上层 agentic-analyst 的 Next.js 前端需要 HTTP 端点做 SSE streaming

**Consequences**
- 单一 codebase 服务两种协议
- MCP server 使用 stdio transport（Claude Desktop 原生支持）
- REST server 暴露 5 个端点 + SSE streaming

---

### ADR-004: Structured HK rules database over LLM-generated compliance

**Date**: 2026-03
**Status**: Accepted

**Context**
HK 合规检查核心问题：规则是让 LLM 临时生成，还是预编码为结构化数据？

**Decision**
在 `hk_rules_data.py` 中编码 15 条结构化规则（4 个监管机构 + 6 个跨境风险因子），每条附法规编号和引用来源。Compliance tools 查询这个数据库，不依赖 LLM 生成规则。

**Alternatives Considered**
- LLM 动态生成合规规则: 灵活 → Rejected：不可审计，输出不稳定，面试官会问"数据从哪来"
- 外部 RegTech API (Compliance.ai, Ascent): 专业 → Rejected：没有 HK 市场覆盖，且价格昂贵

**Consequences**
- 可审计：每条规则有 rule_id, citation, applies_to
- 可测试：规则是 pure data，不需要 LLM 就能验证
- 需要手动维护规则更新（未来可接入 HKMA RSS feed 自动更新）
- 面试叙事："rules-as-data, compliance-as-skills"

---

### ADR-003: FinBERT with DeepSeek fallback for sentiment

**Date**: 2026-02
**Status**: Accepted

**Context**
金融情绪分析需要准确的 positive/negative/neutral 分类。选项：通用 LLM prompt vs 专业金融模型。

**Decision**
优先使用 FinBERT (ProsusAI/finbert)，transformers 不可用时 fallback 到 DeepSeek LLM prompt。

**Alternatives Considered**
- 纯 LLM prompt: 简单但准确度低 → Rejected：通用 LLM 对金融语言的情绪判断不如 FinBERT
- VADER: 轻量但非金融特化 → Rejected：不区分"revenue declined"（negative）vs"risk declined"（positive）

**Consequences**
- FinBERT 需要 transformers + torch（放入 [ml] optional extra）
- Lazy loading：首次调用时才加载模型
- 每条文本 max 512 tokens（FinBERT 限制）

---

### ADR-002: Hybrid BM25 + vector over pure vector search

**Date**: 2026-02
**Status**: Accepted

**Context**
RAG 检索质量直接影响 SEC filing Q&A 和 earnings call 分析的准确度。Pure vector search 对精确术语（ticker, 法规编号）召回差。

**Decision**
Hybrid retrieval：pgvector HNSW（语义相似度）+ PostgreSQL tsvector（BM25 精确匹配），通过 Reciprocal Rank Fusion (k=60) 合并。

**Alternatives Considered**
- Pure vector search: 简单 → Rejected：对 "NVDA 10-K FY2024" 这类精确查询，纯语义搜索不如 BM25
- Elasticsearch: 成熟但重 → Rejected：增加一个独立服务，PostgreSQL 的 tsvector 已够用
- Cohere Rerank API: 好但贵 → Rejected：改用本地 CrossEncoder（ms-marco-MiniLM），可选

**Consequences**
- 两种搜索并行执行，RRF fusion 合并结果
- 需要 PostgreSQL tsvector GIN index + pgvector HNSW index
- 检索质量显著好于纯 vector（especially for financial terms）

---

### ADR-001: PostgreSQL + pgvector over ChromaDB / Pinecone

**Date**: 2026-01
**Status**: Accepted

**Context**
需要向量数据库存储 SEC filing embeddings。选项：托管服务 vs 嵌入式 vs 与关系型 DB 集成。

**Decision**
使用 PostgreSQL + pgvector extension，部署在 Supabase（与 agentic-analyst 共享同一实例）。

**Alternatives Considered**
- ChromaDB: 嵌入式，简单 → Rejected：不支持 BM25 full-text search（需要 hybrid retrieval）
- Pinecone: 托管，高性能 → Rejected：增加外部依赖和成本，Supabase 已经在用
- Weaviate: Hybrid search 原生支持 → Rejected：需要额外服务，PostgreSQL + tsvector 已经实现了 BM25

**Consequences**
- 单一数据库：pgvector (HNSW) + tsvector (BM25) + 关系数据，all in PostgreSQL
- 与 agentic-analyst 共享 Supabase 实例，零额外成本
- HNSW index 参数 (m=16, ef_construction=64) 适合中小规模数据

---

<!-- Add new ADRs above this line -->
