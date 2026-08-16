"""Supervisor 行为层 —— 全部图节点 + 条件路由 + prompt 构建辅助。"""

import asyncio
import logging
from datetime import datetime, timezone
from langgraph.types import Send, interrupt  # Send: 并行扇出; interrupt: action_execute 冻结等审批
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage, AIMessage

from backend.config import settings
from backend.factory import worker_llm
from backend.prompts import (
    SUMMARY_PROMPT, SUPERVISOR_ROUTER_PROMPT, SIGNAL_EXTRACT_PROMPT, ACTION_PROPOSE_PROMPT,
)
from backend.supervisor.models import (
    SupervisorState, SupervisorDecision, WorkerAssignment, SignalExtraction,
    ActionProposal,
)
from backend.supervisor.service_registry import normalize_service_name
# 模块级导入便于测试 monkeypatch（TestTask 6 直接替换这三个函数验证批准/拒绝路径）
from backend.supervisor.action_executor import (
    execute_action, verify_recovery, generate_alternative,
)

logger = logging.getLogger(__name__)


# ============================================================================
# 汇总 Agent
# ============================================================================

async def summary_node(state: SupervisorState) -> dict:
    """综合所有 Worker 结果，生成最终诊断报告。"""
    llm = worker_llm

    agent_labels = {
        "metrics_result": ("metrics_agent", state.get("metrics_available", False)),
        "logs_result": ("logs_agent", state.get("logs_available", False)),
        "trace_result": ("trace_agent", state.get("trace_available", False)),
        "change_result": ("change_agent", state.get("change_available", False)),
        "history_result": ("history_agent", state.get("history_available", False)),
        "topology_result": ("topology_agent", state.get("topology_available", False)),
    }

    sections = []
    for key, (label, was_dispatched) in agent_labels.items():
        val = state.get(key)
        if not val:
            if was_dispatched:
                sections.append("### " + label + "\n[数据缺失 —— Agent 已分发但未返回结果]")
            else:
                sections.append("### " + label + "\n[未分发 —— 与此查询无关]")
        else:
            truncated = val[:2000] if len(val) > 2000 else val
            sections.append("### " + label + "\n" + truncated)

    # 注意：不做"全部 Worker 为空就返回数据不足"的早退。
    # 让 LLM 自己区分两种场景（SUMMARY_PROMPT 已有对应规则）：
    #  - 非运维问题（问候/你是谁）→ 按安全守则第 2 条说明职责范围
    #  - 真运维问题但数据源全挂 → 按末尾规则输出"诊断数据不足"
    # 早退会导致问候类问题也被回"诊断数据不足"，体验很差。
    user_query = state["user_query"]
    combined = "\n\n".join(sections)

    prompt = (
        "用户查询: " + user_query + "\n\n"
        "Agent 分析结果:\n\n" + combined + "\n\n"
        "请按照要求的格式综合生成最终诊断报告。"
        "务必具体，按名称引用各 Agent 的发现，并明确区分数据缺失与正常发现。"
    )
    context_block = build_context_block(state)
    if context_block:
        prompt += "\n\n## 对话上下文（本会话历史与跨会话回忆，回答时可引用）\n" + context_block

    response = llm.invoke([
        SystemMessage(content=SUMMARY_PROMPT),
        HumanMessage(content=prompt),
    ])

    return {"final_answer": response.content, "messages": [AIMessage(content=response.content)]}


# ============================================================================
# 双层记忆 —— memory_recall（读）/ memory_extract（写）+ 上下文块
# ============================================================================


