# 运维知识库助手（Operations Knowledge Base Assistant）

## 项目定位
企业级公司内部运维知识库助手 —— 简历项目，展示 Agent 工作流与多 Agent 协作能力。

---

## 技术栈

| 层级 | 技术 |
|---|---|
| **语言** | Python 3.13 |
| **Agent 框架** | LangGraph（核心 Supervisor 工作流编排） |
| **Web 后端** | FastAPI |
| **Web 前端** | Vue 3 + Vite + Element Plus |
| **向量数据库** | ChromaDB（向量存储）+ BGE-M3 / `BAAI/bge-m3`（嵌入模型，1024维，中英双语） |
| **混合检索** | BM25 稀疏检索（jieba 分词）+ 稠密向量检索（BGE-M3），RRF 融合 |
| **重排序** | Cross-Encoder（`BAAI/bge-reranker-v2-m3`），检索管线可插拔扩展 |
| **LLM** | 支持 OpenAI / DeepSeek / Kimi（Moonshot）API 切换 |
| **外部系统** | Prometheus（指标）、Loki（日志）、Jaeger（链路追踪）、GitHub API（变更审查） |
| **容器化** | Docker Compose |
| **前端设计** | frontend-design + UI/UX Pro Max skill |

---

## 核心架构：Supervisor 多 Agent 模式

```
用户提问 → FastAPI → LangGraph 图（Supervisor 多 Agent，LLM 驱动的轮次循环，最多 3 轮）
   Round 循环：Supervisor 决策节点（LLM）→ 并行扇出 Worker → 信号提取（AMP 协议格式化）→ 回到决策节点
                        ├── Worker 1: 指标分析 Agent → Prometheus（Docker 真实数据）
                        ├── Worker 2: 日志分析 Agent → Loki（Docker + 模拟日志）
                        ├── Worker 3: 链路追踪 Agent → Jaeger（Docker + 模拟 trace）
                        ├── Worker 4: 变更审查 Agent → GitHub API（默认 Mock，可切真实）
                        ├── Worker 5: 历史案例 Agent → ChromaDB RAG（真实数据，1000+ 案例）
                        ├── Worker 6: 资源拓扑 Agent → 模拟拓扑 JSON
                        └── Worker 7: 告警分析 Agent → 模拟告警中心 JSON（本地 alerts.json）
                                ↓
                        汇总节点 → 综合研判 → 动作提案（HITL）
                        可执行动作 → interrupt() 冻结等人审批 → 批准模拟执行+验证 / 拒绝替代建议
                        记忆抽取 → 返回前端
```

---

## Supervisor 核心设计

### State Schema（LangGraph 共享状态）

```python
from typing import TypedDict, Annotated, List, Optional
from langgraph.graph.message import add_messages
from langchain_core.messages import BaseMessage

class SupervisorState(TypedDict):
    # 对话历史（自动追加，add_messages 处理合并）
    messages: Annotated[List[BaseMessage], add_messages]

    # 用户原始提问 + 会话标识
    user_query: str
    conversation_id: Optional[str]
    conversation_summary: Optional[str]        # 本会话滚动摘要（短期记忆）
    recalled_memories: Optional[list]          # 跨会话回忆（长期记忆）

    # 各 Worker 返回的中间结果 + 是否已分发标记
    metrics_result: Optional[str]
    logs_result: Optional[str]
    trace_result: Optional[str]
    change_result: Optional[str]
    history_result: Optional[str]
    topology_result: Optional[str]
    metrics_available: bool
    logs_available: bool
    trace_available: bool
    change_available: bool
    history_available: bool
    topology_available: bool

    # 最终综合分析结果
    final_answer: Optional[str]

    # 错误降级标记（累积 + 去重 reducer）—— 生产者在 router（依赖跳过）与 worker_executor（执行失败）
    degraded_workers: Annotated[list, _add_degraded_workers]

    # 排查任务 DAG —— 每轮计划（pending/skipped + 依赖 + 跳过原因）与执行态（completed/failed），
    # task_id 键控 upsert reducer 深合并；SSE task_plan 事件推前端做 DAG 视图
    task_dag: Annotated[list, _upsert_task_dag]

    # 跨 Agent 信号字段 —— 每轮由信号提取节点（LLM）从 Worker 结果中抽取，
    # 写回后注入下一轮决策 prompt 驱动查询缩小范围；空是合法信号不是错误
    anomaly_time_range: Optional[str]          # 异常时间窗口，如 "02:03-02:08"
    fault_service: Optional[str]               # 故障服务名，如 "inventory-service"
    change_time_window: Optional[str]          # 变更时间窗口

    # AMP 消息链 —— 每轮由信号提取节点把 Worker 结果统一格式化为 REPORT/ASK/PROPOSE 消息，
    # 过双重校验后写回（累积 reducer）；Supervisor 下一轮决策注入未决 ASK/PROPOSE；前端证据链展示
    protocol_messages: Annotated[list, _add_round_results]

    # 轮次循环控制（round 用 max reducer，-1 哨兵表示新查询开始重置为 0）
    round: Annotated[int, _max_round]                    # 当前轮次，最多 3 轮收敛
    round_results: Annotated[list, _add_round_results]   # 累积的 Worker 结果摘要（每轮 [:300]）
    supervisor_decision: Optional[dict]        # 本轮 LLM 的结构化决策（next_action + workers）
    worker_type: Optional[str]                 # 并行扇出时单个 Worker 实例的输入
    instruction: Optional[str]                 # Supervisor 下发给 Worker 的查询指令
```

### 路由逻辑（LLM 决策驱动的轮次循环）

Supervisor 的编排**不是静态路由表**——代码里没有 worker_plan 字段。实际是 **LLM 每轮决策 + 确定性兜底** 的 ReAct 轮次循环：

```
START → memory_recall（跨会话记忆召回）
      → supervisor_router（LLM 决策节点：每轮决定 call_workers / summarize，并给出 workers 列表）
      → route_after_decision（条件边）
          ├─ summarize        → summary → memory_extract → END
          └─ call_workers     → Send[] 并行扇出 → worker_executor ×N
                               → signal_extract（LLM 抽取信号字段写回 State）
                               → 回到 supervisor_router（下一轮，最多 3 轮）
```

**每轮 LLM 做什么**：用结构化输出返回 `next_action` + `workers`（worker_type + instruction）+ `reasoning`。调度提示词里的策略：
- **Round 0（信息收集）**：派 1-3 个最相关的 Worker 并行查。延迟/性能 → metrics + trace；报错/异常 → logs；变更相关 → change；**history 只在 Round 0 调用**，后续不重复。
- **发现线索后**：上一轮找到异常时间窗口/故障服务，就在指令中指定，缩小搜索范围。三档降级：有服务名 → 精确查该服务；无服务名但有时间窗口 → 查入口网关该窗口内错误日志（反向定位）；都没有 → 全局错误聚合。
- **汇总时机**：信息足够就 summarize；没有发现异常也应在 1-2 轮后汇总。

