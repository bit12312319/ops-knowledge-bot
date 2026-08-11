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
| **LLM** | 支持 OpenAI / DeepSeek API 切换 |
| **外部系统** | Prometheus（指标）、Loki（日志）、Jaeger（链路追踪）、GitHub API（变更审查） |
| **容器化** | Docker Compose |
| **前端设计** | frontend-design + UI/UX Pro Max skill |

---

## 核心架构：Supervisor 多 Agent 模式

```
用户提问 → FastAPI → Supervisor Agent（LangGraph）
                        ├── Worker 1: 指标分析 Agent → Prometheus（Docker 真实数据）
                        ├── Worker 2: 日志分析 Agent → Loki（Docker + 模拟日志）
                        ├── Worker 3: 链路追踪 Agent → Jaeger（Docker + 模拟 trace）
                        ├── Worker 4: 变更审查 Agent → GitHub API（真实调用）
                        ├── Worker 5: 历史案例 Agent → ChromaDB RAG（真实数据）
                        └── Worker 6: 资源拓扑 Agent → 模拟拓扑 JSON
                                ↓
                        汇总答案 → 返回前端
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

    # 用户原始提问
    user_query: str

    # 意图分类结果（决定路由到哪些 Worker）
    intent: Optional[str]                # "metrics" | "logs" | "trace" | "change" | "history" | "topology" | "multi"

    # 各 Worker 返回的中间结果
    metrics_result: Optional[str]
    logs_result: Optional[str]
    trace_result: Optional[str]
    change_result: Optional[str]
    history_result: Optional[str]
    topology_result: Optional[str]

    # Worker 执行顺序 / 并行组
    worker_plan: Optional[List[str]]     # 例如 ["metrics||trace", "logs", "change", "topology||history"]

    # 最终综合分析结果
    final_answer: Optional[str]

    # 错误降级标记
    degraded_workers: Optional[List[str]]  # 记录哪些 Worker 挂了，用了降级数据

    # 异常时间窗口（Metrics Agent 发现后，传递给 Logs/Trace Agent 缩小检索范围）
    anomaly_time_range: Optional[dict]     # {"start": "2026-08-01T02:03:00Z", "end": "2026-08-01T02:08:00Z"}

    # 故障服务名（Trace/Logs Agent 发现后，传递给 Topology Agent 查依赖，也传给 Change Agent 查该服务的变更记录）
    fault_service: Optional[str]           # "inventory-service"

    # 变更时间窗口（Change Agent 发现后，传递给 Logs/Trace Agent 做变更前后日志对比）
    change_time_window: Optional[dict]     # {"start": "2026-08-01T01:52:00Z", "end": "2026-08-01T02:10:00Z"}
```

### 路由逻辑（Supervisor 决策表）

Supervisor 使用 **LLM 意图分类 + 规则路由** 混合模式。先由 LLM 对用户提问做意图分类（支持多标签），再根据下表决定调用哪些 Worker、串行还是并行：

| 用户提问特征 | 意图标签 | 调用 Worker | 执行模式 |
|---|---|---|---|
| "CPU/内存/延迟/错误率" | `metrics` | Worker 1 | 单独调用 |
| "报错/异常/崩溃日志" | `logs` | Worker 2 | 单独调用 |
| "请求慢/调用链" | `trace` | Worker 3 | 单独调用 |
| "谁改了/部署/配置变更" | `change` | Worker 4 | 单独调用 |
| "以前遇到过/历史案例" | `history` | Worker 5 | **追加调用**（几乎每次都要，作为参考） |
| "影响哪些服务/依赖" | `topology` | Worker 6 | 单独调用 |
| "为什么延迟飙升/排查故障" | `multi` | Worker 1 + 3 + 5 | **并行**（Metrics + Trace 同时查，History 追加） |
| "这次部署后出了什么问题" | `multi` | Worker 4 + 2 + 5 | **串行**（先查变更时间窗口 → 再查该窗口内日志） |

