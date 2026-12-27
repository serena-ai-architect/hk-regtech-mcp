# hk-regtech-mcp

**面向 MCP 工具的 Agent 登记册与 Trust Broker，后面挂着一组香港监管合规工具。**

MCP 让 agent 拿到工具，但协议本身不记录这个 agent 归谁负责、获批做什么、出了问题怎么停。本项目补上这一层：每一次工具调用都要经过同一个检查点，先确认 agent 身份，再对照已批准的意图逐项检查，然后执行、拒绝，或者挂起等指定的人决定。每一步都写入防篡改的审计日志。

设计上采用金管局 2026 年 11 月《银行业 Agentic A.I. 治理讨论文件》的概念：已批准的意图、指名的负责人、agent harness、人工监督、可追溯性，以及重要 agent 登记册。[docs/hkma-mapping.md](docs/hkma-mapping.md) 逐条列出文件中的建议对应哪段代码、哪些测试，也写明了哪些没有覆盖。

[English](README.md)

## 两分钟看效果

不需要 API key，不需要数据库服务，不需要联网。

```bash
git clone https://github.com/serena-ai-architect/hk-regtech-mcp.git
cd hk-regtech-mcp
uv venv --python python3.12 && source .venv/bin/activate
uv pip install -e ".[dev]"

python -m trust_broker demo
```

演示会登记一个合规研究 agent，然后走完十步：

1. 生命周期关卡未满足时，激活被拒绝。
2. 负责人批准意图，独立的控制负责人背书重要性评估。
3. 意图范围内的调用正常执行，结果带有来源标签。
4. 需审批的操作被挂起，直到指定的人批准；一次批准只能用一次。
5. 速率限制拦下一分钟内的第四次调用。
6. agent 三次越出意图范围，触发告警，监控自动把它降为受限状态。
7. 控制负责人按下 kill switch：凭证作废，挂起的操作取消。
8. 恢复需要两个人，并且恢复后处于监督状态。
9. 审计日志还原一次调用的全过程，随后检测出有人直接改了数据库。
10. 按监管登记册的栏目打印这个 agent 的登记条目。

## 工作原理

```
agent ──凭证 + 调用──▶ Trust Broker ──▶ harness（TB-01 … TB-09）──▶ MCP 工具
                            │                  │
                            ▼                  ├── 拒绝 → agent
                       Agent 登记册            └── 挂起 → 审批人 → 继续执行
                            │
                            ▼
                    审计日志（哈希链）──▶ 监控 ──▶ 偏离意图时自动限制
```

| 编号 | 控制 | 何时拒绝或挂起 |
|------|------|----------------|
| TB-01 | 生命周期状态 | agent 处于待批、已暂停或已退役状态 |
| TB-02 | Agent 身份 | 凭证伪造、过期或已作废 |
| TB-03 | 授权委托人 | agent 所代表的人不在授权用户名单内 |
| TB-04 | 最小权限 | 工具不在已批准的意图内 |
| TB-05 | 参数校验 | 参数超出批准的取值或上限 |
| TB-06 | 外部边界 | 工具会把数据发往意图未批准的接收方 |
| TB-07 | 速率限制 | 每分钟或每日额度已用完 |
| TB-08 | 复核时效 | 重要性复核已过期（挂起待批） |
| TB-09 | 审批关卡 | 该操作需要人工决定（挂起待批） |

这些控制都是确定性的代码，不读 prompt，也不让模型做判断。

设计说明见 [docs/trust-broker.md](docs/trust-broker.md)，其中也列出了这个参考实现与生产系统之间的差距。

## 测试了什么

```bash
python -m evals.run                    # 40 个场景，输出结果表
python -m pytest tests/ -v             # 全部测试
```

场景覆盖身份、边界控制、人工监督、停止与回退、生命周期与变更控制、对抗与压力条件，以及重要性测试。结果见 [docs/scenarios.md](docs/scenarios.md)。

几个场景举例：

- kill switch 之前已批准的操作，在 kill switch 之后不会执行。
- 技术负责人不能把自己加为审批人再给自己放行。
- 200 个并发调用冲不过每分钟 5 次的限制。
- 修改或删除任何一条历史审计记录，都能定位到具体是哪一条。

少数旧测试需要访问 Yahoo Finance 和 SEC EDGAR。Trust Broker 相关的全部内容都可以离线运行。

## 运行受治理的 MCP 服务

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

任何 MCP 客户端都可以连接这条命令。agent 看到的仍是同样的九个工具、同样的参数，另加一个 `resume_approved_action`，用来执行曾被挂起、现已获批的调用；每次调用返回 broker 的结果：`executed`、`denied`、`pending_approval` 或 `error`。

随时可以在另一个终端停掉这个 agent：