**确定性兜底（防止 LLM 失控）**：
1. **结构化输出失败**：重试 2 次，仍失败 → 关键词判断运维问题 → 默认派 metrics + logs + history。
2. **Round 0 守卫**：LLM 首轮误判为 summarize、且问题含运维关键词 → 规则强制派默认 Worker。
3. **任务 DAG 依赖检查（拓扑硬门槛泛化）**：`task_planner.py` 的声明式依赖表 `WORKER_DEPENDENCIES`（当前 `topology → fault_service`）把"某个 Worker 现在能不能开始"收敛为确定性 `check_worker_dependencies`（复用信号校验屏障）。LLM 决策含 topology 但 `fault_service` 为空 → 计划标 skipped 带原因、不进 Send、进 degraded_workers；服务名补上后后续轮次仍可再派。依赖表可扩展（如 `change → anomaly_time_range`），未来把软依赖变硬规则只改这张表。
4. **轮次上限**：round ≥ 3 强制汇总，几何上保证不无限循环。
5. **扇出为空**：决策为 call_workers 但过滤后无 Worker 可派 → 降级汇总。
6. **未知 Worker 名过滤**：决策派发不在 WORKER_REGISTRY 的 Worker 类型（如 LLM 拼错 `log_woker`）→ 路由层派发前拦截 + 执行层兜底返回降级结果，两道防线。
7. **信号校验屏障**：LLM 提取的服务名写回 State 前过已知服务注册表（拓扑全量服务名），精确接受 / 模糊归一化 / 不匹配降级为空字段（原始线索保留，拓扑硬门槛自动跳过）。
8. **改写软兜底**：Round 0 关键词未命中时（纯口语化运维问题如"页面转圈圈转半天"），用 Qwen 快模型（`rewrite_llm`，turbo 档便宜快；未配 key 退回主模型）改写口语 → 重判关键词，命中则派默认 Worker；改写失败/改写后仍未命中 → 保持原判断（summarize），不阻塞、不引入行为变化。借鉴实习 query 改写模式：**规则先筛 → 快模型改写 → 原始兜底、失败不阻塞**。

> **面试要点**：Workers 不是无脑全并行，也不是写死的流程，而是 **"LLM 每轮动态决策 + 并行扇出 + 信号驱动的串行深挖 + 确定性兜底"**。LLM 负责开放性的"派谁、查什么"；规则负责硬性的"能不能查、什么时候必须停"。能用确定性逻辑解决的问题，就不该交给概率。

### Worker 间信息传递（关键：多 Agent 协作 vs 分别干活）

这是 Supervisor 模式最有价值的部分。多个 Agent 不是各自独立查询然后拼答案，而是 **前面的发现驱动后面的查询方向**。实现靠三个跨 Agent 信号字段 + 每轮循环里的信号提取节点：

```
Round 0（LLM 决策并行扇出，找线索，无依赖）
  Metrics Agent                       Trace Agent
  query_prometheus(p99)               search_jaeger_traces("payment-service")
     │ 发现 p99=5.2s                      │ 发现 inventory-service 耗时 4.8s
     │ 输出 anomaly_time_range            │ 输出 fault_service
     └──────────┬─────────────────────────┘
                ▼
信号提取节点（LLM 从本轮 Worker 结果摘要中抽取信号，写回 State）
  · 只填空字段（字段已有值不覆盖，后续轮次可补填）
  · 无明确证据不填（绝不脑补），提取失败静默降级不影响图继续执行
  · 服务名过信号校验屏障（service_registry）：精确/模糊归一化命中才写 State，幻觉服务名降级为空字段，防止污染排查链
                ▼
Round 1（LLM 看到"已确认线索"，决定沿线索深挖，指令中携带信号缩小范围）
  ├── Logs Agent      ← 指令带 anomaly_time_range + fault_service → 查该窗口该服务 ERROR
  ├── Change Agent    ← 指令带 anomaly_time_range → 查该窗口前后提交/发版记录
  ├── Topology Agent  ← 指令带 fault_service → 查上下游依赖（fault_service 为空则硬门槛跳过）
  └── History Agent   ← 只在 Round 0 调用，不依赖上游，用改写后的 query 检索
                │
                ▼
第 3 轮强制汇总 → Supervisor 综合研判 → 生成最终答案 → 记忆抽取
```

**信息传递字段**（在 State Schema 中定义，每轮由信号提取节点自动填充、下一轮自动注入决策 prompt）：
- `anomaly_time_range`: Metrics / Logs 发现 → 传给 Logs / Trace / Change（缩小时间范围）
- `fault_service`: Trace / Logs 定位 → 传给 Logs / Topology / Change（锁定故障服务）
- `change_time_window`: Change 发现 → 传给 Logs / Trace（变更前后日志对比）

### 错误降级策略

| 故障场景 | 降级策略 |
|---|---|
| Prometheus 不可达 | Metrics Agent 查询失败 → 返回 `[metrics_agent 执行失败...]`，汇总节点标注 `[数据缺失]`，其他 Worker 继续 |
| Loki 无匹配日志 | Logs Agent 返回空结果，如实说明该时间窗口内无异常日志 |
| GitHub API 不可用/限流 | `GITHUB_MOCK_MODE=true`（默认）直接用 Mock 数据；关闭后 API 失败也自动落到 Mock |
| BGE-M3 嵌入模型不可用 | 知识库检索返回提示；跨会话记忆检索降级为空，不崩主流程 |
| LLM 决策失败（限流/5xx/格式校验） | 结构化输出重试 2 次 → 关键词规则兜底，默认派 metrics + logs + history |
| 纯口语化运维问题关键词未命中 | 改写软兜底：Round 0 用 Qwen 快模型改写口语 → 重判命中则派默认 Worker；改写失败/未命中保持原判断（summarize），不阻塞 |
| LLM 误判（首轮直接汇总） | Round 0 守卫：问题含运维关键词则规则强制派默认 Worker |
| LLM 决策含 topology 但无 `fault_service` | 路由层硬门槛跳过拓扑，避免无效查询 |
| 扇出后无 Worker 可派 | 降级直接进汇总节点 |
| LLM 决策派发未知 Worker 类型（拼错名） | 路由层派发前过滤 + 执行层兜底返回"未知 Worker"降级结果，两道防线，流程不中断 |
| LLM 信号提取出幻觉服务名 | 信号校验屏障：写回 State 前过已知服务注册表，不匹配降级为空字段（原始线索保留，拓扑硬门槛跳过） |
| 检索结果置信度过低 | 检索出口置信度闸门：最高分低于阈值 → 返回空 + "历史库无高置信匹配"信号，不把低分文档喂给 Agent（稠密/精排两套阈值分开标定） |
| 重复查询风暴（重试+刷新+多轮叠加） | 工具层请求哈希短缓存（`short_ttl_cache`）：调用入口按"工具名+参数JSON"窗口内去重，只缓存成功结果，防一次查询放大成 3-5 次打向下游 |
| 全部 Worker 失败 | SUMMARY_PROMPT 要求输出"诊断数据不足，请检查基础设施健康状况"，避免编造答案 |
| AMP 消息双重校验不通过（幻觉 source/悬空引用/越界分数） | 非法消息静默丢弃 + 日志，不写回 State，不炸链路；原始结果仍在 `round_results` 不丢 |
| AMP 消息构造失败（LLM 提取 ASK/PROPOSE 异常） | 记 warning 跳过该消息，不影响其他 REPORT 消息与信号字段 |
| 工具调用失败的结果 | `_is_tool_error_summary` 拦截：降级错误 JSON 不进入 AMP 证据链（汇总节点仍能从 State 原始结果看到数据缺失） |
| LLM 输出动作缺必填参数/未知类型 | `validate_action_params` 拦截 → 视为无动作，不弹审批，记 warning |