**设计原则**：
- **History Agent (Worker 5) 几乎每次追加调用** —— 检索历史类似案例作为参考，成本低、价值高
- **Metrics + Trace 可并行** —— 排查延迟问题时两者无依赖关系，各自独立查询后汇总
- **Change → Logs 可串行** —— 先拿到变更时间窗口，再在该窗口内查日志，减少无效检索
- **Topology 在确定故障服务后才调用** —— 依赖 Trace/Logs 的分析结果，输入是 `fault_service`

**复合模式（先并行后串行）**：排查类问题最常见的执行模式，上面的简单路由表不覆盖。实际流程为：

```
Step 1: 意图分类 → "multi"（排查类问题）
        │
Step 2: ⚡ 并行组 [Worker 1 (Metrics) || Worker 3 (Trace)]
        │  └── 两者无依赖，同时执行
        │  └── 输出: anomaly_time_range + fault_service
        │
Step 3: 🔗 串行组（信息驱动）
        ├── Worker 2 (Logs)     ← 接收 anomaly_time_range + fault_service
        ├── Worker 4 (Change)   ← 接收 anomaly_time_range + fault_service
        ├── Worker 6 (Topology) ← 接收 fault_service
        └── Worker 5 (History)  ← 不依赖上游，追加检索
        │  └── 这一组 Worker 可以部分并行（Logs + Change 都只依赖 Step 2 的输出）
        │     但 Topology 依赖 Logs/Trace 确认的 fault_service
        │
Step 4: Supervisor 汇总所有结果 → 综合研判
```

> **面试要点**：Workers 不是无脑全并行。并行组（Step 2）解决"找线索"问题，串行组（Step 3）解决"沿着线索深挖"问题。这种分阶段执行是 Supervisor 模式的核心价值，面试时重点讲这一点。

### Worker 间信息传递（关键：多 Agent 协作 vs 分别干活）

这是 Supervisor 模式最有价值的部分。多个 Agent 不是各自独立查询然后拼答案，而是 **前面的发现驱动后面的查询方向**：

```
Step 2: ⚡ 并行组（找线索，无依赖）
  Metrics Agent                       Trace Agent
  query_promql(p99)                   search_traces("payment-service")
     │ 发现 p99=5.2s                      │ 发现 inventory-service 耗时 4.8s
     │ 输出 anomaly_time_range            │ 输出 fault_service
     └──────────┬─────────────────────────┘
                ▼
Step 3: 🔗 串行组（沿线索深挖，接收上游数据）
  ├── Logs Agent                         ← anomaly_time_range + fault_service
  │     └── 在 02:03-02:08 窗口内检索 inventory-service 的 ERROR 日志
  ├── Change Agent                       ← anomaly_time_range
  │     └── 查 01:52 前后的 inventory-service 部署/提交记录
  │     └── 输出 change_time_window → 可再传给 Logs/Trace 做变更前后对比
  ├── Topology Agent                     ← fault_service
  │     └── 分析 inventory-service 的上下游依赖
  └── History Agent                      ← 不依赖上游，用 user_query 检索
        └── 检索类似历史案例
                │
                ▼
Step 4: Supervisor 汇总所有 Worker 结果 → 综合研判 → 生成最终答案
```

**信息传递字段**（在 State Schema 中定义）：
- `anomaly_time_range`: Metrics → Logs / Trace / Change（缩小时间范围）
- `fault_service`: Trace → Logs / Topology / Change（锁定故障服务）
- `change_time_window`: Change → Logs / Trace（变更前后日志对比，可选第二轮调用）

### 错误降级策略

| 故障场景 | 降级策略 |
|---|---|
| Prometheus 不可达 | Metrics Agent 返回"指标查询失败"，Supervisor 跳过该 Worker，其他 Worker 继续 |
| Loki 无匹配日志 | Logs Agent 返回空结果，提示"该时间窗口内无异常日志" |
| GitHub API 限流 | Change Agent 使用本地缓存的最近变更记录 |
| 某 Worker 超时（>30s） | Supervisor 标记 `degraded_workers`，不等待该 Worker，用已有结果生成回答 |
| 全部 Worker 失败 | 返回"当前无法完成诊断，请手动检查各系统"，避免编造答案 |