def build_context_block(state: SupervisorState) -> str:
    """构建注入 router/summary prompt 的上下文块。

    组成：滚动摘要 + 最近 N 轮原文 + 跨会话回忆。prompt 有界：
    原文每条截断 2000 字，只取最近 CONTEXT_RAW_TURNS 轮。
    """
    parts = []

    summary = state.get("conversation_summary") or ""
    if summary:
        parts.append(f"## 本会话累计摘要\n{summary}")

    raw_turns = settings.CONTEXT_RAW_TURNS
    user_assistant_pairs = []
    for msg in reversed(state.get("messages", [])):
        if isinstance(msg, BaseMessage):
            role = "user" if isinstance(msg, HumanMessage) else (
                "assistant" if isinstance(msg, AIMessage) else "system"
            )
            content = str(msg.content or "")[:2000]
            user_assistant_pairs.append(f"{role}: {content}")
        if len(user_assistant_pairs) >= raw_turns * 2:
            break
    if user_assistant_pairs:
        recent = list(reversed(user_assistant_pairs))
        parts.append("## 最近对话\n" + "\n".join(recent))

    recalled = state.get("recalled_memories") or []
    if recalled:
        parts.append("## 历史回忆\n" + "\n".join(f"- {m}" for m in recalled))

    return "\n\n".join(parts) if parts else ""


#长期记忆
async def memory_recall_node(state: SupervisorState) -> dict:
    """读节点：提问前检索跨会话记忆（排除当前会话），命中则注入上下文。"""
    from backend.memory.recall import search_memories

    query = state.get("user_query", "")
    current_conversation_id = state.get("conversation_id", "")
    items = await asyncio.to_thread(
        search_memories,
        query,
        exclude_conversation_id=current_conversation_id or None,
    )
    if not items:
        return {"recalled_memories": []}
    recalled = [
        f"【历史回忆】{item['created_at']} 会话: {item['fact']}"
        for item in items
    ]
    # 人工纠正记忆置顶（Codex 评审补强）：高可信信号排最前，避免被相似度排序淹没
    recalled.sort(key=lambda s: "【人工纠正】" in s, reverse=True)
    logger.info("跨会话记忆命中 %d 条", len(recalled))
    return {"recalled_memories": recalled}

    # items
    # [
    #     {
    #         "conversation_id": "abc123",  # 这条记忆来自哪个会话
    #         "created_at": "2026-08-10",  # 什么时候产生的
    #         "fact": "order-service 因慢SQL导致连接池耗尽",  # 记忆的具体内容
    #         "sim": 0.8732  # 和当前问题的相似度（0~1，越大越相关）
    #     },
    # ]



async def memory_extract_node(state: SupervisorState) -> dict:
    """写节点：summary 之后抽取关键事实 + 更新累计摘要，写入 ChromaDB + SQLite。

    只读 final_answer、只写自己的存储，绝不 return final_answer。
    final_answer 为空（错误/降级路径）时跳过本轮。
    """
    from backend.memory.extract import extract_memory
    from backend.memory.store import async_add_message, async_upsert_conversation
    from backend.memory.recall import add_memory

    final_answer = state.get("final_answer") or ""
    action_result = state.get("action_result") or ""
    assistant_text = final_answer + ("\n\n" + action_result if action_result else "")
    user_query = state.get("user_query", "")
    conversation_id = state.get("conversation_id", "")
    if not final_answer or not conversation_id:
        return {}

    old_summary = state.get("conversation_summary") or ""
    result = await extract_memory(user_query, assistant_text, old_summary)
    if result is None:
        return {}

    key_facts = result["key_facts"]
    updated_summary = result["updated_summary"]
    round_data = [
        {"round": r.get("round", 0), "worker": r.get("worker", ""), "summary": r.get("summary", "")[:500]}
        for r in (state.get("round_results") or [])
    ]

    # 首轮生成标题（首句截断 20 字）
    title = None
    if not old_summary:
        title = (user_query[:20] + ("…" if len(user_query) > 20 else ""))

    for fact in key_facts:
        await asyncio.to_thread(add_memory, conversation_id, fact, datetime.now(timezone.utc).isoformat())
    await async_upsert_conversation(conversation_id, title=title, summary=updated_summary)
    await async_add_message(conversation_id, "user", user_query, round_data)
    await async_add_message(conversation_id, "assistant", assistant_text, round_data)

    logger.info("会话 %s 记忆抽取完成: %d 条事实, 摘要 %d 字", conversation_id, len(key_facts), len(updated_summary))
    return {"conversation_summary": updated_summary}

# ============================================================================
# HITL —— 动作提案节点（summary 之后，判断该不该弹审批）
# ============================================================================

