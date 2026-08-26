"""HITL 动作辅助 —— 提案校验 + 高危工具调用 + 恢复验证 + 拒绝替代建议。

- validate_action_params: 提案参数确定性校验（防 LLM 缺参幻觉）
- call_dangerous_tool: 批准/自动执行后调用注册表里的高危写工具（走统一工具链，call_log 留痕）
- verify_recovery: 执行后重查真实观测数据（只读工具，绝不经手写工具）
- generate_alternative: 拒绝路径，带拒绝原因让 LLM 生成替代建议
"""

import asyncio
import json
import logging

from backend.prompts import ACTION_REJECT_PROMPT
from backend.tools.deployment_tool import ACTION_RISK, load_deployment_state

logger = logging.getLogger(__name__)


def validate_action_params(action: dict) -> bool:
    """校验提案动作参数是否齐全：action_type 合法 + 必填参数在。

    返回 False 的提案视为无效（不弹审批、不执行）。风险分级见 ACTION_RISK。
    """
    action_type = action.get("action_type", "")
    target = action.get("target_service", "")
    if action_type not in ACTION_RISK or not target:
        return False
    if action_type == "scale_service":
        return isinstance(action.get("replicas"), int) and action.get("replicas") >= 1
    if action_type == "rollback_service":
        return bool(action.get("commit_id"))
    return True


async def call_dangerous_tool(action: dict) -> str:
    """调用注册表里的高危写工具，返回 BaseTool._run 序列化后的文本（含 call_log 留痕）。"""
    from backend.tools.registry import registry
    tool = registry.get(action["action_type"])
    if action["action_type"] == "scale_service":
        return await tool(service=action["target_service"], replicas=action["replicas"])
    if action["action_type"] == "rollback_service":
        return await tool(service=action["target_service"], commit_id=action["commit_id"])
    return await tool(service=action["target_service"])


def execute_action(action: dict) -> str:
    """兼容垫片：执行逻辑已迁入注册表危险工具，供 nodes.action_execute_node 过渡期使用。

    nodes 目前仍是 `asyncio.to_thread(execute_action, action)` 同步调用，
    在 Task 7 迁移 nodes 到 validate/call_dangerous_tool 后删除本函数。
    此处仅做同步桥接，保证动作真实经注册表工具链执行（部署状态写盘/调用留痕一致）。
    """
    try:
        return asyncio.run(call_dangerous_tool(action))
    except KeyError:
        return f"[执行失败] 未知动作类型 {action.get('action_type')}。"


async def verify_recovery(action: dict) -> str:
    """执行后验证：读回部署状态 + 重查真实观测数据，如实呈现。

    只依赖只读查询（loki_tool.query_error_logs），绝不调用任何 dangerous 工具。
    """
    service = action.get("target_service", "")
    state = load_deployment_state()
    svc = state.get(service, {})
    lines = [
        "## 恢复验证",
        f"- 部署状态（模拟环境）: {service} 当前版本 {svc.get('current_commit', '未知')}，健康状态 {svc.get('status', '未知')}",
    ]
    try:
        from backend.tools.loki_tool import query_error_logs
        result = await query_error_logs(service, limit=20)
        count = _count_loki_entries(result)
        lines.append(f"- Loki 错误日志（真实数据，查询窗口 24h）: 匹配 {count} 条")
    except Exception as e:
        logger.warning("恢复验证查询 Loki 失败（如实记录）: %s", e)
        lines.append(f"- Loki 查询失败（如实记录，不影响结论）: {e}")
    return "\n".join(lines)


def _count_loki_entries(result: dict) -> int:
    """统计 Loki query_range 响应中匹配的日志条目数。"""
    if not isinstance(result, dict):
        return 0
    data = result.get("data")
    if not isinstance(data, dict):
        return 0
    streams = data.get("result")
    if not isinstance(streams, list):
        return 0
    total = 0
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        values = stream.get("values")
        if isinstance(values, list):
            total += len(values)
    return total


async def generate_alternative(reason: str, action: dict, final_answer: str = "") -> str:
    """拒绝路径：带拒绝原因 + 诊断报告让 LLM 生成替代建议。"""
    from backend.factory import worker_llm
    from langchain_core.messages import HumanMessage, SystemMessage
    prompt = ACTION_REJECT_PROMPT.format(
        action=json.dumps(action, ensure_ascii=False),
        reason=reason,
        final_answer=final_answer,
    )
    try:
        resp = worker_llm.invoke([SystemMessage(content=prompt), HumanMessage(content=reason)])
        return str(resp.content or "建议由人工跟进处理。").strip()
    except Exception as e:
        logger.warning("生成替代建议失败（降级文案）: %s", e)
        return "建议由人工跟进处理（自动生成替代方案失败）。"