---

## 6 个 Worker Agent 详细设计

### Worker 1：指标分析 Agent（Metrics Agent）
- **职责**: 检测时序数据（CPU/内存/延迟/错误率）的异常拐点
- **工具**: Prometheus HTTP API（直接查询 PromQL）
- **工具签名**:
  - `query_promql(promql: str, time_range: str) -> dict` — 执行 PromQL 查询，返回时序数据
  - `get_alert_rules() -> list` — 获取当前活跃的告警规则列表
  - `get_metric_metadata(metric_name: str) -> dict` — 获取指标的类型和描述信息
- **实现**: Docker prom/prometheus 监控本机，100% 真实数据
- **触发场景**: 用户问 "CPU 为什么突然飙升"、"检查一下内存使用"

### Worker 2：日志分析 Agent（Logs Agent）
- **职责**: 从日志中提取高频错误堆栈和异常模式
- **工具**: Loki HTTP API（LogQL 查询）
- **工具签名**:
  - `query_logql(logql: str, time_range: str = None) -> dict` — 执行 LogQL 查询，支持时间范围过滤
  - `get_error_summary(time_range: str) -> dict` — 按错误类型聚合，返回 Top N 高频错误
  - `get_service_logs(service_name: str, time_range: str) -> list` — 按服务名过滤日志
  - **接收上游**: 如果 State 中有 `anomaly_time_range`，自动缩小检索窗口；如果有 `fault_service`，优先检索该服务日志
- **实现**: Docker grafana/loki，启动时灌入模拟日志数据
- **触发场景**: 用户问 "最近有什么错误日志"、"查一下这个报错"

### Worker 3：链路追踪 Agent（Trace Agent）
- **职责**: 分析调用链，定位故障服务/接口
- **工具**: Jaeger HTTP API
- **工具签名**:
  - `search_traces(service_name: str, time_range: str, min_duration: str = "1s") -> list` — 按服务名和时间范围搜索 trace
  - `get_trace_detail(trace_id: str) -> dict` — 获取单个 trace 的完整 span 树（含每个 span 耗时）
  - `find_slowest_span(trace_id: str) -> dict` — 定位 trace 中最慢的 span
  - **接收上游**: 如果 State 中有 `anomaly_time_range`，优先检索该时间窗口内的 trace
- **实现**: Docker jaegertracing/all-in-one，使用模拟 trace 数据
- **触发场景**: 用户问 "这次请求慢在哪个环节"

### Worker 4：变更审查 Agent（Change Agent）
- **职责**: 查询告警前 1 小时内的代码部署、配置变更
- **工具**: GitHub REST API（真实调用）
- **工具签名**:
  - `get_recent_commits(repo: str, time_range: str) -> list` — 获取指定时间范围内的 commit 列表
  - `get_commit_diff(commit_sha: str) -> str` — 获取某次 commit 的变更内容 diff
  - `get_recent_deployments(repo: str, time_range: str) -> list` — 获取最近部署事件（GitHub Deployments API / 或 CI pipeline 记录）
  - **输出传递**: 返回的 `change_time_window` 传递给 Logs/Trace Agent，做变更前后对比
- **实现**: 直接 HTTP 请求 GitHub API
- **触发场景**: 用户问 "最近谁改了代码"、"有没有配置变更"