async def action_propose_node(state: SupervisorState) -> dict:
    """读取最终诊断报告，判断是否包含可执行动作（回滚/重启）。

    输出 state["proposed_action"]：有动作 → dict；无动作/失败 → None（不弹审批）。
    失败降级：LLM 重试 2 次，仍失败 → has_action=False。
    """
    from backend.factory import decision_llm

    final_answer = state.get("final_answer") or ""
    user_query = state.get("user_query", "")
    prompt = ACTION_PROPOSE_PROMPT.format(user_query=user_query, final_answer=final_answer)

    proposal = None
    for attempt in range(3):
        try:
            structured_llm = decision_llm.with_structured_output(ActionProposal, method="function_calling")
            proposal = structured_llm.invoke(prompt)
            break
        except Exception as e:
            logger.warning("动作提案结构化输出第 %d 次失败: %s", attempt + 1, e)
            if attempt < 2:
                await asyncio.sleep(1.0 * (attempt + 1))

    if proposal is None or not getattr(proposal, "has_action", False):
        return {"proposed_action": None}
    action = getattr(proposal, "action", None)
    return {"proposed_action": action.model_dump() if action else None}


# ============================================================================
# HITL —— 动作执行节点（interrupt 冻结等人审批 + 续跑执行/拒绝）
# ============================================================================

async def action_execute_node(state: SupervisorState) -> dict:
    """冻结等待人工审批；续跑后批准 → 模拟执行 + 真实验证，拒绝 → 生成替代建议。"""
    action = state.get("proposed_action") or {}
    service = action.get("target_service", "?")
    action_type = action.get("action_type", "?")
    decision = interrupt({
        "action": action,
        "question": f"是否批准对 {service} 执行{action_type}？",
    })

    # decision = Command(resume=...) 传入的载荷，形如 {"decision": "approve"|"reject", "comment": "..."}
    if isinstance(decision, dict) and decision.get("decision") == "approve":
        result = await asyncio.to_thread(execute_action, action)
        verification = await verify_recovery(action)
        text = result + "\n\n" + verification
    else:
        # 拒绝 或 载荷非法（非 dict/缺 decision）→ 一律走拒绝路径，原因如实记录
        reason = decision.get("comment", "") if isinstance(decision, dict) else "审批载荷异常"
        alternative = await generate_alternative(reason, action, state.get("final_answer", ""))
        text = f"操作已拒绝（原因：{reason or '未说明'}）。\n\n替代建议：{alternative}"

    return {
        "action_result": text,
        "messages": [AIMessage(content=text)],
    }


def route_after_action_propose(state: SupervisorState) -> str:
    """动作提案后的条件路由：有动作 → 动作执行（interrupt 等人）；无 → 记忆抽取结束。"""
    return "action_execute" if state.get("proposed_action") else "memory_extract"

# ============================================================================
# Supervisor ReAct Router —— LLM 决策节点
# ============================================================================


def build_supervisor_prompt(
    user_query: str,
    round_history: list[dict],
    current_round: int,
    context_block: str = "",
    signal_context: str = "",
) -> str:
    """构建 Supervisor 决策 Prompt，含 Worker 目录 + 历史结果 + 已确认信号"""
    history_text = ""
    if round_history:
        items = []
        for entry in round_history:
            items.append(
                f"- [Round {entry['round']}] {entry['worker']}: "
                f"{entry['summary'][:300]}"
            )
        history_text = "## 已收集的结果\n" + "\n".join(items)
    else:
        history_text = "## 已收集的结果\n（暂无，这是第一轮）"

    prompt = SUPERVISOR_ROUTER_PROMPT.format(
        user_query=user_query,
        round=current_round,
        round_history=history_text,
    )
    if signal_context:
        prompt += "\n\n## 当前已确认线索（驱动下一轮查询，优先使用缩小范围）\n" + signal_context
    if context_block:
        prompt += "\n\n## 对话上下文（含会话摘要/最近对话/历史回忆，可参考，勿重复检索）\n" + context_block
    return prompt


# ============================================================================
# 规则兜底路由（防止 LLM 决策失败/误判导致真实运维问题"全部未分发"）
# ============================================================================