---

## AMP 协议（Agent Message Protocol）—— Worker 上报统一消息协议

Worker 间信息传递的**信号字段**（`anomaly_time_range` / `fault_service` / `change_time_window`）解决"前面的发现驱动后面的查询"；AMP 解决一个方向性缺口：**Worker 只能"上报结果"，不能"显式求助"或"提出下一步建议"**。

借鉴 Claude Code 主/子 Agent 双层通信：Worker 拿不定主意时显式 `ASK`、有下一步建议时显式 `PROPOSE`，Supervisor 裁决后驱动下一轮。Worker 的发现因此**可校验、可追溯、可互证**。

### 三种消息类型（每种都有真实使用场景，不贪多）

| 类型 | 含义 | payload |
|---|---|---|
| `REPORT` | 汇报观察结果（Worker 结果统一格式） | `{summary, evidence}` |
| `ASK` | 拿不定主意，请求 Supervisor 裁决 | `{question}` |
| `PROPOSE` | 提出下一步建议，供 Supervisor 裁断 | `{suggestion}` |

### 实现：signal_extract 兼任"协议格式化 + 校验"节点（Worker 侧零改动）

```
Worker 执行完成（自然语言 analysis，现状不动）
  ▼
signal_extract_node（升级）
  1. 确定性生成 REPORT：每个 Worker 一条，references 关联该 Worker 工具 call_id
  2. LLM 顺带提取 ASK / PROPOSE
  3. 双重校验：Schema（Pydantic 字段类型/必填）+ 规则（source 在注册表 / 引用必须存在 / evidence_score ∈ [0,1]）
  4. 合法消息写回 State.protocol_messages（累积）；非法丢弃 + 记日志，不炸链路
  ▼
Supervisor 下一轮决策 prompt 注入未决 ASK/PROPOSE → 直接回答或派更窄的查询补证据
```

### 关键设计点（面试要点）

- **State 是信封，协议是信纸格式**：State 只负责传输（信封），协议规定消息字段/校验规则/引用关系（信纸格式），两者共存，`round_results` 保留不动。协议管**证据语义**；Supervisor 下发的 instruction 是**编排控制流**，不纳入协议（设计取舍，面试如实讲）。
- **references 引用一致性是证据互证的基石**：references 可指向前置 msg_id（消息链）或工具 `call_id`。`backend/amp/call_log.py` 用 contextvars 记录每次真实工具调用的 call_id/工具/参数/结果/耗时，实现"AMP 消息 → 引用的工具调用 → 工具原始返回"三级可追溯。
- **evidence_score 只填真实分数**：优先取工具返回的检索相似度/指标数值，无则不填；绝不填 LLM 自评分（自评无校准 = 伪精确，面试禁讲）。
- **防幻觉双保险**：消息写回 State 前过双重校验（幻觉 source / 悬空引用 / 越界分数在入口被拦）；工具失败结果不进证据链。
- **不纳入协议**：Worker→Worker 平级通信（破坏中心化调度）、Supervisor 指令（控制流非证据）、LLM 自评 confidence（伪精确）。
- **可演示**：前端右侧面板证据链（AgentTrace.vue）实时展示各 Worker 上报的 REPORT/ASK/PROPOSE 消息流。

> **面试要点**：这是从"Worker 只能被动上报"升级到"Worker 能显式求助/提案"的双层通信落点，比纯信号字段更接近 Claude Code 的协商模型。诚实标注：协议由 signal_extract 统一"入口翻译"（非 Worker 原生产出），是保工期、降改动面的权衡。

---

## 6 个 Worker Agent 详细设计

### Worker 1：指标分析 Agent（Metrics Agent）
- **职责**: 检测时序数据（CPU/内存/延迟/错误率）的异常拐点
- **工具**: Prometheus HTTP API + Node Exporter（Docker 真实监控本机）
- **工具签名**:
  - `get_cpu_usage() -> dict` — 当前 CPU 使用率（所有核心）
  - `get_memory_usage() -> dict` — 当前内存使用率（百分比）
  - `query_prometheus(promql: str) -> dict` — 执行自定义 PromQL 查询（磁盘、网络、IO 等）
  - `query_prometheus_range(promql: str, start, end, step) -> dict` — 时间范围内的指标数据
- **实现**: Docker prom/prometheus + node-exporter 监控本机，100% 真实数据
- **触发场景**: 用户问 "CPU 为什么突然飙升"、"检查一下内存使用"

### Worker 2：日志分析 Agent（Logs Agent）
- **职责**: 从日志中提取高频错误堆栈和异常模式
- **工具**: Loki HTTP API（LogQL 查询）
- **工具签名**:
  - `query_loki(logql: str, limit: int = 100) -> dict` — 执行 LogQL 查询（注意：不要用裸 `{}` 作 selector）
  - `query_error_logs(service: str = "") -> dict` — 查询所有含错误/异常/崩溃的日志，可指定服务名
  - **接收上游**: Supervisor 下发的指令会携带 `anomaly_time_range` / `fault_service`，按该窗口该服务缩小检索范围
- **实现**: Docker grafana/loki，启动时灌入模拟日志数据
- **触发场景**: 用户问 "最近有什么错误日志"、"查一下这个报错"

### Worker 3：链路追踪 Agent（Trace Agent）
- **职责**: 分析调用链，定位故障服务/接口
- **工具**: Jaeger HTTP API（UI 16686 / gRPC 16685）
- **工具签名**:
  - `search_jaeger_traces(service: str, limit: int = 20) -> dict` — 搜索指定服务 trace（模拟数据仅 payment-service / inventory-service / gateway 有）
  - `get_trace_detail(trace_id: str) -> dict` — 获取单个 trace 的完整 span 树（含每个 span 耗时）
  - **接收上游**: Supervisor 下发的指令携带 `anomaly_time_range`，优先检索该时间窗口内的 trace
- **实现**: Docker jaegertracing/all-in-one，使用模拟 trace 数据
- **触发场景**: 用户问 "这次请求慢在哪个环节"；注意 504 这类网关超时可能查不到调用链（请求未进后端，故障服务名为空）