### Worker 5：历史案例检索 Agent（History Agent / RAG）
- **职责**: RAG 检索历史事故记录，提供参考修复方案
- **向量存储**: ChromaDB（本地向量数据库）
- **嵌入模型**: `BAAI/bge-m3`（HuggingFace / sentence-transformers，1024 维，中英双语，稠密向量）
- **检索架构**: 插件化多阶段检索管线（RetrievalPipeline），稀疏检索 + 稠密检索 + RRF 融合 + Cross-Encoder 重排序
- **选型理由**: 运维领域中英术语混杂（Prometheus、Loki、CPU throttling 等英文术语 + 中文案例描述），纯向量检索对精确术语匹配（如 "OOM"、"heap space"）召回不稳定。混合检索互补：BM25 处理精确关键词匹配，BGE-M3 处理语义相似，RRF 融合两者，Cross-Encoder 做最终精排
- **工具签名**:
  - `search_similar_cases(query: str, top_k: int = 5) -> list` — 向量相似度检索，返回最相关的历史案例及修复方案
  - `get_case_detail(case_id: str) -> dict` — 获取案例全文（含根因、修复步骤、复盘记录）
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
└─────────────────────────────────────────────┘
```

  - **Stage 1 (BM25 稀疏检索)**: 利用 `rank_bm25` 库 + `jieba` 中文分词，对知识库文档构建倒排索引。处理精确术语匹配（如 "OOM"、"NullPointerException"）场景，弥补纯向量检索对专业术语召回不足的短板
  - **Stage 2 (BGE-M3 稠密检索)**: 沿用现有 ChromaDB 向量检索，处理语义相似场景（如 "内存不够" ↔ "heap space 耗尽"）
  - **Stage 3 (RRF 融合)**: 对 BM25 和 BGE-M3 各自返回的 top-K×N 结果做 Reciprocal Rank Fusion，取交集/并集后按加权排名合并。k 参数默认 60
  - **Stage 4 (Cross-Encoder 重排序)**: 使用 `BAAI/bge-reranker-v2-m3` 对候选集逐对打分，精排后输出最终结果。重排序模块设计为可插拔接口，初期已实现但在小数据量场景可配置跳过（性能考虑）
  - **分块策略**: 按事故案例整条切分（每条案例一个 chunk），不做滑动窗口（文档量小，避免碎片化）
  - **知识库**: 自建 20+ 条运维事故案例 JSON/Markdown + 结构化字段
  - **评估**: 因文档量小，暂不引入 MRR/命中率等量化指标；通过 Demo 脚本人工抽样验证
- **实现**: pip install chromadb sentence-transformers，自建 20+ 条运维事故案例文档，注意：切换嵌入模型后需重建向量索引
- **触发场景**: 几乎每次查询都会调用，作为参考

### Worker 6：资源拓扑 Agent（Topology Agent）
- **职责**: 分析故障服务依赖的上/下游，判断故障传播路径
- **工具**: 本地模拟拓扑 JSON 文件（未来可扩展为从 Prometheus `up` 查询实时构建拓扑）
- **工具签名**:
  - `get_service_dependencies(service_name: str) -> dict` — 查询指定服务的上下游依赖关系
  - `get_impact_analysis(service_name: str) -> dict` — 分析服务故障的影响范围（哪些下游会受影响）
  - **接收上游**: 依赖 State 中的 `fault_service`（由 Logs/Trace Agent 发现），不独立运行
- **实现**: 手工编写一个微服务拓扑关系图（JSON），Agent 读取分析
- **设计意图**: 展示 Agent 间信息传递 —— Topology Agent 不直接对应用户提问，而是接受其他 Worker 发现的故障服务名作为输入
- **触发场景**: 用户问 "这个服务挂了会影响哪些下游"（显式触发），或在故障排查中 Supervisor 自动调用（隐式触发，当 `fault_service` 非空时）

---

## 面试 Demo 演示脚本（核心亮点）

### 模拟场景：凌晨 2 点支付系统故障排查

```
用户提问：
"支付系统 p99 延迟突然飙升到 5 秒，帮我排查一下是什么原因"
```

### 完整排查链路（展示多 Agent 协作）

```
1. Supervisor 意图分类 → "multi"（延迟飙升 = Metrics + Trace 并行 + History 追加）
   worker_plan = ["metrics||trace", "history"]   # || 表示并行组

2. ⚡ 并行组执行：
   ├── Worker 1 (Metrics Agent)
   │   └── query_promql("histogram_quantile(0.99, rate(http_request_duration_seconds_bucket[5m]))")
   │       → CPU 正常 45%，内存正常 62%，但支付服务 p99=5.2s（基线 200ms）
   │       → 异常时间窗口 anomaly_time_range = 02:03-02:08
   │
   └── Worker 3 (Trace Agent)
       └── search_traces("payment-service", "02:03-02:08", min_duration="3s")
           → 发现慢 trace: payment-service → inventory-service 耗时 4.8s（占 96%）
           → 定位故障服务 fault_service = "inventory-service"

