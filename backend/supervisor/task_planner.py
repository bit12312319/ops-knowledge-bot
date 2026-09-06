"""任务计划器 —— 声明式依赖表 + 确定性 can_start（排查任务 DAG 化的核心）。

现有"拓扑硬门槛"（route_after_decision 里 wtype=='topology' 且无 fault_service 则跳过）
其实是 blockedBy 依赖检查的特例 —— 这里把它泛化为声明式依赖表：
  - LLM 每轮决定"派谁、查什么"（开放性判断）；
  - 规则只决定"这个任务现在能不能开始、为什么不能"（确定性边界）。
依赖不满足的 Worker 显式标 skipped 并带原因，写回 State.task_dag 供前端展示，
同时进入 degraded_workers 降级通道（依赖跳过 → 真实降级；未知类型 → 透明展示但不算降级）。

单一事实来源：build_task_plan 同时被 supervisor_router_node（写计划）
和 route_after_decision（过滤 Send）调用，杜绝两处逻辑分叉。
"""

from backend.supervisor.service_registry import normalize_service_name, is_valid_time_range

# 声明式依赖表：key = worker_type，value = 依赖的信号字段列表。
# 语义：任一依赖信号"缺失或非法"→ 跳过该 Worker 并记 skipped_reason。
# 行为对齐现状：当前只有 topology 有硬依赖（需 fault_service）；
# 未来扩展只改这张表（如 change 需先确认时间窗 → 加 "change": ["anomaly_time_range"]），
# 信号名需与 models.py 的 State 信号字段一致。
WORKER_DEPENDENCIES: dict[str, list[str]] = {
    "topology": ["fault_service"],
}


def _signal_satisfied(signal: str, state: dict) -> bool:
    """单个信号"非空且合法"判定。复用 service_registry 的校验屏障。

    - fault_service      → normalize_service_name(...) 非 None（防幻觉服务名污染排查链）
    - anomaly_time_range → is_valid_time_range(...)（HH:MM-HH:MM 格式）
    - change_time_window → is_valid_time_range(...)
    未来新信号在此加 elif 分支（与 WORKER_DEPENDENCIES 表同步扩展）。
    未知信号名保守视为不满足，避免静默放行。
    """
    raw = state.get(signal)
    if signal == "fault_service":
        return normalize_service_name(raw) is not None
    if signal in ("anomaly_time_range", "change_time_window"):
        return is_valid_time_range(raw)
    return False


def check_worker_dependencies(worker_type: str, state: dict) -> tuple[bool, str]:
    """确定性依赖检查。返回 (can_start, reason)；
    can_start=False 时 reason 为跳过原因（供 task_dag 与 degraded_workers 记录）。
    """
    deps = WORKER_DEPENDENCIES.get(worker_type, [])
    for dep in deps:
        if not _signal_satisfied(dep, state):
            return False, f"依赖信号未确认: {dep}"
    return True, ""


def build_task_plan(workers: list[dict], state: dict, current_round: int) -> list[dict]:
    """把本轮的 Worker 决策转成 TaskEntry 列表（status 仅 pending | skipped）。

    每条目：{task_id, worker_type, round, status, depends_on, skipped_reason, degraded}
      - 未知 Worker 类型（不在 WORKER_REGISTRY）→ skipped，degraded=False
        （LLM 拼错的幻影 Worker，透明展示但不进降级通道）
      - 依赖不满足 → skipped，degraded=True（真实降级，进 degraded_workers）
      - 其余 → pending，degraded=False

    task_id 用 f"{worker_type}:{current_round}"：同一 Worker 跨轮同名但轮次不同，
    唯一可对账（与前端 (name, round) 双重匹配、SSE worker_start/done 叠加一致）。
    """
    from backend.agents import WORKER_REGISTRY  # 函数内导入，防循环导入（同 nodes.py）

    entries = []
    for w in workers:
        wtype = w.get("worker_type", "")
        entry = {
            "task_id": f"{wtype}:{current_round}",
            "worker_type": wtype,
            "round": current_round,
            "status": "pending",
            "depends_on": WORKER_DEPENDENCIES.get(wtype, []),
            "skipped_reason": "",
            "degraded": False,
        }
        if wtype not in WORKER_REGISTRY:
            entry["status"] = "skipped"
            entry["skipped_reason"] = "未知 Worker 类型"
        else:
            ok, reason = check_worker_dependencies(wtype, state)
            if not ok:
                entry["status"] = "skipped"
                entry["skipped_reason"] = reason
                entry["degraded"] = True
        entries.append(entry)
    return entries
