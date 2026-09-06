# 运维知识库助手 · Operations Knowledge Bot

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.13-3776AB?logo=python" alt="Python 3.13">
  <img src="https://img.shields.io/badge/LangGraph-0.3-FF6F00" alt="LangGraph">
  <img src="https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi" alt="FastAPI">
  <img src="https://img.shields.io/badge/Vue-3.5-4FC08D?logo=vue.js" alt="Vue 3">
  <img src="https://img.shields.io/badge/ChromaDB-0.5-FFA500" alt="ChromaDB">
  <img src="https://img.shields.io/badge/BGE--M3-1024d-blueviolet" alt="BGE-M3">
  <img src="https://img.shields.io/badge/license-MIT-green" alt="MIT">
</p>

<p align="center"><strong>企业级多 Agent 协作运维诊断系统</strong> —— Supervisor（LangGraph）编排 7 个专业 Agent，覆盖指标、日志、链路、变更、历史案例、资源拓扑、告警七大维度，实现运维故障的自动排查与根因分析；结论经 AMP 证据链可溯源，高危动作走 L0/L1/L2 分级 + dry-run + 爆炸半径门禁。</p>

---

## 演示截图

<p align="center">
  <img src="docs/screenshots/demo_rag.png" alt="历史案例 RAG 检索演示" width="100%">
  <br/><em>Supervisor 调度 History Agent（RAG 混合检索）检索库存服务 OOM 历史案例，返回根因分析 + 影响评估 + 修复建议</em>
</p>

<p align="center">
  <img src="docs/screenshots/demo_multiagent.png" alt="多 Agent 协作排查演示" width="100%">
  <br/><em>多 Agent 编排：变更审查 Agent（真实 GitHub 提交记录）与历史案例 Agent 联合分析，逐轮推进排查</em>
</p>

---

## 核心架构

```mermaid
graph TB
    U[用户提问] --> API[FastAPI + SSE]
    API --> S[Supervisor Agent<br/>LangGraph 编排]
    
    S --> W1[Worker 1<br/>📊 指标分析<br/>Prometheus]
    S --> W2[Worker 2<br/>📋 日志分析<br/>Loki]
    S --> W3[Worker 3<br/>🔗 链路追踪<br/>Jaeger]
    S --> W4[Worker 4<br/>🔄 变更审查<br/>GitHub API]
    S --> W5[Worker 5<br/>📚 历史案例<br/>ChromaDB RAG]
    S --> W6[Worker 6<br/>🗺️ 资源拓扑<br/>拓扑 JSON]
    
    W1 --> S
    W2 --> S
    W3 --> S
    W4 --> S
    W5 --> S
    W6 --> S
    
    S --> A[综合研判 → 根因 + 影响范围 + 修复建议]
    A --> UI[前端实时展示]
    
    style S fill:#409eff,color:#fff
    style W5 fill:#e6a23c,color:#fff
```

**路由策略**：先并行找线索（Metrics + Trace）→ 再串行深挖（Logs + Change + Topology）→ History 追加检索。Agent 之间通过共享 State 传递 `anomaly_time_range`、`fault_service`、`change_time_window` 等上下文，前面的发现驱动后面的查询方向。

---

## 核心特性