3. 🔗 信息传递后串行执行：
   ├── Worker 2 (Logs Agent)
   │   └── get_service_logs("inventory-service", "02:03-02:08")
   │       → 高频错误: "java.lang.OutOfMemoryError: Java heap space"
   │       → 堆栈指向 /api/inventory/check-stock 接口
   │
   ├── Worker 4 (Change Agent)
   │   └── get_recent_commits("inventory-service", "01:00-02:10")
   │       → 发现 commit abc123: "refactor: 优化库存查询，改用全量加载到内存"
   │       → 提交人: @zhangsan，时间: 01:52
   │
   ├── Worker 6 (Topology Agent)
   │   └── get_impact_analysis("inventory-service")
   │       → 上游: payment-service（当前慢）、order-service
   │       → 下游: warehouse-service（受影响）、notification-service
   │       → 结论: 库存服务故障影响支付 + 订单 + 仓库通知
   │
   └── Worker 5 (History Agent)
       └── search_similar_cases("inventory OOM 全量加载内存")
           → 检索到案例 #14: "2025-11-03 订单服务因全量查询导致 OOM"
           → 修复方案: 改回分页查询 + 增加 heap dump 监控

4. Supervisor 综合研判 → 生成最终答案：
   "支付系统延迟飙升的根因是 inventory-service 在 01:52 部署的 commit abc123
    将库存查询改为全量加载到内存，导致 Java heap OOM。
    inventory-service 的上游包括 payment-service 和 order-service，
    下游影响 warehouse-service 和 notification-service。
    建议立即回滚 commit abc123，参考历史案例 #14 改为分页查询方案。"
```

### Demo 展示要点（面试时引导面试官关注）

| 展示点 | 对应的 Agent 能力 |
|---|---|
| Supervisor 自动判断"延迟飙升"需要并行查 Metrics + Trace | **LLM 意图分类 + 路由决策** |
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
| Worker 4: Change | GitHub API | ✅ 100% 真实 |
| Worker 5: History | ChromaDB + 自建知识库 | ✅ 100% 真实 |
| Worker 6: Topology | 模拟拓扑 JSON | ⚠️ 纯模拟数据 |

### 模拟数据生成策略

模拟数据的目的是让 Demo 排查链路跑通，而非构建完整的运维数据平台。

| 组件 | 模拟方式 | 数据内容 |
|---|---|---|
| **Loki (模拟日志)** | Python 脚本在 Loki 启动后通过 HTTP `/loki/api/v1/push` 批量灌入 | 覆盖 5 个微服务的 INFO/WARN/ERROR 日志，包含 OOM 堆栈、DB 超时、Nginx 502 等典型故障模式，时间跨度 7 天 |
| **Jaeger (模拟 trace)** | 预生成 JSON 格式的 trace 数据，通过 Jaeger HTTP API 批量导入（或使用 `otel-cli` 生成 demo trace） | 3 条正常 trace（p99 < 200ms）+ 2 条故障 trace（payment-service→inventory-service 耗时 4.8s，含完整 span 树），与模拟日志中的故障时间对齐 |
| **Topology (模拟拓扑)** | 手写 JSON 文件 `topology.json` | 6 个微服务（payment / order / inventory / warehouse / notification / gateway）的依赖关系图，含端口、协议、健康检查端点 |
| **ChromaDB (知识库)** | Python 脚本从 `data/knowledge_base/` 读取 Markdown/JSON 文档，embedding 后写入 ChromaDB | 20+ 条运维事故案例（OOM / CPU 飙升 / 磁盘满 / 网络超时 / DB 死锁等），每条含标题、症状、根因、修复步骤、标签 |

**关联性设计**（关键）：
- 模拟日志中 inventory-service 的 OOM 时间线与模拟 trace 中 inventory-service 变慢在 **同一时间窗口（02:03-02:08）**
- 知识库中的案例 #14（"全量加载导致 OOM"）的 `tags` 包含 `["OOM", "inventory", "全量查询"]`，与 Demo 场景的故障特征匹配
- GitHub 变更记录指向同一 repo 的 commit abc123


### 工程架构亮点（简历向）

| 工程特征 | 具体体现 |
|---|---|
| **插件化检索管线** | `RetrievalPipeline` 抽象，Stage 0-4 每个阶段可插拔替换，支持配置驱动切换（纯向量/混合/混合+重排） |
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

Agent 工作流执行可能持续 30 秒以上，不能让用户盯着空白屏幕。使用 LangGraph 的 `astream_events` 实现：

```python
# FastAPI 后端 —— SSE 端点
@app.get("/chat/stream")
async def chat_stream(query: str):
    async def event_generator():
        async for event in supervisor_graph.astream_events(
            {"user_query": query}, version="v2"
        ):
            if event["event"] == "on_chain_start":
                # 推送: "正在调用 Worker 1 (Metrics Agent)..."
                yield f"data: {json.dumps({'type': 'worker_start', 'name': event['name']})}\n\n"
            elif event["event"] == "on_chain_end":
                # 推送: "Worker 1 返回: CPU 正常，p99=5.2s"
                yield f"data: {json.dumps({'type': 'worker_done', 'output': event['data']['output']})}\n\n"
    return StreamingResponse(event_generator(), media_type="text/event-stream")