### Worker 4：变更审查 Agent（Change Agent）
- **职责**: 查询告警前 N 小时内的代码提交、发版记录
- **工具**: GitHub REST API（默认 Mock，可切真实）
- **工具签名**:
  - `get_recent_commits(owner: str, repo: str, hours: int = 1) -> dict` — 最近 N 小时提交记录（Mock 仓库：payment-service / inventory-service / order-service / gateway）
  - `get_recent_releases(owner: str, repo: str, count: int = 5) -> dict` — 最近发版/发布记录
  - **输出传递**: 发现的 `change_time_window` 会被信号提取节点抽取，传递给 Logs/Trace 做变更前后对比
- **实现**: `GITHUB_MOCK_MODE=true`（默认）直接用内置 Mock 数据（相对时间生成，离线可用）；关闭后先调 GitHub API、失败自动落回 Mock
- **触发场景**: 用户问 "最近谁改了代码"、"有没有配置变更"；模拟环境不反问用户仓库名，优先查与排查最相关的服务

### Worker 5：历史案例检索 Agent（History Agent / RAG）
- **职责**: RAG 检索历史事故记录，提供参考修复方案
- **向量存储**: ChromaDB（本地向量数据库）
- **嵌入模型**: `BAAI/bge-m3`（HuggingFace / sentence-transformers，1024 维，中英双语，稠密向量）
- **检索架构**: 插件化多阶段检索管线（RetrievalPipeline），稀疏检索 + 稠密检索 + RRF 融合 + Cross-Encoder 重排序 + 置信度闸门
- **选型理由**: 运维领域中英术语混杂（Prometheus、Loki、CPU throttling 等英文术语 + 中文案例描述），纯向量检索对精确术语匹配（如 "OOM"、"heap space"）召回不稳定。混合检索互补：BM25 处理精确关键词匹配，BGE-M3 处理语义相似，RRF 融合两者，Cross-Encoder 做最终精排
- **工具签名**:
  - `search_knowledge_base(query: str, n_results: int = 5) -> dict` — 混合检索历史案例（BM25 + 向量 + RRF + 可选重排），返回最相关案例
  - **Query Rewriting**: 检索前先用 LLM 把简短问题扩展为详细故障描述，提升命中率（LLM 不可用时用原问题兜底）
  - **轮次限制**: `max_round=0` —— History 只在 Round 0 调用，后续轮次自动跳过（避免重复检索）
- **RAG 检索管线设计**:

```
用户查询
    │
    ▼
┌─────────────────────────────────────────────┐
│  Stage 0: Query Preprocessing               │
│  - jieba 分词 + 停用词过滤                    │
│  - query 改写（可选，LLM 扩展）               │
└──────────────┬──────────────────────────────┘
               │
    ┌──────────┴──────────┐
    ▼                     ▼
┌──────────────┐  ┌──────────────────────┐
│ Stage 1:     │  │ Stage 2:             │
│ Sparse       │  │ Dense                │
│ Retrieval    │  │ Retrieval            │
│ (BM25)       │  │ (BGE-M3 + ChromaDB)  │
│              │  │                      │
│ - jieba 分词 │  │ - 1024 维向量        │
│ - 倒排索引   │  │ - ANN 近似搜索       │
│ - 关键词匹配 │  │ - 语义相似           │
└──────┬───────┘  └──────────┬───────────┘
       │                     │
       │  各自返回 top-K×N   │
       │  (N = oversampling  │
       │   factor, 默认 3)   │
       └──────────┬──────────┘
                  ▼
┌─────────────────────────────────────────────┐
│  Stage 3: Fusion (RRF)                      │
│  - Reciprocal Rank Fusion 加权融合           │
│  - 输出 top-K×2 候选集                       │
└──────────────┬──────────────────────────────┘
               ▼
┌─────────────────────────────────────────────┐
│  Stage 4: Re-ranking                        │
│  - Cross-Encoder: bge-reranker-v2-m3         │
│  - 精排后输出 top-K 最终结果                  │
└──────────────┬──────────────────────────────┘
               ▼
┌─────────────────────────────────────────────┐
│  Stage 5: Confidence Gate（置信度闸门）       │
│  - 最高分 < 阈值 → 判定无高置信匹配            │
│  - 稠密/精排两套阈值分开标定                  │
│  - 命中才输出 top-K；否则返回"无高置信匹配"信号 │
└─────────────────────────────────────────────┘
```

  - **Stage 1 (BM25 稀疏检索)**: 利用 `rank_bm25` 库 + `jieba` 中文分词，对知识库文档构建倒排索引。处理精确术语匹配（如 "OOM"、"NullPointerException"）场景，弥补纯向量检索对专业术语召回不足的短板
  - **Stage 2 (BGE-M3 稠密检索)**: 沿用现有 ChromaDB 向量检索，处理语义相似场景（如 "内存不够" ↔ "heap space 耗尽"）
  - **Stage 3 (RRF 融合)**: 对 BM25 和 BGE-M3 各自返回的 top-K×N 结果做 Reciprocal Rank Fusion，取交集/并集后按加权排名合并。k 参数默认 20
  - **Stage 4 (Cross-Encoder 重排序)**: 使用 `BAAI/bge-reranker-v2-m3` 对候选集逐对打分，精排后输出最终结果。重排序模块设计为可插拔接口，初期已实现但在小数据量场景可配置跳过（性能考虑）
  - **Stage 5 (置信度闸门)**: 检索出口检查最高分是否低于阈值，低于则不返回低质量文档，而是返回显式的"历史库无高置信匹配"信号（History Worker 明确报告无匹配，汇总不拿历史案例当依据，结论落在实时观测数据上）。稠密分数与精排分数两个分布分开标定：混合模式默认 0.5（实测相关 top-1 稠密分 0.72~0.79、无关 0.34~0.45），精排模式独立阈值字段；仅稀疏命中无稠密分数时保守放行，不误杀
  - **分块策略**: 按事故案例整条切分（每条案例一个 chunk），不做滑动窗口（文档量小，避免碎片化）
  - **知识库**: 自建 1073 条运维事故案例 JSON + 结构化字段
  - **评估**: `debug/eval_rag.py` 抽样评估（200 条人工标注测试集，hybrid 模式），实测 Recall@10 92%、Recall@5 85%、MRR 0.687、NDCG@10 0.648、平均检索延迟 453ms
- **实现**: pip install chromadb sentence-transformers，自建 1073 条运维事故案例文档，注意：切换嵌入模型后需重建向量索引
- **触发场景**: 排查类问题 Round 0 由 LLM 派发，作为参考

### Worker 6：资源拓扑 Agent（Topology Agent）
- **职责**: 分析故障服务依赖的上/下游，判断故障传播路径
- **工具**: 本地模拟拓扑 JSON 文件（未来可扩展为从 Prometheus `up` 查询实时构建拓扑）
- **工具签名**:
  - `get_service_topology() -> dict` — 加载完整微服务拓扑图（依赖关系、调用链）
  - 额外绑定 `search_knowledge_base`，可结合历史案例给出更有针对性的建议
  - **接收上游**: 依赖 State 中的 `fault_service`；路由层有**硬门槛**——`fault_service` 为空时跳过拓扑（非 LLM 自觉），服务名后续轮次补上后仍可再派