```bash
python -m trust_broker kill compliance-research-agent --actor technology.risk.manager --reason "drill"
```

人这一侧的操作也有 REST 接口，位于 `/api/v1/governance`（登记册、审批、kill switch、监控、审计）。用 `uvicorn main:app` 启动，并设置 `TRUST_BROKER_ADMIN_KEY`。

## 接入 MCP 客户端

先完成"两分钟看效果"里的安装步骤，再把服务加进客户端的 MCP 配置。Claude Desktop、Claude Code、Cursor 用下面这种写法；其他客户端用同样的命令和参数。路径换成你克隆仓库的位置。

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

这样启动的是不经治理层的九个工具。三个香港合规工具不需要密钥，也不需要数据库。第一次可以这样试：调用 `check_hk_compliance`，`ticker` 填 `0005.HK`，`activity_type` 填 `ai_deployment`。

受治理的服务：先走完上面"运行受治理的 MCP 服务"，再把最后一个参数换掉，并传入 agent 凭证：

```json
{
  "mcpServers": {
    "hk-regtech-governed": {
      "command": "uv",
      "args": ["--directory", "/absolute/path/to/hk-regtech-mcp", "run", "python", "main.py", "mcp-governed"],
      "env": { "TRUST_BROKER_AGENT_TOKEN": "<python -m trust_broker token ... 的输出>" }
    }
  }
}
```

## 在容器里运行

```bash
docker build -t hk-regtech-mcp .

docker run -i --rm hk-regtech-mcp                                         # 九个工具，stdio
docker run --rm --entrypoint python hk-regtech-mcp -m trust_broker demo   # 离线演示
```

用镜像时的客户端配置：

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

Trust Broker 在容器里把 SQLite 文件写到 `/data`；要在多次运行之间保留登记册和审计日志，就在这里挂一个卷。每个版本 tag 会构建镜像、推到 `ghcr.io/serena-ai-architect/hk-regtech-mcp`，并把 `server.json` 发布到官方 MCP Registry（见 [DECISIONS.md](DECISIONS.md) 的 ADR-012）。

## Broker 后面的工具

| 工具 | 说明 | 数据发往 |
|------|------|----------|
| `check_hk_compliance` | 某公司或某类活动适用的香港监管要求（HKMA、SFC、IA、PDPO、HKEX） | 无 |
| `search_hkex_filings` | 港交所公告与披露文件（本版本为演示数据） | 无 |
| `assess_cross_border_risk` | 香港、内地与国际之间的跨境风险因素 | 无 |
| `search_sec_filings` | SEC 10-K、10-Q、8-K 混合 RAG 检索 | OpenAI embeddings、DeepSeek |
| `search_earnings_calls` | 财报电话会议记录 RAG 检索 | OpenAI embeddings、DeepSeek |
| `query_knowledge_base` | 对全部已入库文档的通用 RAG 问答 | OpenAI embeddings、DeepSeek |
| `analyze_sentiment` | 金融情绪分析（FinBERT，或 LLM 兜底） | DeepSeek |
| `get_technical_signals` | RSI、MACD、布林带、均线 | Yahoo Finance |
| `ingest_document` | 抓取 SEC 文件并写入知识库 | SEC EDGAR、OpenAI embeddings |

"数据发往"一栏就是外部边界控制（TB-06）执行的内容：agent 的意图没有批准某个接收方，就用不了需要它的工具。

监管规则是 `engines/hk_rules_data.py` 里的结构化数据，不是 prompt 文本。2026 年 12 月新增的条目带有 `source_url` 和 `status`（`in_force`、`consultation` 或 `programme`）。更早的条目尚未对照监管机构的现行文本重新核对。这些数据不构成法律意见。

RAG 工具需要带 pgvector 的 PostgreSQL，以及 OpenAI 和 DeepSeek 的 key，见 `.env.example`。三个合规工具和整个 Trust Broker 都不需要这些。不经治理层直接运行：`python main.py mcp`。

## 技术栈

Python 3.12、FastAPI、MCP Python SDK（v1）、Pydantic；Trust Broker 使用 SQLite，RAG 使用 PostgreSQL + pgvector，链路追踪使用 Langfuse。

## 相关项目

1. **[AdWing](https://github.com/serenahappyhacking/AdWing.ai)**：广告文案生成（TypeScript、LangGraph.js）
2. **[Agentic Analyst](https://github.com/serenahappyhacking/agentic-analyst)**：多 agent 投资分析（TypeScript、LangGraph.js），这些工具的第一个使用方
3. **hk-regtech-mcp**：受治理的工具层（Python、FastAPI、MCP），即本仓库

## 许可证

Apache License 2.0，见 [LICENSE](LICENSE)。