```

- 前端使用 `EventSource` 接收 SSE，右侧面板实时更新 Worker 状态（执行中 / 已完成 / 返回结果）
- 避免 WebSocket 的额外复杂度，SSE 足够覆盖单向推送需求

### 人在回路（Human-in-the-Loop）

变更审查等涉及破坏性操作建议的场景，使用 LangGraph 的 `interrupt_before` 机制：

```python
# Supervisor 图中定义中断点
supervisor_graph.compile(
    checkpointer=SqliteSaver.from_conn_string("checkpoints.db"),
    interrupt_before=["action_node"]  # 在给出"建议回滚"等操作建议前暂停
)
```

用户批准后才继续执行，体现企业级安全设计。

---

## 项目结构

```
ops-knowledge-bot/
├── claude.md                        # 本需求文档
├── docker-compose.yml               # Prometheus + Loki + Jaeger 一键启动
├── requirements.txt                 # Python 依赖
├── .env                             # API Key 等环境变量
├── backend/
│   ├── main.py                      # FastAPI 入口
│   ├── config.py                    # 全局配置
│   ├── supervisor.py                # Supervisor Agent（LangGraph 图定义）
│   ├── workers/
│   │   ├── __init__.py
│   │   ├── metrics_agent.py         # Worker 1: 指标分析
│   │   ├── logs_agent.py            # Worker 2: 日志分析
│   │   ├── trace_agent.py           # Worker 3: 链路追踪
│   │   ├── change_agent.py          # Worker 4: 变更审查
│   │   ├── history_agent.py         # Worker 5: 历史案例 RAG
│   │   └── topology_agent.py        # Worker 6: 资源拓扑
│   ├── tools/
│   │   ├── __init__.py
│   │   ├── prometheus_tool.py       # Prometheus PromQL 查询工具
│   │   ├── loki_tool.py             # Loki LogQL 查询工具
│   │   ├── jaeger_tool.py           # Jaeger trace 查询工具
│   │   ├── github_tool.py           # GitHub 变更查询工具
│   │   └── chroma_tool.py           # ChromaDB 检索工具
│   ├── rag/
│   │   ├── __init__.py
│   │   ├── document_loader.py       # 文档加载与切分
│   │   ├── retrieval_pipeline.py    # 插件化检索管线（BM25 + 向量 + RRF + 重排）
│   │   ├── bm25_retriever.py        # BM25 稀疏检索器（jieba 分词 + 倒排索引）
│   │   ├── reranker.py              # Cross-Encoder 重排序器（可插拔接口）
│   │   └── vector_store.py          # ChromaDB 向量存储管理
│   └── data/
│       ├── mock_logs/               # 模拟日志数据
│       ├── mock_traces/             # 模拟 trace 数据
│       ├── topology.json            # 模拟服务拓扑
│       └── knowledge_base/          # 历史案例知识库文档（用于 RAG）
├── frontend/
│   ├── package.json
│   ├── vite.config.js
│   ├── index.html
│   └── src/
│       ├── main.js                  # Vue 入口
│       ├── App.vue                  # 根组件
│       ├── api/
│       │   └── chat.js              # 与后端 API 通信
│       ├── components/
│       │   ├── ChatWindow.vue       # 聊天窗口组件
│       │   ├── ChatMessage.vue      # 单条消息组件
│       │   └── AgentTrace.vue       # Agent 执行过程可视化面板
│       └── styles/
│           └── main.css             # 全局样式
└── docker/
    ├── prometheus.yml               # Prometheus 配置
    ├── loki-config.yml              # Loki 配置
    └── promtail-config.yml          # Promtail 配置（日志采集）
