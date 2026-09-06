"""高危写工具 —— 模拟部署状态（deployment_state.json）的写操作 + dry-run 只读预演。

边界（诚实标注）：
- 只改 backend/data/deployment_state.json（模拟部署环境），绝不触碰真实 Docker/系统。
- 真实环境只需替换各工具内部实现为 Docker/CI 接口，签名不变。
- 验证重查真实观测（verify_recovery 在 supervisor 层），工具本身只写模拟状态。
- dry_run_action 是"审批前的字段级预演"：纯读 + 内存 diff，绝不写盘。
  用测试保证"预演预测的变更 == 真执行落盘的变更"（防预演与真实两套逻辑漂移）。
"""

import json
import logging
import threading
from datetime import datetime, timezone

from backend.config import settings
from backend.tools.base import tool_action

logger = logging.getLogger(__name__)

_state_lock = threading.Lock()

# 动作类型（即工具名）→ 风险等级。风险是工具的性质，确定性映射，不靠 LLM 判断。
ACTION_RISK = {
    "clear_cache": "low",
    "scale_service": "medium",
    "restart_service": "medium",
    "rollback_service": "high",
}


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
    """写回模拟部署状态 JSON（线程锁防并发写坏）。

    并发说明：写当前在事件循环上同步执行——call_dangerous_tool 直接 await 写工具，
    不再走 asyncio.to_thread（工作线程）。threading.Lock 保留作防御性串行化，
    以备未来迁移回工作线程（asyncio.to_thread）时仍正确；asyncio.Lock 只锁协程、
    锁不住线程，届时不可用。跨进程文件锁留给多 worker 部署（不在本项目范围）。
    """
    with _state_lock:
        with open(settings.DEPLOYMENT_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)


@tool_action(
    name="clear_cache",
    dangerous=True,
    tool_type="local_file",
    description="清空指定服务的缓存（低风险，模拟环境只记录 cache_cleared_at）",
)
async def _clear_cache(service: str) -> str:
    state = load_deployment_state()
    if service not in state:
        return f"[执行失败] 部署状态中不存在服务 {service}，无法执行。"
    state[service]["cache_cleared_at"] = datetime.now(timezone.utc).isoformat()
    save_deployment_state(state)
    return f"[模拟执行] 已清空 {service} 缓存，cache_cleared_at 已刷新。"


@tool_action(
    name="scale_service",
    dangerous=True,
    tool_type="local_file",
    description="调整指定服务的副本数（扩缩容，replicas 必须为正整数）",
)
async def _scale_service(service: str, replicas: int) -> str:
    # type() is int（而非 isinstance）：bool 是 int 子类（True==1），
    # 防御执行层把 true 静默当 1 副本扩缩容。
    if type(replicas) is not int or replicas < 1:
        return f"[执行失败] replicas 必须为正整数，收到 {replicas}。"
    state = load_deployment_state()
    if service not in state:
        return f"[执行失败] 部署状态中不存在服务 {service}，无法执行。"
    state[service]["replicas"] = replicas
    state[service]["status"] = "healthy"
    save_deployment_state(state)
    return f"[模拟执行] 已调整 {service} 副本数为 {replicas}，状态 healthy。"


@tool_action(
    name="restart_service",
    dangerous=True,
    tool_type="local_file",
    description="重启指定服务（模拟环境刷新 deployed_at 并置 healthy）",
)
async def _restart_service(service: str) -> str:
    state = load_deployment_state()
    if service not in state:
        return f"[执行失败] 部署状态中不存在服务 {service}，无法执行。"
    state[service]["deployed_at"] = datetime.now(timezone.utc).isoformat()
    state[service]["status"] = "healthy"
    save_deployment_state(state)
    return f"[模拟执行] 已重启 {service}，部署时间刷新，状态 healthy。"


@tool_action(
    name="rollback_service",
    dangerous=True,
    tool_type="local_file",
    description="回滚指定服务到 commit_id（模拟环境只认 previous_commit，commit_id 必须与其一致）",
)
async def _rollback_service(service: str, commit_id: str) -> str:
    state = load_deployment_state()
    if service not in state:
        return f"[执行失败] 部署状态中不存在服务 {service}，无法执行。"
    if commit_id != state[service].get("previous_commit"):
        return (f"[执行失败] commit_id {commit_id} 与该服务上一版本 "
                f"{state[service].get('previous_commit')} 不符，拒绝回滚。")
    old = state[service].get("current_commit")
    state[service]["current_commit"] = commit_id
    state[service]["status"] = "healthy"
    save_deployment_state(state)
    return f"[模拟执行] 已对 {service} 执行回滚：{old} → {commit_id}，状态 healthy。"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def dry_run_action(action: dict) -> dict:
    """审批前的字段级预演（只读，绝不写盘）。

    在内存里按各动作的字段语义算出"若批准将发生哪些变更"（[{service,field,old,new}]），
    供审批/前端在工程师点批准前查看。校验失败返回 ok=False + error（fail-fast，不等执行才报）。

    Returns: {"ok": bool, "error": str, "changes": list[dict]}
    """
    atype = action.get("action_type", "")
    svc = action.get("target_service", "")
    if atype not in ACTION_RISK or not svc:
        return {"ok": False, "error": "动作类型或目标服务缺失", "changes": []}

    state = load_deployment_state()
    if svc not in state:
        return {"ok": False, "error": f"部署状态中不存在服务 {svc}，无法执行。", "changes": []}

    if atype == "rollback_service":
        commit_id = action.get("commit_id", "")
        if commit_id != state[svc].get("previous_commit"):
            return {"ok": False, "error": f"commit_id {commit_id} 与该服务上一版本不符，拒绝回滚。", "changes": []}
        changes = [
            {"service": svc, "field": "current_commit",
             "old": state[svc].get("current_commit"), "new": commit_id},
            {"service": svc, "field": "status", "old": state[svc].get("status"), "new": "healthy"},
        ]
    elif atype == "restart_service":
        changes = [
            {"service": svc, "field": "deployed_at", "old": state[svc].get("deployed_at"), "new": _now_iso()},
            {"service": svc, "field": "status", "old": state[svc].get("status"), "new": "healthy"},
        ]
    elif atype == "scale_service":
        replicas = action.get("replicas")
        if type(replicas) is not int or replicas < 1:
            return {"ok": False, "error": "replicas 必须为正整数。", "changes": []}
        changes = [
            {"service": svc, "field": "replicas", "old": state[svc].get("replicas"), "new": replicas},
            {"service": svc, "field": "status", "old": state[svc].get("status"), "new": "healthy"},
        ]
    elif atype == "clear_cache":
        changes = [
            {"service": svc, "field": "cache_cleared_at", "old": state[svc].get("cache_cleared_at"), "new": _now_iso()},
        ]
    else:
        return {"ok": False, "error": "未知动作类型。", "changes": []}

    return {"ok": True, "error": "", "changes": changes}