- **实现**: 手工编写一个微服务拓扑关系图（JSON），Agent 读取分析
- **设计意图**: 展示 Agent 间信息传递 —— Topology Agent 不直接对应用户提问，而是接受其他 Worker 发现的故障服务名作为输入
- **触发场景**: 用户问 "这个服务挂了会影响哪些下游"（显式触发），或在故障排查中 Supervisor 自动调用（隐式触发，当 `fault_service` 非空时）

### Worker 7：告警分析 Agent（Alert Agent）
- **职责**: 提供告警上下文——当前活跃告警、按服务查历史告警，区分"当前正在触发 vs 历史反复出现"
- **工具**: 本地模拟告警 JSON（`backend/data/alerts.json`，Alertmanager v2 简化结构，服务名对齐拓扑）
- **工具签名**:
  - `get_active_alerts(service: str = "") -> dict` — 活跃告警列表，可按服务过滤（留空返回全部）
  - `get_alerts_by_service(service: str) -> dict` — 该服务活跃+历史全部告警（新→旧），判断反复性
  - **防幻觉**: service 入参过 `normalize_service_name`，匹配不上返回空（绝不回退成返回全部）
- **实现**: 仿 topology_tool 的 local_file 模式；时间用相对分钟数 `minutes_ago` 存储、读取时换算 ISO（数据永远不过期）
- **入口联动（主动排查）**: `POST /api/alerts/trigger` 接收告警 webhook → 告警 labels 经校验屏障预填 `fault_service`、`startsAt` 推导 `anomaly_time_range` → 触发 Supervisor 主动排查（从"被动问答"升级"主动排查"）；服务名已知 → 任务 DAG 的拓扑依赖直接放行，无 skipped
- **触发场景**: 告警触发排查（入口自动派）、用户问 "最近有什么告警"、"这个服务反复告警吗"

---

## 面试 Demo 演示脚本（核心亮点）

### 模拟场景：凌晨 2 点支付系统故障排查

```
用户提问：
"支付系统 p99 延迟突然飙升到 5 秒，帮我排查一下是什么原因"
```

### 完整排查链路（展示多 Agent 协作）

```
1. Supervisor 决策节点（LLM）判断这是排查类问题 → Round 0 并行扇出（延迟类倾向 metrics + trace，history 追加）

2. Round 0 并行执行（找线索，无依赖）：
   ├── Worker 1 (Metrics Agent)
   │   └── query_prometheus("histogram_quantile(0.99, rate(http_request_duration_seconds_bucket[5m]))")
   │       → CPU 正常 45%，内存正常 62%，但支付服务 p99=5.2s（基线 200ms）
   │       → 发现异常时间窗口 anomaly_time_range = 02:03-02:08
   │
   ├── Worker 3 (Trace Agent)
   │   └── search_jaeger_traces("payment-service")
   │       → 发现慢 trace: payment-service → inventory-service 耗时 4.8s（占 96%）
   │       → 定位故障服务 fault_service = "inventory-service"
   │
   └── Worker 5 (History Agent)
       └── search_knowledge_base(改写后的查询) → 命中 inventory OOM 相关案例

3. 信号提取节点（LLM）从本轮结果摘要抽出 anomaly_time_range + fault_service，写回 State
   ↓ 下一轮决策 prompt 注入"已确认线索"

4. Round 1 沿线索深挖（LLM 决定，指令携带信号缩小范围）：
   ├── Worker 2 (Logs Agent)
   │   └── query_error_logs("inventory-service") 带 02:03-02:08 窗口
   │       → 高频错误: "java.lang.OutOfMemoryError: Java heap space"
   │       → 堆栈指向 /api/inventory/check-stock 接口
   │
   ├── Worker 4 (Change Agent)
   │   └── get_recent_commits("demo", "inventory-service")
   │       → 发现 commit abc1234: "refactor: 优化库存查询，改用全量加载到内存（疑似引发 OOM）"
   │       → 提交人: @zhangsan，时间: 2 小时前（与故障窗口吻合）
   │
   └── Worker 6 (Topology Agent)   ← fault_service 已确认，硬门槛放行
       └── get_service_topology() → 分析 inventory-service 依赖
           → 上游: payment-service（当前慢）、order-service
           → 下游: warehouse-service（受影响）、notification-service
           → 结论: 库存服务故障影响支付 + 订单 + 仓库通知

5. 信息足够（或 round ≥ 3）时 Supervisor 强制汇总 → 综合研判 → 生成最终答案：
   "支付系统延迟飙升的根因是 inventory-service 在约 2 小时前部署的 commit abc1234
    将库存查询改为全量加载到内存，导致 Java heap OOM。
    inventory-service 的上游包括 payment-service 和 order-service，
    下游影响 warehouse-service 和 notification-service。
    建议立即回滚 commit abc1234，参考历史案例改为分页查询方案。"
```

### Demo 展示要点（面试时引导面试官关注）

| 展示点 | 对应的 Agent 能力 |
|---|---|
| Supervisor 判断"延迟飙升"是排查类问题 → Round 0 并行扇出 Metrics + Trace | **LLM 决策 + 并行扇出** |
| Metrics 发现时间窗口 → 传给 Logs/Trace 缩小范围 | **Agent 间信息传递**（非各自独立查询） |
| Trace 定位到 inventory-service → 传给 Topology 查依赖 | **Agent 链式调用** |
| Change Agent 发现部署记录 → 时间与故障窗口吻合 | **变更与故障的关联分析** |
| History Agent 检索到类似案例 → 提供修复方案参考 | **RAG 历史案例检索** |
| 最终答案包含根因 + 影响范围 + 修复建议 | **多 Agent 信息融合** |
| 右侧面板实时展示各 Worker 执行过程 | **Agent 可观测性可视化** |

---

## 真实 vs 模拟数据分层

| Worker | 数据来源 | 真实程度 |
|---|---|---|
| Worker 1: Metrics | Docker Prometheus 监控本机 | ✅ 100% 真实 |
| Worker 2: Logs | Docker Loki + 灌入模拟日志 | ✅ 真实系统 + 模拟数据 |
| Worker 3: Trace | Docker Jaeger + 模拟 trace | ⚠️ 真实系统 + 模拟数据 |
| Worker 4: Change | GitHub API（`GITHUB_MOCK_MODE=true` 默认 Mock，可切真实） | ⚠️ 默认 Mock 数据 |
| Worker 5: History | ChromaDB + 自建知识库（1000+ 案例） | ✅ 100% 真实 |
| Worker 6: Topology | 模拟拓扑 JSON | ⚠️ 纯模拟数据 |
| 高危写工具（deployment_tool.py） | `backend/data/deployment_state.json`（模拟部署状态） | ⚠️ 纯模拟写操作（边界：只写 deployment_state.json，绝不触碰真实系统） |

### 模拟数据生成策略

模拟数据的目的是让 Demo 排查链路跑通，而非构建完整的运维数据平台。