```

---

## 开发阶段划分

### Phase 1: 基础设施 + State Schema（Week 1）
- [ ] Docker Compose 搭建 Prometheus + Loki + Jaeger
- [ ] ChromaDB 搭建 + BGE-M3 嵌入模型配置（替代默认英文模型）+ 知识库文档编写（20+ 条运维案例）
- [ ] BM25 倒排索引构建（jieba 分词 + rank_bm25）
- [ ] RRF 融合层实现 + ChromaDB 混合检索集成
- [ ] FastAPI 后端骨架 + LangGraph Supervisor 骨架 + State Schema 定义（`SupervisorState` TypedDict）
- [ ] Supervisor 路由逻辑实现（LLM 意图分类 + 规则路由表）
- [ ] LLM 对接（OpenAI/DeepSeek API）
- [ ] Vue 3 + Element Plus 前端骨架 + SSE 流式接收

### Phase 2: 重排序 + Metrics + Change（Week 2）
- [ ] Cross-Encoder 重排序模块（`bge-reranker-v2-m3`），可插拔接口 + 配置开关
- [ ] Worker 5（History Agent / RAG）— 最先做：知识库 embedding→ChromaDB 入库，检索 + 返回
- [ ] Worker 1（Metrics Agent）— 对接 Prometheus PromQL 查询 + 异常检测
- [ ] Worker 4（Change Agent）— 对接 GitHub REST API 查询提交/部署记录

### Phase 3: 模拟数据 + Logs + Trace（Week 3）
- [ ] 模拟数据生成脚本：Loki 日志灌入 + Jaeger trace 导入（注意关联性设计）
- [ ] Worker 2（Logs Agent）— 对接 Loki LogQL + 错误聚合
- [ ] Worker 3（Trace Agent）— 对接 Jaeger trace 查询 + 慢 span 定位

### Phase 4: 信息传递 + Topology + 联调（Week 4）
- [ ] Worker 6（Topology Agent）— 模拟拓扑数据 + 依赖分析
- [ ] Worker 间信息传递实现（`anomaly_time_range` / `fault_service` 字段传递）
- [ ] Supervisor 并行/串行调度逻辑完善
- [ ] 右侧面板 Agent 执行过程可视化（SSE 实时更新）
- [ ] 前后端联调

### Phase 5: 企业级特性 + Demo 打磨（Week 5+）
- [ ] 人在回路（`interrupt_before`）—— 变更回滚等操作建议前暂停等待确认
- [ ] 检索质量评估脚本（人工抽样 + MRR/NDCG 记录，为后续迭代留基准）
- [ ] 错误降级：Worker 超时/不可达时的 fallback 策略
- [ ] 面试 Demo 脚本准备（按文档中的排查链路完整跑通）
- [ ] 错误处理、边界情况
- [ ] UI/UX Pro Max 设计审核

> **简历亮点**: RAG 模块从纯向量检索升级为 BM25+向量混合检索+Cross-Encoder 重排序的插件化管线，展示对信息检索系统的深入理解和企业级工程抽象能力