# 运维类问题关键词（命中任一即视为运维问题，Round 0 必须派发 Worker）
OPS_QUERY_KEYWORDS = (
    "cpu", "内存", "memory", "延迟", "latency", "慢", "卡", "超时", "timeout",
    "错误", "error", "异常", "exception", "报错", "崩溃", "crash", "oom",
    "日志", "log", "trace", "链路", "504", "500", "502", "503",
    "变更", "部署", "deploy", "提交", "commit", "拓扑", "依赖",
    "系统", "情况", "状态", "健康", "监控", "指标", "metric", "服务", "故障", "排查",
)

# Round 0 默认派发：metrics + logs + history（覆盖最常见的运维信息收集）
DEFAULT_ROUND0_WORKERS = [
    WorkerAssignment(worker_type="metrics", instruction="查询系统核心指标：CPU、内存、p99 延迟、错误率，找出异常高值或突刺。"),
    WorkerAssignment(worker_type="logs", instruction="查询近期日志中的 ERROR/异常/警告，提取高频错误堆栈。"),
    WorkerAssignment(worker_type="history", instruction="检索与本问题相关的历史事故案例作为参考。"),
]


def _fallback_decision(user_query: str, current_round: int, reason: str) -> SupervisorDecision:
    """规则兜底决策：运维类问题 Round 0 派发默认 Worker，其余走汇总。"""
    q = (user_query or "").lower()
    is_ops = any(kw in q for kw in OPS_QUERY_KEYWORDS)
    if current_round == 0 and is_ops:
        return SupervisorDecision(
            next_action="call_workers",
            workers=DEFAULT_ROUND0_WORKERS,
            reasoning=f"规则兜底：{reason}，按运维问题派发默认 Worker",
        )
    return SupervisorDecision(
        next_action="summarize",
        workers=[],
        reasoning=f"规则兜底：{reason}",
    )

async def supervisor_router_node(state: SupervisorState) -> dict:
    """Supervisor 决策节点 —— LLM 决定下一轮调哪些 Worker 或进入汇总。

    输出写入 state["supervisor_decision"] 和 state["round_results"]。

    稳健性（防止真实运维问题被"全部未分发"）：
    1. LLM 结构化输出偶发失败（限流/5xx/格式校验）→ 重试 2 次
    2. 重试仍失败 → 关键词规则兜底：运维类问题 Round 0 派发默认 Worker
    3. LLM 在 Round 0 无任何数据时误判为 summarize → 规则兜底改为派发
    """
    from backend.factory import decision_llm

    llm = decision_llm
    structured_llm = llm.with_structured_output(SupervisorDecision, method="function_calling")

    current_round = state.get("round", 0)
    user_query = state.get("user_query", "")
    # 本轮尚未派发任何 Worker 时，round_results 里只有上个查询的残留，不喂给 LLM
    has_work = any(state.get(k) for k in (
        "metrics_available", "logs_available", "trace_available",
        "change_available", "history_available", "topology_available",
    ))
    round_history = [] if not has_work else (state.get("round_results") or [])

    context_block = build_context_block(state)
    signal_parts = []
    if state.get("fault_service"):
        signal_parts.append(f"- 故障服务: {state['fault_service']}")
    if state.get("anomaly_time_range"):
        signal_parts.append(f"- 异常时间窗口: {state['anomaly_time_range']}")
    if state.get("change_time_window"):
        signal_parts.append(f"- 变更时间窗口: {state['change_time_window']}")
    signal_context = "\n".join(signal_parts)
    prompt = build_supervisor_prompt(user_query, list(round_history), current_round, context_block, signal_context)

    # 重试：结构化输出偶发失败（API 限流 / 5xx / 返回格式校验失败）
    decision: SupervisorDecision | None = None
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            decision = structured_llm.invoke(prompt)
            break
        except Exception as e:
            last_error = e
            logger.warning("Supervisor structured output 第 %d 次失败: %s", attempt + 1, e, exc_info=True)
            if attempt < 2:
                await asyncio.sleep(1.5 * (attempt + 1))

    # LLM 完全失败 → 规则兜底
    if decision is None:
        logger.error("Supervisor LLM 决策 3 次尝试全部失败(%s)，使用规则兜底", last_error)
        decision = _fallback_decision(user_query, current_round, f"LLM 决策失败 ({last_error})")

    # Round 0 守卫：本轮尚未派发任何 Worker 就要 summarize，且问题明显是运维类 → 规则兜底派发
    elif (
        decision.next_action == "summarize"
        and not has_work
        and any(kw in (user_query or "").lower() for kw in OPS_QUERY_KEYWORDS)
    ):
        logger.warning("本轮无任何 Worker 即 summarize，按规则兜底派发默认 Worker")
        decision = _fallback_decision(user_query, current_round, "LLM 在本轮无 Worker 数据时误判为汇总")

    logger.info(
        "Round %d 决策: %s, workers=%s",
        current_round, decision.next_action,
        [w.worker_type for w in decision.workers],
    )

    # 将本轮决策结果追加到 round_results（reducer 自动合并）
    new_summaries = [
        {"round": current_round, "worker": w.worker_type, "summary": w.instruction[:200]}
        for w in decision.workers
    ]

    return {
        "supervisor_decision": decision.model_dump(),
        "round_results": new_summaries,
        "round": current_round,
    }