- **Supervisor 多 Agent 协作**：LangGraph 图编排，LLM 意图分类 + 规则路由混合决策，支持并行/串行/复合模式
- **信息驱动链式调用**：Agent 间通过共享 State 传递上下文（异常时间窗口 → 故障服务名 → 变更时间窗口），而非各自独立查询后拼答案
- **混合检索 RAG 管线**：BM25 稀疏检索（jieba 分词）+ BGE-M3 稠密向量 + RRF 融合 + Cross-Encoder 重排序，插件化可插拔扩展
- **SSE 实时可视化**：`astream_events` 流式推送，右侧面板展示每个 Worker 的实时执行状态与返回结果
- **错误降级韧性**：Worker 级 try/except + 全局降级标记，部分系统不可达时其余 Worker 继续执行
- **真实 + 模拟数据分层**：Prometheus 真实指标 + Loki/Jaeger 模拟故障数据 + GitHub 真实 API + 自建 1000+ 条运维案例知识库
- **双 LLM 提供商**：OpenAI / DeepSeek 一键切换，配置文件驱动
- **人在回路（L0/L1/L2 + dry-run）**：高危写操作与排查只读工具分层隔离；按风险确定性分级——低风险自动执行、中高风险经 LangGraph `interrupt()` 冻结等人工审批。审批载荷附 **dry-run 字段级预演**（将发生哪些变更）与 **爆炸半径**（按拓扑受影响服务数）；批准后真实执行 + 重查观测回验，拒绝带原因自动重规划，断点可续跑
- **确定性异常检测**：`detect_metric_anomaly` 3-Sigma/EWMA/MAD 三算法投票，输出异常时间窗 + 严重度，指纹去重防告警刷屏（合成注入评测：检出 20/20、正常 0 误报）
- **服务依赖图影响面**：`analyze_service_impact` 基于依赖图（Neo4j / 内存兜底）BFS 反查上游候选、下游影响面与传播链，供排查引用并复用为高危动作爆炸半径
- **工具层熔断器**：外部依赖连续失败自动 OPEN（CLOSED/OPEN/HALF_OPEN），冷却期内短路不再反复撞下游；危险写工具旁路，绝不静默跳过已批准动作

---

## 技术栈

| 层级 | 技术 |
|---|---|
| **Agent 框架** | LangGraph（StateGraph + Command + Send） |
| **Web 后端** | FastAPI + SSE (`sse-starlette`) |
| **Web 前端** | Vue 3 + Vite + Element Plus |
| **LLM** | DeepSeek（`langchain-openai` 统一接口） 
| **向量数据库** | ChromaDB（本地持久化） | BGE3
| **嵌入模型** | `BAAI/bge-m3`（1024 维，中英双语） |
| **混合检索** | `rank_bm25` + jieba 分词 + RRF 融合 |
| **重排序** | `BAAI/bge-reranker-v2-m3`（Cross-Encoder） |
| **外部系统** | Prometheus · Loki · Jaeger · GitHub REST API · Neo4j（服务依赖图，可降级内存） |
| **容器化** | Docker Compose |

---

## 快速开始

### 前置条件

- Python 3.13+
- Node.js 20+
- Docker Desktop（用于 Prometheus + Loki + Jaeger）

### 安装

```bash
# 1. 克隆项目
git clone https://github.com/bit12312319/ops-knowledge-bot.git
cd ops-knowledge-bot

# 2. 创建虚拟环境 + 安装依赖
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 3. 安装前端依赖
cd frontend && npm install && cd ..

# 4. 配置 LLM API Key
cp .env.example .env
# 编辑 .env，填入 OPENAI_API_KEY 或 DEEPSEEK_API_KEY
```

### 启动

```bash
# 1. 启动 Docker 基础设施（Prometheus + Loki + Jaeger + Neo4j + mock exporter）
#    Neo4j（服务依赖图，analyze_service_impact 真库后端）可选：不起时自动降级内存图
docker-compose up -d

# 2. 导入知识库到 ChromaDB（首次运行，BGE-M3 模型会下载 ~1.3GB）
python -m backend.rag.vector_store

# 3. 启动后端（终端 1）
python -m backend.main

# 4. 启动前端（终端 2）
cd frontend && npm run dev
```

访问 `http://localhost:5173`，输入 Demo 问题：

> 支付系统 p99 延迟突然飙升到 5 秒，帮我排查一下是什么原因

### Demo 排查链路

```
用户提问 → Supervisor 意图分类 "multi"
  → ⚡ 并行: Metrics Agent（发现 p99=5.2s，时间窗口 02:03-02:08）
          + Trace Agent（定位 inventory-service 耗时 4.8s）
  → 🔗 串行: Logs Agent（OOM 堆栈）→ Change Agent（发现 commit abc123）
          → Topology Agent（分析上下游影响）→ History Agent（检索类似案例）
  → 综合研判: 根因 + 影响范围 + 修复建议
```

