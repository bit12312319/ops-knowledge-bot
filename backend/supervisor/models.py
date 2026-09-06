"""Supervisor 数据层 —— State Schema + 结构化决策 Pydantic 模型 + Reducer。"""

from typing import TypedDict, Annotated, List, Optional
from typing import Optional as OptPydantic
from langgraph.graph.message import add_messages
from langchain_core.messages import BaseMessage
from pydantic import BaseModel, Field


class WorkerAssignment(BaseModel):
    """单个 Worker 调度指令"""
    worker_type: str = Field(description="Worker 类型：metrics | logs | trace | change | history | topology | alert")
    instruction: str = Field(description="给该 Worker 的具体查询指令，含时间窗口、服务名等上下文")


class SupervisorDecision(BaseModel):
    """Supervisor LLM 的结构化决策输出"""
    next_action: str = Field(
        description="下一步：call_workers（继续调 Worker）  或 summarize（汇总输出）"
    )
    workers: list[WorkerAssignment] = Field(
        default_factory=list,
        description="本轮要调用的 Worker 列表（next_action=call_workers 时必填）"
    )
    reasoning: str = Field(
        description="决策理由，用于日志和前端面板展示"
    )
    key_findings: OptPydantic[str] = Field(
        default=None,
        description="本轮发现的关键信息摘要（anomaly_time_range、fault_service 等）"
    )


class SignalExtraction(BaseModel):
    """信号提取节点的结构化输出 —— 从 Worker 结果摘要中抽取跨 Agent 信号 + AMP 消息。

    对应 State 中三个信号字段：fault_service / anomaly_time_range / change_time_window；
    ask / propose 对应 AMP 的 ASK / PROPOSE 消息（signal_extract 一次 LLM 调用顺带产出）。
    """
    fault_service: OptPydantic[str] = Field(
        default=None,
        description="故障服务名，如 inventory-service。无明确证据则留空。",
    )
    anomaly_time_range: OptPydantic[str] = Field(
        default=None,
        description="异常时间窗口，如 02:03-02:08。无明确时间范围则留空。",
    )
    change_time_window: OptPydantic[str] = Field(
        default=None,
        description="变更时间窗口。无明确范围则留空。",
    )
    ask: OptPydantic[str] = Field(
        default=None,
        description="AMP ASK 消息：Worker 拿不定主意的问题（请求裁决）。无则留空。",
    )
    propose: OptPydantic[str] = Field(
        default=None,
        description="AMP PROPOSE 消息：Worker 提出的下一步建议。无则留空。",
    )


class ProposedAction(BaseModel):
    """待审批的运维动作（action_propose 输出，action_type 即工具名）"""
    action_type: str = Field(description="动作类型（即工具名）：clear_cache | scale_service | restart_service | rollback_service")
    target_service: str = Field(description="目标服务名，如 inventory-service")
    commit_id: OptPydantic[str] = Field(default=None, description="回滚目标 commit（rollback_service 时必填）")
    replicas: OptPydantic[int] = Field(default=None, description="目标副本数（scale_service 时必填，≥1）")
    description: str = Field(description="给人类看的动作说明（为什么做、做什么）")
    risk_level: str = Field(default="medium", description="风险等级：low | medium | high（由代码按 ACTION_RISK 覆盖）")


class ActionProposal(BaseModel):
    """动作提案节点输出 —— 该不该动 + 动作详情"""
    has_action: bool = Field(description="诊断结果是否包含可执行动作")
    action: OptPydantic[ProposedAction] = Field(default=None, description="has_action=True 时必填")


# 新查询开始的重置哨兵：main.py 传 -1 触发 _max_round 把 round 归 0
_ROUND_RESET = -1


def _max_round(a: int, b: int) -> int:
    """round 的 max reducer；b 为 _ROUND_RESET(-1) 时表示新查询开始，强制归 0。"""
    if b == _ROUND_RESET:
        return 0
    return max(a or 0, b or 0)


def _add_round_results(current: list | None, new: list | None) -> list:
    """round_results 的累积 reducer；new 为 None 表示新查询开始，重置为 []。"""
    if new is None:
        return []
    return (current or []) + (new or [])


def _add_degraded_workers(current: list | None, new: list | None) -> list:
    """degraded_workers 的累积 reducer；new 为 None 重置，顺便去重。"""
    if new is None:
        return []
    return list(dict.fromkeys((current or []) + (new or [])))


def _upsert_task_dag(current: list | None, new: list | None) -> list:
    """task_dag 按 task_id 深合并的 upsert reducer；new 为 None 重置（新查询开始）。

    深合并（非整体替换）：worker_executor 写 completed/failed 时只返回 {task_id, status}，
    靠合并保留 router 计划里写的 depends_on / skipped_reason。
    同 task_id 每轮唯一写者（router 写 pending/skipped，对应 executor 写 completed/failed），
    合并对同 key 幂等覆盖、对不同 key union，可交换可结合，与并行执行顺序无关。
    """
    if new is None:
        return []
    merged = {t.get("task_id"): t for t in (current or []) if t.get("task_id")}
    for t in (new or []):
        if t.get("task_id"):
            merged[t["task_id"]] = {**merged.get(t["task_id"], {}), **t}
    return list(merged.values())


class SupervisorState(TypedDict):
    messages: Annotated[List[BaseMessage], add_messages]
    user_query: str
    conversation_id: Optional[str]
    conversation_summary: Optional[str]
    recalled_memories: Optional[list]
    worker_type: Optional[str]
    metrics_result: Optional[str]
    logs_result: Optional[str]
    trace_result: Optional[str]
    change_result: Optional[str]
    history_result: Optional[str]
    topology_result: Optional[str]
    alert_result: Optional[str]
    metrics_available: bool
    logs_available: bool
    trace_available: bool
    change_available: bool
    history_available: bool
    topology_available: bool
    alert_available: bool
    final_answer: Optional[str]
    degraded_workers: Annotated[list, _add_degraded_workers]
    task_dag: Annotated[list, _upsert_task_dag]     # 排查任务 DAG：每轮计划（pending/skipped）+ 执行态（completed/failed）
    anomaly_time_range: Optional[str] # 异常时间窗口 从指标或者日志woker里面抽取 让路由读  不用把全天的时间翻一遍 什么时候出的事
    fault_service: Optional[str]      # 故障服务名 从链路或日志的服务名里面抽取 哪个服务出的事情
    change_time_window: Optional[str] #代码变更时间窗口 那段时间有人改过代码吗
    round: Annotated[int, _max_round]                   # 当前轮次；max reducer 防并行写冲突，-1 哨兵重置
    round_results: Annotated[list, _add_round_results]  # 累积结果摘要（None 哨兵重置）
    protocol_messages: Annotated[list, _add_round_results]  # AMP 消息链（REPORT/ASK/PROPOSE，None 哨兵重置）
    supervisor_decision: Optional[dict]
    instruction: Optional[str]
    proposed_action: Optional[dict]        # 待审批的动作（action_propose 输出；None 表示无动作）
    action_result: Optional[str]           # 动作执行 + 验证结果（action_execute 输出）
    execution_mode: Optional[str]          # 动作执行方式：auto（低风险自动）| approved（人工批准）| None（拒绝）