# ============================================================================
# 信号提取节点 —— 激活跨 Agent 信号字段（fault_service / anomaly_time_range / change_time_window）
# ============================================================================

async def signal_extract_node(state: SupervisorState) -> dict:
    """信号提取节点 —— 从最近一轮 Worker 结果中提取跨 Agent 信号并写回 State。

    设计要点：
    1. 串行执行（Send 并行扇出收敛后才跑一次），写普通通道无并发冲突。
    2. 只填一次：字段已有值则不覆盖，允许后续轮次补填（如 Logs 事后发现服务名）。
    3. 提取失败静默降级，返回空 dict，不影响图继续执行。
    """
    # 已有信号全填满则无需提取，省一次 LLM 调用
    need_fault = not state.get("fault_service")
    need_window = not state.get("anomaly_time_range")
    need_change_window = not state.get("change_time_window")
    if not (need_fault or need_window or need_change_window):
        return {}

    round_results = state.get("round_results") or []
    if not round_results:
        return {}

    # 只取最近一轮的结果，避免旧轮次信息干扰当前提取
    latest_round = max((r.get("round", 0) for r in round_results), default=0)
    recent = [r for r in round_results if r.get("round", 0) == latest_round]
    if not recent:
        return {}

    summary_text = "\n".join(
        f"[{r.get('worker', '?')}] {r.get('summary', '')}" for r in recent
    )

    from backend.factory import decision_llm

    try:
        structured_llm = decision_llm.with_structured_output(
            SignalExtraction, method="function_calling"
        )
        extraction = structured_llm.invoke([
            SystemMessage(content=SIGNAL_EXTRACT_PROMPT),
            HumanMessage(content=summary_text),
        ])
    except Exception as e:
        logger.warning("信号提取失败（忽略，链路继续）: %s", e)
        return {}

    update: dict = {}
    if need_fault and extraction.fault_service:
        # 信号校验屏障：写回 State 前过已知服务注册表，防 LLM 幻觉服务名污染排查链。
        # 命中 → 归一化为规范名写回；未命中 → 降级为空字段（原始线索仍在 round_results 不丢）。
        normalized = normalize_service_name(extraction.fault_service)
        if normalized:
            update["fault_service"] = normalized
        else:
            logger.info("信号提取: 服务名 %r 未命中注册表，降级为空字段", extraction.fault_service)
    if need_window and extraction.anomaly_time_range:
        update["anomaly_time_range"] = extraction.anomaly_time_range
    if need_change_window and extraction.change_time_window:
        update["change_time_window"] = extraction.change_time_window

    if update:
        logger.info("信号提取: %s", update)
    return update


# ============================================================================
# 条件路由 —— route_after_decision（合并条件边）
# ============================================================================