---

## 系统设计

### Supervisor-Worker 模式

```
                    ┌─────────────┐
                    │  Supervisor  │  ← LLM 意图分类 + 路由决策
                    └──┬───┬───┬──┘
                       │   │   │
          ┌────────────┼───┼───┼────────────┐
          │            │   │   │            │
     Step 2: 并行组   │   │   │   Step 3: 串行组
     (找线索)        │   │   │   (沿线索深挖)
     ┌──┐ ┌──┐      │   │   │   ┌──┐ ┌──┐ ┌──┐
     │M │ │T │      │   │   │   │L │ │C │ │Tp│
     └──┘ └──┘      │   │   │   └──┘ └──┘ └──┘
       ↘  ↙         │   │   │       ↑   ↑   ↑
    输出:            │   │   │      接收上游数据
    anomaly_time_range  │   │   fault_service
    fault_service       │   │   anomaly_time_range
                        │   │
                    ┌──┘   └──┐
                    │ History │  ← 追加检索
                    └─────────┘
```

### 数据流

```mermaid
sequenceDiagram
    participant U as 用户
    participant F as FastAPI
    participant S as Supervisor
    participant M as Metrics Agent
    participant T as Trace Agent
    participant L as Logs Agent
    participant C as Change Agent
    participant H as History Agent
    participant TP as Topology Agent
    
    U->>F: POST /api/chat/stream
    F->>S: 初始 State
    
    Note over S: 意图分类 + 构建执行计划
    
    par 并行组
        S->>M: 查询 Prometheus
        M-->>S: p99=5.2s, time_range
        S->>T: 查询 Jaeger
        T-->>S: inventory-service 慢
    end
    
    Note over S: 信息传递: anomaly_time_range + fault_service
    
    S->>L: 检索 OOM 日志
    L-->>S: OOM 堆栈
    S->>C: 查询变更记录
    C-->>S: commit abc123
    S->>TP: 分析拓扑依赖
    TP-->>S: 受影响服务列表
    S->>H: 检索历史案例
    H-->>S: 案例 #14: OOM 修复方案
    
    Note over S: 综合研判
    
    S-->>F: SSE: final_answer
    F-->>U: 根因 + 影响范围 + 修复建议
```

### 意图路由决策表

| 用户提问特征 | 意图标签 | 调用 Worker | 执行模式 |
|---|---|---|---|
| CPU/内存/延迟指标 | `metrics` | Worker 1 | 单独 |
| 错误/异常日志 | `logs` | Worker 2 | 单独 |
| 请求慢/调用链 | `trace` | Worker 3 | 单独 |
| 谁改了代码/部署 | `change` | Worker 4 | 单独 |
| 影响哪些服务 | `topology` | Worker 6 | 单独 |
| 为什么延迟飙升（排查） | `multi` | 1+3+5 | **先并行后串行** |
| 部署后出问题 | `multi` | 4+2+5 | **串行链** |

---

## 工程化特性

| 特性 | 实现 |
|---|---|
| **插件化检索管线** | `RetrievalPipeline` 抽象，Stage 0-4 可插拔替换，配置驱动切换（纯向量 / 混合 / 混合+重排）；主路径为混合（hybrid），精排可切换 |
| **混合检索** | BM25 稀疏检索 + BGE-M3 稠密检索并行，RRF 融合，互补精确匹配与语义理解 |
| **SSE 流式推送** | LangGraph `astream_events` → SSE → 前端 `EventSource`，15s 心跳防断连 |
| **错误降级** | Worker 级 try/except + `degraded_workers` 标记 + 全失败 bailout |
| **双 LLM 提供商** | 环境变量 `LLM_PROVIDER` 切换，`ChatOpenAI` 统一接口兼容 OpenAI 和 DeepSeek |
| **人在回路** | LangGraph `interrupt()` 动态冻结 + `Command(resume=...)` 断点续跑；L0 低风险自动 / L1 中风险人工确认 / L2 高风险审批，审批载荷含 dry-run 预演 + 爆炸半径 |
| **配置驱动** | 全部外部依赖通过 `.env` 和 `Settings` 类管理 |

