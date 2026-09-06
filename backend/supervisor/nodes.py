"""Supervisor 行为层 —— 全部图节点 + 条件路由 + prompt 构建辅助。"""

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from langgraph.types import Send, interrupt  # Send: 并行扇出; interrupt: action_execute 冻结等审批
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage, AIMessage

from backend.config import settings
from backend.factory import worker_llm
from backend.memory.extract import estimate_tokens
from backend.prompts import (
    SUMMARY_PROMPT, SUPERVISOR_ROUTER_PROMPT, SIGNAL_EXTRACT_PROMPT, ACTION_PROPOSE_PROMPT,
)
from backend.supervisor.models import (
    SupervisorState, SupervisorDecision, WorkerAssignment, SignalExtraction,
    ActionProposal,
)
from backend.supervisor.service_registry import normalize_service_name, is_valid_time_range
from backend.supervisor.task_planner import build_task_plan
# 模块级导入便于测试 monkeypatch（批准/拒绝/自动执行路径直接替换这些函数）
from backend.tools.deployment_tool import ACTION_RISK
from backend.supervisor.action_executor import (
    validate_action_params, call_dangerous_tool, verify_recovery, generate_alternative,
)

logger = logging.getLogger(__name__)


# ============================================================================
# 汇总 Agent
# ============================================================================

async def summary_node(state: SupervisorState) -> dict:
    """综合所有 Worker 结果，生成最终诊断报告。

    LLM 调用兜底：组装后的 prompt 精确计数，超限缩小每段截断重建；LLM 异常降级不炸链路。
    """
    llm = worker_llm

    agent_labels = {
        "metrics_result": ("metrics_agent", state.get("metrics_available", False)),
        "logs_result": ("logs_agent", state.get("logs_available", False)),
        "trace_result": ("trace_agent", state.get("trace_available", False)),
        "change_result": ("change_agent", state.get("change_available", False)),
        "history_result": ("history_agent", state.get("history_available", False)),
        "topology_result": ("topology_agent", state.get("topology_available", False)),
        "alert_result": ("alert_agent", state.get("alert_available", False)),
    }

    # 注意：不做"全部 Worker 为空就返回数据不足"的早退。
    # 让 LLM 自己区分两种场景（SUMMARY_PROMPT 已有对应规则）：
    #  - 非运维问题（问候/你是谁）→ 按安全守则第 2 条说明职责范围
    #  - 真运维问题但数据源全挂 → 按末尾规则输出"诊断数据不足"
    # 早退会导致问候类问题也被回"诊断数据不足"，体验很差。
    user_query = state["user_query"]
    context_block = build_context_block(state)

    def build_prompt(section_cap: int) -> str:
        sections = []
        for key, (label, was_dispatched) in agent_labels.items():
            val = state.get(key)
            if not val:
                if was_dispatched:
                    sections.append("### " + label + "\n[数据缺失 —— Agent 已分发但未返回结果]")
                else:
                    sections.append("### " + label + "\n[未分发 —— 与此查询无关]")
            else:
                sections.append("### " + label + "\n" + val[:section_cap])
        combined = "\n\n".join(sections)
        prompt = (
            "用户查询: " + user_query + "\n\n"
            "Agent 分析结果:\n\n" + combined + "\n\n"
            "请按照要求的格式综合生成最终诊断报告。"
            "务必具体，按名称引用各 Agent 的发现，并明确区分数据缺失与正常发现。"
        )
        if context_block:
            prompt += "\n\n## 对话上下文（本会话历史与跨会话回忆，回答时可引用）\n" + context_block
        return prompt

    # 兜底防线：组装后精确计数，超限缩小每段截断长度直到放得下（下限 200 字符/段）
    section_cap = 2000
    prompt = build_prompt(section_cap)
    while estimate_tokens(prompt) > settings.MAX_CONTEXT_TOKENS and section_cap > 200:
        section_cap //= 2
        prompt = build_prompt(section_cap)

    try:
        response = llm.invoke([
            SystemMessage(content=SUMMARY_PROMPT),
            HumanMessage(content=prompt),
        ])
    except Exception as e:
        logger.warning("summary LLM 调用失败（降级，不炸链路）: %s", e)
        fallback = "诊断过程出错：汇总 LLM 调用失败，请稍后重试。可查看右侧各 Worker 的执行结果。"
        return {"final_answer": fallback, "messages": [AIMessage(content=fallback)]}

    return {"final_answer": response.content, "messages": [AIMessage(content=response.content)]}