def route_after_decision(state: SupervisorState) -> str | list[Send]:
    """Supervisor 决策后的路由 —— 合并条件边。

    返回 "summary" → 单目标路由到汇总节点。
    返回 list[Send] → LangGraph 并行扇出到 N 个 worker_executor 副本。

    LangGraph 自动识别返回值类型：str 走单目标，list[Send] 走并行扇出。
    """
    decision = state.get("supervisor_decision", {})

    # 兜底：无决策时强制汇总
    if not decision:
        logger.warning("supervisor_decision 为空，强制汇总")
        return "summary"

    next_action = decision.get("next_action", "summarize")

    # 最多 3 轮（Round 0/1/2）：round 由 worker_executor 在每轮结束后递增，
    # 到达第 3 轮后强制汇总（修复：原先 round 不递增导致上限永不触发、无限循环）
    if state.get("round", 0) >= 3:
        logger.info("已达最大轮数，强制汇总")
        return "summary"

    if next_action == "summarize":
        return "summary"

    # next_action == "call_workers" → 构建 Send 列表
    workers = decision.get("workers", [])
    if not workers:
        logger.warning("call_workers 但 workers 列表为空，降级汇总")
        return "summary"

    from backend.agents import WORKER_REGISTRY

    sends = []
    current_round = state.get("round", 0)
    for w in workers:
        wtype = w["worker_type"]
        # 未知 Worker 类型：派发前过滤，垃圾拦在派发之前（执行层兜底保留为第二道防线）
        if wtype not in WORKER_REGISTRY:
            logger.warning("决策含未知 Worker 类型 %s，派发前过滤", wtype)
            continue
        # 拓扑强依赖故障服务：未确认服务名时跳过，避免无效查询（硬门槛，非 LLM 自觉）
        if wtype == "topology" and not state.get("fault_service"):
            logger.info("fault_service 为空，跳过 topology 查询")
            continue
        sends.append(Send("worker_executor", {
            "worker_type": wtype,
            "instruction": w["instruction"],
            # 带上当前轮次：前端用 (worker_type, round) 唯一定位 Worker 卡片，
            # 否则跨轮同名 Worker（如 Round1/Round2 都有 metrics）会匹配到错误的卡片
            "round": current_round,
        }))

    # 过滤后无 Worker 可派发 → 降级汇总（避免空扇出）
    if not sends:
        logger.warning("过滤后无 Worker 可派发，降级汇总")
        return "summary"

    logger.info("Round %d: 扇出 %d 个 Worker -> %s",
                state.get("round", 0), len(sends),
                [s.arg["worker_type"] for s in sends])
    return sends


# ============================================================================
# Worker Executor 节点（统一 Worker 执行，由 Send 并行分发）
# ============================================================================

async def worker_executor_node(state: SupervisorState) -> dict:
    """统一 Worker 执行节点 —— LangGraph Send 为每个 Worker 创建一个实例。

    从 state 读取 worker_type 和 instruction，调用对应 Agent。
    """
    from backend.agents import WORKER_REGISTRY
    from backend.agents.base import BaseAgent

    worker_type = state.get("worker_type", "")
    instruction = state.get("instruction", state.get("user_query", ""))
    current_round = state.get("round", 0)

    result_key = f"{worker_type}_result"
    avail_key = f"{worker_type}_available"

    agent: BaseAgent | None = WORKER_REGISTRY.get(worker_type)
    if agent is None:
        logger.error(f"未知 Worker 类型: {worker_type}")
        return {result_key: f"[未知 Worker 类型: {worker_type}]", avail_key: False}

    # HistoryAgent 支持 round 参数，其他 Agent 忽略
    try:
        result = await agent.run(instruction, round=current_round)
    except TypeError:
        # Agent doesn't accept round parameter — call without it
        result = await agent.run(instruction)

    analysis = result.get("analysis", "") if isinstance(result, dict) else str(result)
    logger.info("[Round %d][%s] 完成, %d 字符", current_round, agent.name, len(analysis))
    return {
        result_key: analysis,
        avail_key: True,
        # 轮次推进 + 把本轮实际结果写回 round_results：
        # 否则 round 永远停留在 0，route_after_decision 的轮数上限永不触发 → 无限循环；
        # 且 router 只能看到"指令"看不到"结果"，无法收敛、反复派发同样的宽泛查询。
        "round": current_round + 1,
        "round_results": [{"round": current_round, "worker": worker_type, "summary": analysis[:300]}],
    }