---

## 性能指标

| 指标 | 值 | 说明 |
|---|---|---|
| **MTTD 压缩** | 从 30min（人工排查）→ ~45s（自动诊断） | 基于 Demo 场景"支付系统延迟飙升" |
| **并行 Worker 耗时** | Metrics + Trace 并行执行，总耗时 = max(单 Worker)，而非 sum | 2 个并行 Worker 约 5-8s vs 串行 10-15s |
| **RAG 检索延迟** | BM25: <50ms · BGE-M3: ~200ms · Reranker: ~100ms | 1073 条案例库，CPU 模式 |
| **知识库准确率** | 200 条人工标注测试集实测：Recall@10 92% · Recall@5 85% · MRR 0.687 · NDCG@10 0.648 | `debug/eval_rag.py` hybrid 模式 |

---

## 项目结构

```
ops-knowledge-bot/
├── README.md
├── claude.md                            # 需求 + 设计文档
├── docker-compose.yml                   # 一键启动基础设施
├── requirements.txt
├── .env
├── backend/
│   ├── main.py                          # FastAPI + SSE 入口
│   ├── config.py                        # 全局配置（LLM 路由 + 外部服务）
│   ├── supervisor.py                    # Supervisor Agent（State Schema + 路由 + Graph）
│   ├── workers/                         # 6 个 Worker Agent
│   │   ├── metrics_agent.py             #   Worker 1: 指标分析
│   │   ├── logs_agent.py                #   Worker 2: 日志分析
│   │   ├── trace_agent.py               #   Worker 3: 链路追踪
│   │   ├── change_agent.py              #   Worker 4: 变更审查
│   │   ├── history_agent.py             #   Worker 5: 历史案例 RAG
│   │   └── topology_agent.py            #   Worker 6: 资源拓扑
│   ├── tools/                           # 外部系统查询工具
│   │   ├── prometheus_tool.py
│   │   ├── loki_tool.py
│   │   ├── jaeger_tool.py
│   │   ├── github_tool.py
│   │   └── chroma_tool.py               #   ChromaDB + BGE-M3 嵌入
│   ├── rag/                             # RAG 检索管线
│   │   ├── document_loader.py
│   │   ├── vector_store.py
│   │   ├── bm25_retriever.py            #   BM25 稀疏检索
│   │   ├── retrieval_pipeline.py        #   插件化检索管线
│   │   └── reranker.py                  #   Cross-Encoder 重排序
│   └── data/
│       ├── topology.json                # 服务拓扑（Demo 场景对齐）
│       └── knowledge_base/              # 1000+ 条运维事故案例
├── frontend/
│   └── src/
│       ├── App.vue
│       ├── api/chat.js                  # SSE 客户端
│       └── components/
│           ├── ChatWindow.vue
│           ├── ChatMessage.vue
│           └── AgentTrace.vue           # Agent 执行过程可视化
└── docker/
    ├── prometheus.yml
    └── loki-config.yml
```

---

## 未来规划

- [ ] **模拟数据灌入脚本**：独立 Python 脚本，将故障场景数据批量推入 Loki 和 Jaeger
- [ ] **多轮对话持久化**：`SqliteSaver` 替代 `MemorySaver`，支持跨会话上下文保持
- [ ] **LangFuse 可观测性**：接入 LangFuse 追踪 Supervisor 决策链路和工作流性能
- [ ] **Kubernetes 部署**：Helm Chart + K8s 部署，从 Docker Compose 升级为生产级
- [ ] **更多数据源**：支持 Elasticsearch 日志、Datadog APM、PagerDuty 告警等
- [ ] **评估基准**：构建标准测试集，量化 MTTD 压缩率和诊断准确率

---

## License

MIT © 2026