| 组件 | 模拟方式 | 数据内容 |
|---|---|---|
| **Loki (模拟日志)** | Python 脚本在 Loki 启动后通过 HTTP `/loki/api/v1/push` 批量灌入 | 覆盖 5 个微服务的 INFO/WARN/ERROR 日志，包含 OOM 堆栈、DB 超时、Nginx 502 等典型故障模式，时间跨度 7 天 |
| **Jaeger (模拟 trace)** | 预生成 JSON 格式的 trace 数据，通过 Jaeger HTTP API 批量导入（或使用 `otel-cli` 生成 demo trace） | 3 条正常 trace（p99 < 200ms）+ 2 条故障 trace（payment-service→inventory-service 耗时 4.8s，含完整 span 树），与模拟日志中的故障时间对齐 |
| **Topology (模拟拓扑)** | 手写 JSON 文件 `topology.json` | 6 个微服务（payment / order / inventory / warehouse / notification / gateway）的依赖关系图，含端口、协议、健康检查端点 |
| **ChromaDB (知识库)** | Python 脚本从 `data/knowledge_base/` 读取 JSON 文档，embedding 后写入 ChromaDB（collection `ops_history`） | 1000+ 条运维事故案例（OOM / CPU 飙升 / 磁盘满 / 网络超时 / DB 死锁 / K8s / 缓存 / 安全等），每条含标题、症状、根因、修复步骤、标签 |

**关联性设计**（关键）：
- 模拟日志中 inventory-service 的 OOM 时间线与模拟 trace 中 inventory-service 变慢在 **同一时间窗口（02:03-02:08）**
- 知识库中的库存 OOM 案例（如 `case_001_oom_inventory`）与 Demo 场景的故障特征匹配（OOM / inventory / 全量查询）
- GitHub 变更记录指向同一 repo 的 commit abc1234（inventory-service 全量加载改动的 Mock 提交）


### 工程架构亮点（简历向）

| 工程特征 | 具体体现 |
|---|---|
| **插件化检索管线** | `RetrievalPipeline` 抽象，Stage 0-4 每个阶段可插拔替换，配置驱动切换（纯向量/混合/混合+重排）；主路径为混合（hybrid），精排可切换 |
| **混合检索** | BM25 稀疏检索 + BGE-M3 稠密检索并行，RRF 融合，互补精确匹配与语义理解 |
| **重排序** | Cross-Encoder 精排，解决向量检索 top-K 中相关但不够精确的问题 |
| **渐进式交付** | 两个 PR 独立可验证：PR1 引入 BM25+RRF，PR2 引入 Cross-Encoder + 管线抽象 |


这样 Supervisor 分析时，**多个 Worker 的结果相互印证**（而非各自返回无关数据），展示真正的多 Agent 协作价值。

---

## 交互方式
- **Web 页面**：Vue 3 + Element Plus
- 左侧：聊天对话窗口（类似 ChatGPT 的问答界面，支持 Markdown 流式渲染 + 代码高亮）
- 右侧面板：**实时**展示 Supervisor 调用了哪些 Worker、每个 Worker 的执行过程与返回结果（通过 SSE / `astream_events` 推送，非轮询）
- 顶部：运维 Dashboard 概览（当前告警数、系统健康状态等可选）

### SSE 流式推送（企业级关键特性）

Agent 工作流执行可能持续几十秒，不能让用户盯着空白屏幕。使用 LangGraph 的 `astream_events`（version="v2"）+ `sse-starlette` 实现：

```python
# FastAPI 后端 —— SSE 端点（POST /api/chat/stream）
@app.post("/api/chat/stream")
async def chat_stream(payload: dict):
    async def event_generator():
        async for event in graph.astream_events(initial_state, config=config, version="v2"):
            if event["event"] == "on_chain_start" and event["name"] == "worker_executor":
                # 推送: Worker 开始（worker_type + round + instruction）
                yield {"event": "worker_start", "data": json.dumps(...)}
            elif event["event"] == "on_chain_end":
                if event["name"] == "worker_executor":
                    # 推送: Worker 返回结果
                    yield {"event": "worker_done", "data": json.dumps(...)}
                elif event["name"] == "summary":
                    # 推送: 最终诊断报告
                    yield {"event": "final_answer", "data": json.dumps(...)}
    return EventSourceResponse(event_generator())
```

**实际推送的事件类型**：
- `memory_recall` — 开始检索跨会话记忆
- `round_start` / `round_end` — 第 N 轮开始 / 结束（round_end 含 LLM 决策理由 reasoning）
- `task_plan` — 本轮排查任务 DAG 计划（pending/skipped + 依赖 + 跳过原因），先于 worker_start，前端据此渲染 DAG 视图
- `worker_start` / `worker_done` — Worker 开始（worker_type + round + instruction）/ 返回结果（worker_done 含任务状态 completed/failed）
- `final_answer` — 最终诊断报告（含 degraded_workers 标记）
- `memory_extract` — 记忆抽取完成
- `ping` — 每 15s 心跳，防止长 LLM 调用期间连接被代理断开（最多 30 分钟）

- 前端使用 `EventSource` 接收 SSE，右侧面板实时更新 Worker 状态与轮次进度
- 避免 WebSocket 的额外复杂度，SSE 足够覆盖单向推送需求

### 人在回路（Human-in-the-Loop）—— 已实现（模拟执行 + 真实验证）

> ⚠️ 边界诚实标注：Demo 只在**模拟部署环境**执行动作（写 `backend/data/deployment_state.json`），绝不触碰真实 Docker/系统；恢复验证会**重查真实观测数据**（Loki/Prometheus）并如实呈现，禁止 LLM 编造"已恢复"。真实环境只需把执行器替换为 Docker/CI 接口。

系统在汇总出诊断报告后，新增 **动作提案 + 动作执行** 两个节点：当诊断结果含可执行动作（回滚/重启/扩缩容/清缓存）时，按 `ACTION_RISK` **确定性风险分级**处理——低风险动作自动执行不打扰人，中高风险用 LangGraph 原生 `interrupt()` **动态冻结**整张工作流把待审批动作提交给人；人批准/拒绝后，通过 `Command(resume=...)` 从同一检查点精确续跑：

```
summary（诊断报告）
  → action_propose（LLM 结构化：has_action + action；validate_action_params 确定性校验）
      ├─ has_action=False / 参数校验失败 → memory_extract → END（不弹审批、不打扰人）
      └─ has_action=True → action_execute（按 ACTION_RISK 确定性分流）
          ├─ low（clear_cache）→ 自动执行：调工具 + 重查真实观测验证 → memory_extract → END（execution_mode=auto）
          └─ medium/high（scale/restart/rollback）→ interrupt() ⏸️ 冻结整张图，等待人工审批
              ├─ 批准 → 调真实工具执行 + 重查真实观测验证 → memory_extract → END（execution_mode=approved）
              └─ 拒绝 → 记录拒绝原因 + LLM 生成替代方案 → memory_extract → END
```