# ============================================================================
# 双层记忆 —— memory_recall（读）/ memory_extract（写）+ 上下文块
# ============================================================================


def _serialize_history(messages) -> list[str]:
    """把 LangChain 消息序列化成 'role: content' 列表（chronological，每条截断 1000 字符）。"""
    lines = []
    for msg in messages or []:
        if not isinstance(msg, BaseMessage):
            continue
        role = "user" if isinstance(msg, HumanMessage) else (
            "assistant" if isinstance(msg, AIMessage) else "system"
        )
        lines.append(f"{role}: {str(msg.content or '')[:1000]}")
    return lines


def build_context_block(state: SupervisorState) -> str:
    """构建注入 router/summary prompt 的上下文块。

    动态压缩：按 messages 的 token 估算自适应展示方式。
    - 未超阈值：展示全部对话原文（不截断、零信息损失、不触发压缩）
    - 超阈值：展示滚动摘要 + 最近 CONTEXT_RAW_TURNS 轮（prompt 有界）
    另含跨会话回忆。
    """
    parts = []

    summary = state.get("conversation_summary") or ""
    all_lines = _serialize_history(state.get("messages", []))

    over_threshold = estimate_tokens("\n".join(all_lines)) > settings.CONTEXT_TOKEN_THRESHOLD

    if summary:
        parts.append(f"## 本会话累计摘要\n{summary}")

    if over_threshold:
        recent = all_lines[-settings.CONTEXT_RAW_TURNS * 2:]
        if recent:
            parts.append("## 最近对话\n" + "\n".join(recent))
    else:
        if all_lines:
            parts.append("## 对话原文\n" + "\n".join(all_lines))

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
    """写节点：summary 之后抽取关键事实；对话超阈值时才做全量压缩摘要。

    只读 final_answer、只写自己的存储，绝不 return final_answer。
    final_answer 为空（错误/降级路径）时跳过本轮。
    短对话只提事实、不压缩（省 LLM 开销、保留原文）；长对话才触发压缩。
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

    # token 估算决定是否需要压缩（对话接近窗口上限才触发）
    history_text = "\n".join(_serialize_history(state.get("messages", [])))
    need_summary = estimate_tokens(history_text) > settings.CONTEXT_TOKEN_THRESHOLD

    result = await extract_memory(
        user_query,
        assistant_text,
        state.get("conversation_summary") or "",
        need_summary=need_summary,
        history_text=history_text if need_summary else "",
    )
    if result is None:
        return {}

    key_facts = result["key_facts"]
    updated_summary = result.get("updated_summary")  # 仅压缩模式下非 None
    round_data = [
        {"round": r.get("round", 0), "worker": r.get("worker", ""), "summary": r.get("summary", "")[:500]}
        for r in (state.get("round_results") or [])
    ]

    # 首轮生成标题（首句截断 20 字）。用 messages 长度判断首轮：
    # 首轮此时为 [Human, AI] 共 2 条；未压缩时 old_summary 恒空，不能再用它判首轮（否则标题每轮重写）
    is_first_turn = len(state.get("messages", []) or []) <= 2
    title = (user_query[:20] + ("…" if len(user_query) > 20 else "")) if is_first_turn else None

    for fact in key_facts:
        await asyncio.to_thread(add_memory, conversation_id, fact, datetime.now(timezone.utc).isoformat())
    # summary 仅在压缩时更新；未压缩时保持 SQLite 原值（防御：即使 extract 返回了摘要也不写）
    summary_to_write = updated_summary if need_summary else None
    await async_upsert_conversation(conversation_id, title=title, summary=summary_to_write)
    await async_add_message(conversation_id, "user", user_query, round_data)
    await async_add_message(conversation_id, "assistant", assistant_text, round_data)

    logger.info(
        "会话 %s 记忆抽取完成: %d 条事实%s",
        conversation_id, len(key_facts),
        f"，摘要 {len(updated_summary)} 字（触发压缩）" if need_summary else "（未压缩，保留原文）",
    )
    # 仅压缩时更新 conversation_summary；未压缩则保留 checkpoint 原值
    return {"conversation_summary": updated_summary} if need_summary else {}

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
    if action is None:
        return {"proposed_action": None}
    d = action.model_dump()
    # 确定性校验：action_type 合法 + 必填参数齐全，否则视为无动作（防 LLM 幻觉/缺参）
    if d["action_type"] not in ACTION_RISK or not validate_action_params(d):
        logger.warning("动作提案无效，视为无动作: %s", d)
        return {"proposed_action": None}
    d["risk_level"] = ACTION_RISK[d["action_type"]]  # 风险确定性覆盖，不靠 LLM
    # HITL 硬化：审批载荷附 dry-run 字段级预演 + 拓扑爆炸半径（均只读，失败不阻塞提案）
    try:
        from backend.tools.deployment_tool import dry_run_action
        d["dry_run"] = dry_run_action(d)
        from backend.tools.graph_store import analyze_impact
        d["blast_radius"] = analyze_impact(d["target_service"])
    except Exception as e:  # noqa: BLE001 - 预览增强失败不应让整个提案挂掉
        logger.warning("审批预览增强失败（不阻塞提案）: %s", e)
    return {"proposed_action": d}


# ============================================================================
# HITL —— 动作执行节点（interrupt 冻结等人审批 + 续跑执行/拒绝）
# ============================================================================

async def action_execute_node(state: SupervisorState) -> dict:
    """按 risk 分流执行：low 自动执行；medium/high 冻结等人批；批准/拒绝后执行或重规划。"""
    action = state.get("proposed_action") or {}
    service = action.get("target_service", "?")
    action_type = action.get("action_type", "?")
    risk = ACTION_RISK.get(action_type, "high")  # 已过校验，未知类型不可能到这里；默认 high 保险

    if risk == "low":
        # 低风险自动执行：不 interrupt，直接调工具 + 验证（execution_mode=auto）
        result = await call_dangerous_tool(action)
        verification = await verify_recovery(action)
        text = f"[自动执行（低风险）] {result}\n\n{verification}"
        return {"action_result": text, "messages": [AIMessage(content=text)], "execution_mode": "auto"}

    decision = interrupt({
        "action": action,
        "question": f"是否批准对 {service} 执行{action_type}？（风险等级：{risk}）",
    })

    # decision = Command(resume=...) 传入的载荷，形如 {"decision": "approve"|"reject", "comment": "..."}
    if isinstance(decision, dict) and decision.get("decision") == "approve":
        result = await call_dangerous_tool(action)
        verification = await verify_recovery(action)
        text = result + "\n\n" + verification
        return {"action_result": text, "messages": [AIMessage(content=text)], "execution_mode": "approved"}
    else:
        # 拒绝 或 载荷非法（非 dict/缺 decision）→ 一律走拒绝路径，原因如实记录
        reason = decision.get("comment", "") if isinstance(decision, dict) else "审批载荷异常"
        alternative = await generate_alternative(reason, action, state.get("final_answer", ""))
        text = f"操作已拒绝（原因：{reason or '未说明'}）。\n\n替代建议：{alternative}"
        return {"action_result": text, "messages": [AIMessage(content=text)]}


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
    amp_context: str = "",
) -> str:
    """构建 Supervisor 决策 Prompt，含 Worker 目录 + 历史结果 + 已确认信号 + 未决 AMP 请求"""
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
    if amp_context:
        # AMP 闭环：Worker 的 ASK（请求裁决）与 PROPOSE（下一步建议）注入决策，
        # Supervisor 据此直接回答或派更窄的查询 —— 双层通信在本项目的落点
        prompt += "\n\n## 待裁决的 Worker 请求（ASK / PROPOSE，需给出决策）\n" + amp_context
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


async def _fallback_decision(user_query: str, current_round: int, reason: str) -> SupervisorDecision:
    """规则兜底决策：运维类问题 Round 0 派发默认 Worker，其余走汇总。

    软兜底：Round 0 关键词未命中时（可能是纯口语化运维问题，如"这系统又抽风了"），
    用 Qwen 快模型改写后重判——改写后命中关键词则按运维问题派发；
    改写失败/改写后仍未命中则保持原判断（summarize），不阻塞、不引入行为变化。
    """
    q = (user_query or "").lower()
    is_ops = any(kw in q for kw in OPS_QUERY_KEYWORDS)
    if current_round == 0 and is_ops:
        return SupervisorDecision(
            next_action="call_workers",
            workers=DEFAULT_ROUND0_WORKERS,
            reasoning=f"规则兜底：{reason}，按运维问题派发默认 Worker",
        )
    # 软兜底：Round 0 关键词未命中 → 快模型改写口语 → 重判关键词（命中才派发）
    if current_round == 0:
        rewritten = await _rewrite_query_for_fallback(user_query or "")
        if rewritten and any(kw in rewritten.lower() for kw in OPS_QUERY_KEYWORDS):
            logger.info("改写软兜底命中: %r → %r", (user_query or "")[:60], rewritten[:100])
            return SupervisorDecision(
                next_action="call_workers",
                workers=DEFAULT_ROUND0_WORKERS,
                reasoning=f"规则+改写软兜底：{reason}，口语化问题改写后按运维问题派发",
            )
    return SupervisorDecision(
        next_action="summarize",
        workers=[],
        reasoning=f"规则兜底：{reason}",
    )


async def _rewrite_query_for_fallback(query: str) -> str:
    """用 Qwen 快模型把口语化运维问题改写为规范表述，供关键词重判。

    任何异常/超时返回原 query —— 重判结果与原判断一致（关键词未命中仍走 summarize），
    绝不因改写引入行为变化或崩溃（改写是增强不是替换）。
    """
    try:
        from backend.factory import rewrite_llm
        from backend.prompts import FALLBACK_REWRITE_PROMPT
        from langchain_core.messages import SystemMessage, HumanMessage

        response = await rewrite_llm.ainvoke([
            SystemMessage(content=FALLBACK_REWRITE_PROMPT),
            HumanMessage(content=query),
        ])
        rewritten = (response.content or "").strip()
        return rewritten if rewritten else query
    except Exception as e:
        logger.warning("改写软兜底失败（保持原判断）: %s", e)
        return query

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
        "alert_available",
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

    # AMP 闭环：从 protocol_messages 提取未决的 ASK / PROPOSE，注入决策 prompt。
    # 这些是 Worker 显式的"求助 / 提方案"，Supervisor 需要在下一轮决策中直接回答
    # 或派更窄的查询去补证据 —— 双层通信的关键一环。
    amp_parts = []
    for msg in (state.get("protocol_messages") or []):
        if not isinstance(msg, dict):
            continue
        mtype = msg.get("type")
        if mtype == "ASK":
            amp_parts.append(f"- [Round {msg.get('round', '?')}][{msg.get('source', '?')}] 求助: {msg.get('payload', {}).get('question', '')[:200]}")
        elif mtype == "PROPOSE":
            amp_parts.append(f"- [Round {msg.get('round', '?')}][{msg.get('source', '?')}] 建议: {msg.get('payload', {}).get('suggestion', '')[:200]}")
    amp_context = "\n".join(amp_parts)

    prompt = build_supervisor_prompt(
        user_query, list(round_history), current_round, context_block,
        signal_context, amp_context,
    )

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
        decision = await _fallback_decision(user_query, current_round, f"LLM 决策失败 ({last_error})")

    # Round 0 守卫：本轮尚未派发任何 Worker 就要 summarize，且问题明显是运维类 → 规则兜底派发
    elif (
        decision.next_action == "summarize"
        and not has_work
        and any(kw in (user_query or "").lower() for kw in OPS_QUERY_KEYWORDS)
    ):
        logger.warning("本轮无任何 Worker 即 summarize，按规则兜底派发默认 Worker")
        decision = await _fallback_decision(user_query, current_round, "LLM 在本轮无 Worker 数据时误判为汇总")

    # 宁多勿省（面试/工程要点）：真实运维排查最少跑满 3 轮（round 0/1/2 都必须派发）。
    # 已派发 Worker 后 LLM 提前 summarize，本质是"线索不足想收工"——宁可多花 token 深挖，
    # 也不能因省 token 漏掉根因。round >= 3 才允许汇总（route_after_decision 的轮数上限兜底）。
    elif (
        decision.next_action == "summarize"
        and has_work
        and current_round < 3
    ):
        logger.warning("第 %d 轮即 summarize，宁多勿省强制再派一轮", current_round)
        # _fallback_decision 只对 Round 0 返回 call_workers，这里直接构造强制派发决策。
        # history 有 max_round=0 限制，round>0 时会被路由跳过，实际派 metrics+logs 深挖。
        decision = SupervisorDecision(
            next_action="call_workers",
            workers=DEFAULT_ROUND0_WORKERS,
            reasoning=f"宁多勿省：LLM 第 {current_round} 轮过早汇总，强制继续排查（最少跑满 3 轮）",
        )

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

    # 排查任务 DAG：把本轮决策的 Worker 计划写成显式任务条目（pending/skipped + 依赖 + 原因）。
    # 仅 call_workers 才写计划；summarize 决策由 route 直接走汇总，不留 stale pending。
    # LLM 管"派谁查什么"，规则管"能不能查"——依赖不满足的 Worker 确定性标 skipped。
    plan_entries: list = []
    degraded_from_plan: list = []
    if decision.next_action == "call_workers":
        plan_entries = build_task_plan(
            [w.model_dump() for w in decision.workers], state, current_round,
        )
        # round>=3 时 route 会强制汇总，本轮计划的 pending 任务永远不会执行——
        # 直接标 skipped，避免 DAG 出现"标了 pending 却永不执行"的僵尸任务。
        if current_round >= 3:
            for entry in plan_entries:
                if entry["status"] == "pending":
                    entry["status"] = "skipped"
                    entry["skipped_reason"] = "已达最大轮次（round>=3），强制汇总，不再派发"
        # 依赖跳过（真实降级）进 degraded_workers；未知类型是 LLM 拼错，透明展示但不算降级
        degraded_from_plan = [
            e["worker_type"] for e in plan_entries
            if e["status"] == "skipped" and e["degraded"]
        ]

    ret = {
        "supervisor_decision": decision.model_dump(),
        "round_results": new_summaries,
        "round": current_round,
    }
    if plan_entries:
        ret["task_dag"] = plan_entries
    if degraded_from_plan:
        ret["degraded_workers"] = degraded_from_plan
    return ret


# ============================================================================
# 信号提取节点 —— 激活跨 Agent 信号字段（fault_service / anomaly_time_range / change_time_window）
# ============================================================================

def _is_tool_error_summary(summary: str) -> bool:
    """判断 Worker 结果摘要是否为工具失败/降级错误（不应进入 AMP 证据链）。

    两类：
      - JSON 错误：{"error": "...", "tool": "...", "error_type": "..."}
      - Agent 兜底错误：[xxx 执行失败: ...]
    """
    s = summary.strip()
    if not s:
        return True  # 空结果不是有效证据
    if s.startswith("{"):
        return '"error"' in s and '"tool"' in s
    if s.startswith("["):
        return "执行失败" in s or "未知 Worker" in s
    return False


async def signal_extract_node(state: SupervisorState) -> dict:
    """信号提取 + AMP 协议格式化节点 —— 从最近一轮 Worker 结果提取信号并生成消息。

    设计要点：
    1. 串行执行（Send 并行扇出收敛后才跑一次），写普通通道无并发冲突。
    2. 信号只填一次：字段已有值则不覆盖，允许后续轮次补填（如 Logs 事后发现服务名）。
    3. 提取失败静默降级，不影响图继续执行。
    4. AMP：确定性生成 REPORT 消息（每个 Worker 一条，references 关联该 Worker 的工具 call_id）；
       LLM 顺带提取 ASK / PROPOSE 生成对应消息；消息过双重校验后写回 State.protocol_messages。
       —— 信号填满不再提前 return：信号字段可跳过，但消息生成每轮都要执行。
    """
    from backend.amp.models import AgentMessage, MessageType, validate_message
    from backend.amp.call_log import call_log
    from backend.agents import WORKER_REGISTRY
    from backend.supervisor.service_registry import (
        register_message, is_reference_valid,
    )

    round_results = state.get("round_results") or []
    if not round_results:
        return {}

    # 只取最近一轮的结果，避免旧轮次信息干扰当前提取
    latest_round = max((r.get("round", 0) for r in round_results), default=0)
    recent = [r for r in round_results if r.get("round", 0) == latest_round]
    if not recent:
        return {}

    # 信号字段仍可补填（need_* 为 True 才调 LLM 提取信号；全满则跳过信号字段但不跳过消息）
    need_fault = not state.get("fault_service")
    need_window = not state.get("anomaly_time_range")
    need_change_window = not state.get("change_time_window")
    need_llm = need_fault or need_window or need_change_window

    summary_text = "\n".join(
        f"[{r.get('worker', '?')}] {r.get('summary', '')}" for r in recent
    )

    update: dict = {}
    extraction = None
    if need_llm:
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
            extraction = None

        if extraction is not None:
            if need_fault and extraction.fault_service:
                # 信号校验屏障：写回 State 前过已知服务注册表，防 LLM 幻觉服务名污染排查链。
                # 命中 → 归一化为规范名写回；未命中 → 降级为空字段（原始线索仍在 round_results 不丢）。
                normalized = normalize_service_name(extraction.fault_service)
                if normalized:
                    update["fault_service"] = normalized
                else:
                    logger.info("信号提取: 服务名 %r 未命中注册表，降级为空字段", extraction.fault_service)
            if need_window and extraction.anomaly_time_range:
                if is_valid_time_range(extraction.anomaly_time_range):
                    update["anomaly_time_range"] = extraction.anomaly_time_range
                else:
                    logger.info("信号提取: 时间窗口 %r 格式不合法，降级为空字段", extraction.anomaly_time_range)
            if need_change_window and extraction.change_time_window:
                if is_valid_time_range(extraction.change_time_window):
                    update["change_time_window"] = extraction.change_time_window
                else:
                    logger.info("信号提取: 变更时间窗口 %r 格式不合法，降级为空字段", extraction.change_time_window)

    # ── AMP 协议格式化 ──────────────────────────────────────────────
    known_sources = set(WORKER_REGISTRY.keys())
    messages: list[dict] = []

    # 1. 确定性生成 REPORT：每个 Worker 每条，references 关联该 Worker 的工具 call_id。
    # 去重：round_results 里同一 Worker 同轮可能有 2 个条目（router 的 instruction + worker 的 analysis），
    # 用 {worker: entry} 后到覆盖先到 —— worker_executor 的分析在 router 指令之后，保留实际结果。
    report_by_worker: dict[str, dict] = {}
    for r in recent:
        report_by_worker[r.get("worker", "")] = r

    for worker, r in report_by_worker.items():
        summary = (r.get("summary") or "").strip()
        # 跳过工具失败/错误 JSON：不把降级错误当证据（summary 节点仍能从 state 原始结果看到数据缺失）
        if _is_tool_error_summary(summary):
            logger.info("AMP REPORT 跳过（工具失败，不污染证据链）: %s", worker)
            continue
        call_ids = call_log.get_by_worker_round(worker, latest_round)
        try:
            msg = AgentMessage(
                msg_id=uuid.uuid4().hex[:12],
                type=MessageType.REPORT,
                source=worker,
                round=latest_round,
                payload={"summary": summary[:1000]},
                references=call_ids,
            )
        except Exception as e:
            logger.warning("REPORT 消息构造失败（丢弃）: %s", e)
            continue
        if validate_message(msg, known_sources, is_reference_valid):
            register_message(msg.msg_id)
            messages.append(msg.model_dump())
            logger.info("AMP REPORT: %s round=%d refs=%d", msg.source, msg.round, len(msg.references))
        else:
            logger.info("AMP REPORT 校验失败，丢弃: source=%r", worker)

    # 2. LLM 顺带提取 ASK / PROPOSE
    # source 取被引用的 REPORT 的 source（提出疑问/建议的那个 Worker），
    # 保证 source ∈ WORKER_REGISTRY（校验屏障要求），而不是 signal_extract 节点本身。
    if extraction is not None:
        ref_source = messages[-1]["source"] if messages else ""
        if extraction.ask:
            try:
                ask_msg = AgentMessage(
                    msg_id=uuid.uuid4().hex[:12],
                    type=MessageType.ASK,
                    source=ref_source,
                    round=latest_round,
                    payload={"question": extraction.ask[:500]},
                    references=[m["msg_id"] for m in messages[-1:]] if messages else [],
                )
                if validate_message(ask_msg, known_sources, is_reference_valid):
                    register_message(ask_msg.msg_id)
                    messages.append(ask_msg.model_dump())
                    logger.info("AMP ASK (%s): %s", ref_source, extraction.ask[:60])
            except Exception as e:
                logger.warning("ASK 消息构造失败（忽略）: %s", e)
        if extraction.propose:
            try:
                prop_msg = AgentMessage(
                    msg_id=uuid.uuid4().hex[:12],
                    type=MessageType.PROPOSE,
                    source=ref_source,
                    round=latest_round,
                    payload={"suggestion": extraction.propose[:500]},
                    references=[m["msg_id"] for m in messages[-1:]] if messages else [],
                )
                if validate_message(prop_msg, known_sources, is_reference_valid):
                    register_message(prop_msg.msg_id)
                    messages.append(prop_msg.model_dump())
                    logger.info("AMP PROPOSE (%s): %s", ref_source, extraction.propose[:60])
            except Exception as e:
                logger.warning("PROPOSE 消息构造失败（忽略）: %s", e)

    if messages:
        update["protocol_messages"] = messages

    if update:
        logger.info("信号提取 + AMP: %s", {k: v for k, v in update.items() if k != "protocol_messages"})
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

    # LLM 结构化决策可能含重复 Worker（幻觉/输出重复）——同一轮重复派发会让两个
    # 同类型 worker_executor 并行写同一个 result 通道（metrics_result 等是普通通道，
    # 每步只收一个值），LangGraph 抛 InvalidUpdateError 炸掉整条流。
    # 确定性去重（保序、保首个），与未知 Worker 过滤同为"垃圾拦在派发之前"。
    seen: set[str] = set()
    deduped = []
    for w in workers:
        wtype = w.get("worker_type", "")
        if wtype in seen:
            logger.warning("本轮重复派发 %s，已去重（保首个）", wtype)
            continue
        seen.add(wtype)
        deduped.append(w)
    if len(deduped) != len(workers):
        workers = deduped

    # 排查任务 DAG：计划驱动派发。build_task_plan 把每个 Worker 的依赖检查（blockedBy）
    # 收敛为确定性 can_start —— 只派 pending；skipped（未知类型/依赖不满足）拦在派发前。
    # 执行层 worker_executor 保留未知类型的第二道防线（兜底返回降级结果）。
    sends = []
    current_round = state.get("round", 0)
    for entry, w in zip(build_task_plan(workers, state, current_round), workers):
        if entry["status"] == "skipped":
            logger.info("任务 %s 跳过: %s", entry["task_id"], entry["skipped_reason"])
            continue
        sends.append(Send("worker_executor", {
            "worker_type": entry["worker_type"],
            "instruction": w.get("instruction", ""),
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
        return {
            result_key: f"[未知 Worker 类型: {worker_type}]",
            avail_key: False,
            # 任务 DAG：未知类型在执行层兜底标 failed（第二道防线）+ 降级通道
            "task_dag": [{"task_id": f"{worker_type}:{current_round}", "status": "failed"}],
            "degraded_workers": [worker_type],
        }

    # call_id 全链路：注入当前 (worker, round) 上下文，BaseTool._run 据此把 call_id
    # 关联到正确的 Worker/轮次（工具层不知道自己在哪个 Worker，由编排层注入）
    from backend.amp.call_log import set_context
    set_context(worker_type, current_round)

    # HistoryAgent 支持 round 参数，其他 Agent 忽略
    try:
        result = await agent.run(instruction, round=current_round)
    except TypeError:
        # Agent doesn't accept round parameter — call without it
        result = await agent.run(instruction)

    analysis = result.get("analysis", "") if isinstance(result, dict) else str(result)
    status = "completed" if isinstance(result, dict) and result.get("status") == "success" else "failed"
    ret = {
        result_key: analysis,
        avail_key: True,
        # 轮次推进 + 把本轮实际结果写回 round_results：
        # 否则 round 永远停留在 0，route_after_decision 的轮数上限永不触发 → 无限循环；
        # 且 router 只能看到"指令"看不到"结果"，无法收敛、反复派发同样的宽泛查询。
        "round": current_round + 1,
        "round_results": [{"round": current_round, "worker": worker_type, "summary": analysis[:300]}],
        # 任务 DAG：执行完成后标记该任务（deep-merge reducer 保留 router 写的 depends_on）
        "task_dag": [{"task_id": f"{worker_type}:{current_round}", "status": status}],
    }
    if status == "failed":
        ret["degraded_workers"] = [worker_type]
    logger.info("[Round %d][%s] 完成, %d 字符", current_round, agent.name, len(analysis))
    return ret
