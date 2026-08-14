"""HITL 模拟执行器 —— 模拟部署状态 + 回滚/重启执行 + 恢复验证 + 拒绝替代建议。

边界（诚实标注）：
- 只改 backend/data/deployment_state.json（模拟部署环境），绝不触碰真实 Docker/系统。
- 验证重查真实观测数据（Loki），结果如实呈现，禁止编造"已恢复"。
"""

import json
import logging
import threading
from datetime import datetime, timezone

from backend.config import settings
from backend.prompts import ACTION_REJECT_PROMPT

logger = logging.getLogger(__name__)

_state_lock = threading.Lock()


def load_deployment_state() -> dict:
    """读取模拟部署状态 JSON；不存在或解析失败返回空 dict（如实降级）。"""
    try:
        with open(settings.DEPLOYMENT_STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except (json.JSONDecodeError, OSError) as e:
        logger.error("读取部署状态失败: %s", e)
        return {}


def save_deployment_state(state: dict) -> None:
    """写回模拟部署状态 JSON（线程锁防并发写坏）。"""
    with _state_lock:
        with open(settings.DEPLOYMENT_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)


def execute_action(action: dict) -> str:
    """执行模拟动作（同步，文件 IO），返回可读结果文本。

    rollback: current_commit ← previous_commit，status ← healthy
    restart:  刷新 deployed_at，status ← healthy
    """
    service = action.get("target_service", "")
    action_type = action.get("action_type", "")
    state = load_deployment_state()
    svc = state.get(service)
    if svc is None:
        return f"[执行失败] 部署状态中不存在服务 {service}，无法执行。"
    if action_type == "rollback":
        old = svc.get("current_commit")
        target = svc.get("previous_commit")
        svc["current_commit"] = target
        svc["status"] = "healthy"
        save_deployment_state(state)
        return f"[模拟执行] 已对 {service} 执行回滚：{old} → {target}，状态 {svc.get('status')}。"
    if action_type == "restart":
        svc["deployed_at"] = datetime.now(timezone.utc).isoformat()
        svc["status"] = "healthy"
        save_deployment_state(state)
        return f"[模拟执行] 已对 {service} 执行重启，部署时间刷新，状态 {svc.get('status')}。"
    return f"[执行失败] 未知动作类型 {action_type}。"


async def verify_recovery(action: dict) -> str:
    """执行后验证：读回部署状态 + 重查真实观测数据，如实呈现。"""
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
    """统计 Loki query_range 响应中匹配的日志条目数。

    真实工具 query_error_logs 返回的是 Loki 原生响应
    {"data": {"result": [{"stream": ..., "values": [[ts, line], ...]}, ...]}}，
    故逐 stream 累加 values 长度；缺失/畸形结构一律按 0 处理，不抛异常。
    """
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