- **新增接口**：`POST /api/chat/resume`（请求体 `{conversation_id, decision: approve|reject, comment?}`）—— 用 `Command(resume=...)` + 同一 `thread_id` 续跑被中断的图
- **中断与续跑机制**：首次流跑到 `interrupt()` 抛 `GraphInterrupt` 静默结束，流结束后用 `graph.aget_state()` 检查挂起审批，命中则推送 `approval_pending` 事件（载荷在 `snapshot.tasks[0].interrupts[0].value`）；续跑流推送 `action_result` 事件
- **动作工具化（关键升级）**：4 种动作（`clear_cache` / `scale_service` / `restart_service` / `rollback_service`）工具化进注册表（`backend/tools/deployment_tool.py`，`dangerous=True`、`tool_type=local_file`），由 `call_dangerous_tool()` 走统一工具链执行——**旁路短缓存**（`base.py` 对 dangerous 工具跳过缓存，写操作绝不缓存）、**`call_log` 留痕**（每次真实写调用记录 call_id/参数/结果，证据可追溯），与排查用只读工具在注册表内**分层隔离**（`DANGEROUS_TOOLS` 独立分组，不进任何 Worker 工具列表）
- **风险确定性分级**：`ACTION_RISK` 映射（`clear_cache`=low / `scale_service`、`restart_service`=medium / `rollback_service`=high）由代码**确定性覆盖**，不靠 LLM 自评（提案里 LLM 填的 risk 直接被代码覆盖）；low 自动执行（`execution_mode=auto`，不打断用户），medium/high `interrupt()` 冻结等人批（`execution_mode=approved`）
- **三分离（设计核心）**：**阶段分离**——排查（只读）与修复（写）严格两阶段，写只发生在 HITL 动作节点；**池子分离**——写工具不绑定任何 Worker（`DANGEROUS_TOOLS` 独立分组），LLM 在排查阶段碰不到任何写工具；**权限分离**——LLM 只有建议权（结构化提案），执行权收归确定性代码（`ACTION_RISK` 分级 + `validate_action_params` 校验 + `call_dangerous_tool` 执行）
- **对齐 Claude Code 权限模型**：风险分级对应 Claude Code PreToolUse hook 的权限判定——low 对应"自动执行（auto）"、medium/high 对应"需人工确认（交互式确认）"的敏感操作；三分离与 Claude Code"规则管硬性、LLM 管建议"一致
- **模拟执行器**：`backend/supervisor/action_executor.py` —— `validate_action_params` 校验提案参数、`call_dangerous_tool` 调注册表里的写工具、`verify_recovery()` 重查 Loki/Prometheus 真实观测如实呈现；写 `backend/data/deployment_state.json`（线程锁防并发）—— rollback 翻转 `current_commit → previous_commit`、restart 刷新部署时间、scale 改 `replicas`、clear_cache 记 `cache_cleared_at`
- **拒绝反馈重规划**：拒绝时带原因让 LLM 生成替代建议（`ACTION_REJECT_PROMPT`），是面试亮点"拒绝后带反馈重规划"
- **记忆闭环**：`action_result` 拼接进记忆抽取，跨会话记忆捕获"诊断 → 执行动作 → 验证结论"完整闭环
- **错误降级**：action_propose LLM 失败重试 2 次后默认 `has_action=False` 不弹审批；提案缺必填参数/未知动作类型被 `validate_action_params` 拦截视为无动作（见降级表）；resume 会话不存在返回 404；执行器 IO 失败如实记录

> **面试要点**：这是 LangGraph 检查点续跑的深水区——用 `interrupt()` **动态暂停**（非 `interrupt_before` 静态指定），图状态持久化到检查点，人几分钟后回来也能从同一位置无缝续跑。叠加风险分级后形成"**能自动的绝不打扰人、能确定的绝不交给概率**"：low 自动走完、medium/high 冻结等人批，LLM 只有建议权、执行权在确定性代码。

---

## 项目结构

```
ops-knowledge-bot/
├── CLAUDE.md                        # 本需求文档
├── docker-compose.yml               # Prometheus + node-exporter + Loki + Jaeger 一键启动
├── requirements.txt                 # Python 依赖
├── .env                             # API Key 等环境变量
├── backend/
│   ├── main.py                      # FastAPI 入口（SSE 流式 + REST + 会话管理）
│   ├── config.py                    # 全局配置（.env 读取）
│   ├── factory.py                   # LLM 实例工厂 + 通用 Function Calling 执行器
│   ├── prompts.py                   # 集中管理 11 个 Prompt
│   ├── supervisor/                  # Supervisor 包（models / nodes / task_planner / service_registry / graph）
│   │   ├── __init__.py              # 公共接口重新导出
│   │   ├── models.py                # State Schema + Pydantic 决策模型 + Reducer
│   │   ├── nodes.py                 # 图节点：router / signal_extract / worker_executor / summary / 记忆节点
│   │   ├── task_planner.py          # 排查任务 DAG：声明式依赖表 + 确定性 can_start（拓扑硬门槛泛化）
│   │   ├── service_registry.py      # 信号校验屏障：已知服务注册表 + 服务名归一化
│   │   └── graph.py                 # 图装配与编译（AsyncSqliteSaver 检查点）
│   ├── agents/                      # 7 个 Worker Agent（BaseAgent + WORKER_REGISTRY 注册）
│   │   ├── __init__.py              # Worker 注册表
│   │   ├── base.py                  # BaseAgent 基类（统一 LLM 调用 + 工具循环 + 错误兜底）
│   │   ├── metrics_agent.py         # Worker 1: 指标分析
│   │   ├── logs_agent.py            # Worker 2: 日志分析
│   │   ├── trace_agent.py           # Worker 3: 链路追踪
│   │   ├── change_agent.py          # Worker 4: 变更审查
│   │   ├── history_agent.py         # Worker 5: 历史案例 RAG（query rewriting + 轮次限制）
│   │   ├── topology_agent.py        # Worker 6: 资源拓扑
│   │   └── alert_agent.py           # Worker 7: 告警分析（活跃/历史告警）
│   ├── tools/                       # 工具层（ToolRegistry 统一注册，@tool_action；高危写工具 dangerous 标记独立分组）
│   │   ├── __init__.py
│   │   ├── base.py                  # BaseTool 基类（LangChain / MCP 双导出）
│   │   ├── registry.py              # ToolRegistry + 按 Worker 分组的工具列表
│   │   ├── short_ttl_cache.py       # 工具层请求哈希短缓存（防重试风暴，TTL 窗口去重）
│   │   ├── prometheus_tool.py       # Prometheus 指标查询
│   │   ├── loki_tool.py             # Loki 日志查询
│   │   ├── jaeger_tool.py           # Jaeger trace 查询
│   │   ├── github_tool.py           # GitHub 变更查询（Mock / 真实双模式）
│   │   ├── chroma_tool.py           # ChromaDB 检索（混合检索管线入口）
│   │   ├── topology_tool.py         # 加载模拟拓扑 JSON
│   │   ├── alertmanager_tool.py     # 告警查询（get_active_alerts / get_alerts_by_service，本地 JSON）
│   │   └── deployment_tool.py       # 高危写工具（clear_cache/scale/restart/rollback，dangerous 标记，只写 deployment_state.json）
│   ├── rag/                         # 混合检索管线（BM25 + 向量 + RRF + 重排）
│   │   ├── __init__.py
│   │   ├── document_loader.py       # 文档加载与切分（整条案例一个 chunk）
│   │   ├── retrieval_pipeline.py    # 插件化检索管线 + RetrievalConfig + RRF
│   │   ├── bm25_retriever.py        # BM25 稀疏检索器（jieba 分词 + 倒排索引）
│   │   ├── reranker.py              # Cross-Encoder 重排序器（可插拔）
│   │   └── vector_store.py          # ChromaDB 向量存储管理
│   ├── memory/                      # 双层记忆（跨会话召回 + 每轮抽取）
│   │   ├── __init__.py
│   │   ├── recall.py                # 跨会话记忆检索（ChromaDB conversation_memories）
│   │   ├── extract.py               # LLM 抽取关键事实 + 更新摘要
│   │   └── store.py                 # SQLite 会话存储（消息 + 每轮 Worker 摘要）
│   └── data/
│       ├── knowledge_base/          # 1000+ 条历史案例 JSON（用于 RAG）
│       ├── topology.json            # 模拟服务拓扑
│       ├── alerts.json              # 模拟告警中心数据（活跃 + 历史，服务名对齐拓扑）
│       ├── chroma_db/               # ChromaDB 持久化目录（运行时生成）
│       ├── checkpoints.db           # LangGraph 检查点（SQLite）
│       └── conversations.db         # 会话记录（SQLite）
├── scripts/
│   └── mock_data/                   # 模拟数据生成脚本（Loki 日志灌入等）
│       ├── generate_mock_data.py
│       └── case_generators.py
├── frontend/
│   ├── package.json
│   ├── vite.config.js
│   ├── index.html
│   └── src/
│       ├── main.js                  # Vue 入口
│       ├── App.vue                  # 根组件
│       ├── api/
│       │   └── chat.js              # 与后端 API 通信（SSE）
│       ├── components/
│       │   ├── ChatWindow.vue       # 聊天窗口组件
│       │   ├── ChatMessage.vue      # 单条消息组件
│       │   ├── AgentTrace.vue       # Agent 执行过程可视化面板
│       │   └── Sidebar.vue          # 会话侧边栏
│       ├── composables/
│       │   └── useConversations.js  # 会话列表/加载组合式函数
│       └── styles/
│           └── main.css             # 全局样式
└── docker/
    ├── prometheus.yml               # Prometheus 配置
    └── loki-config.yml              # Loki 配置
```

---

## 开发阶段划分（已完成状态）

### Phase 1: 基础设施 + State Schema
- [x] Docker Compose 搭建 Prometheus + node-exporter + Loki + Jaeger
- [x] ChromaDB 搭建 + BGE-M3 嵌入模型配置（替代默认英文模型）+ 知识库文档编写（1000+ 条运维案例）
- [x] BM25 倒排索引构建（jieba 分词 + rank_bm25）
- [x] RRF 融合层实现 + ChromaDB 混合检索集成
- [x] FastAPI 后端骨架 + LangGraph Supervisor 骨架 + State Schema 定义（`SupervisorState` TypedDict）
- [x] Supervisor 调度逻辑实现 —— 演进为 **LLM 每轮决策 + 信号提取 + 规则兜底** 的轮次循环（最初是静态路由表，已重构）
- [x] LLM 对接（OpenAI/DeepSeek API，默认 DeepSeek）
- [x] Vue 3 + Element Plus 前端骨架 + SSE 流式接收

### Phase 2: 重排序 + Metrics + Change
- [x] Cross-Encoder 重排序模块（`bge-reranker-v2-m3`），可插拔接口 + 配置开关（默认 hybrid，重排可选）
- [x] Worker 5（History Agent / RAG）— 知识库 embedding→ChromaDB 入库，混合检索 + query rewriting
- [x] Worker 1（Metrics Agent）— 对接 Prometheus PromQL 查询 + 异常检测
- [x] Worker 4（Change Agent）— 对接 GitHub 变更查询（Mock / 真实双模式）

### Phase 3: 模拟数据 + Logs + Trace
- [x] 模拟数据生成脚本（scripts/mock_data/）：Loki 日志灌入等
- [x] Worker 2（Logs Agent）— 对接 Loki LogQL + 错误聚合
- [x] Worker 3（Trace Agent）— 对接 Jaeger trace 查询 + 慢 span 定位

### Phase 4: 信息传递 + Topology + 联调
- [x] Worker 6（Topology Agent）— 模拟拓扑数据 + 依赖分析
- [x] Worker 间信息传递实现（`anomaly_time_range` / `fault_service` / `change_time_window` 信号字段 + 信号提取节点）
- [x] Supervisor 轮次循环调度逻辑（并行扇出 + 信号驱动的串行深挖 + 最多 3 轮）
- [x] 右侧面板 Agent 执行过程可视化（SSE 实时更新）
- [x] 前后端联调

### Phase 5: 企业级特性 + Demo 打磨
- [x] 人在回路（`interrupt()` + 审批续跑）—— summary 后插入动作提案/执行节点，批准后模拟执行 + 重查真实观测验证，拒绝则生成替代建议（见 spec 2026-08-14）
- [x] 检索质量评估脚本（人工抽样 + MRR/NDCG 记录，`debug/eval_rag.py` 已落地，基准：Recall@10 92% / Recall@5 85% / MRR 0.687 / NDCG@10 0.648 / 平均检索延迟 453ms）
- [x] 错误降级：LLM 决策失败 / Worker 失败 / 嵌入模型不可用等 fallback 策略
- [x] 双层记忆：跨会话记忆召回 + 每轮关键事实抽取
- [x] 会话管理：会话列表 / 详情 / 删除（ChromaDB → SQLite → 检查点 顺序清理）
- [x] 面试 Demo 脚本准备（按文档中的排查链路完整跑通）
- [x] 错误处理、边界情况

> **简历亮点**: RAG 模块从纯向量检索升级为 BM25+向量混合检索+Cross-Encoder 重排序的插件化管线；编排从静态路由表演进为 LLM 决策驱动的轮次循环；新增 AMP 协议统一 Worker 上报为 REPORT/ASK/PROPOSE 结构化消息（含引用关系与工具真实证据分数），实现多 Agent 证据互证与链路追踪，消息写回 State 前经 Schema + 规则双重校验防 LLM 幻觉污染排查链。展示对 Supervisor 模式、检索工程与消息协议的深入理解。

> **HITL 高危动作审批闸门**：将回滚/重启/扩缩容/清缓存 4 类高危写操作工具化进注册表（带 dangerous 标记、旁路缓存、call_log 留痕），与排查用只读工具分层隔离；LLM 仅有建议权（结构化提案），执行权收归确定性代码——按 risk 确定性分级：低风险自动执行、中高风险 `interrupt()` 冻结等人审批，批准后调用真实工具执行并经真实观测验证、拒绝后带原因重规划（对齐 Claude Code 权限模型）。
