"""排查任务 DAG 化测试 —— 声明式依赖表 + 确定性 can_start + task_dag reducer。

覆盖：
1. check_worker_dependencies 的确定性判定（复用 service_registry 校验屏障）
2. build_task_plan 的计划构建（pending/skipped + 依赖 + 跳过原因 + degraded 标记）
3. route_after_decision 计划驱动派发（行为回归：未知类型/依赖不满足都不派发）
4. _upsert_task_dag reducer（深合并保留计划字段、None 重置、并行多条目）
5. worker_executor_node 写 completed/failed + degraded
"""

import asyncio

from langgraph.types import Send

from backend.supervisor import route_after_decision, worker_executor_node
from backend.supervisor.models import _upsert_task_dag
from backend.supervisor.task_planner import (
    build_task_plan, check_worker_dependencies,
)


def _decision(next_action: str, workers: list) -> dict:
    return {
        "round": 1,
        "supervisor_decision": {"next_action": next_action, "workers": workers},
    }


# ---------------------------------------------------------------------------
# check_worker_dependencies —— 确定性依赖检查
# ---------------------------------------------------------------------------

def test_topology_requires_fault_service():
    """topology 依赖 fault_service：无服务名 → 不可启动"""
    ok, reason = check_worker_dependencies("topology", {"fault_service": None})
    assert not ok and "fault_service" in reason


def test_topology_with_service_can_start():
    """有合法服务名（能过 normalize）→ 可启动"""
    ok, _ = check_worker_dependencies("topology", {"fault_service": "inventory-service"})
    assert ok


def test_topology_with_hallucinated_service_blocked():
    """幻觉服务名（不在注册表）过不了 normalize → 不可启动（防污染排查链）"""
    ok, _ = check_worker_dependencies("topology", {"fault_service": "不存在的服务XYZ"})
    assert not ok


def test_worker_without_deps_always_can_start():
    """无依赖表的 Worker（metrics 等）永远可启动"""
    assert check_worker_dependencies("metrics", {}) == (True, "")


# ---------------------------------------------------------------------------
# build_task_plan —— 计划构建
# ---------------------------------------------------------------------------

def test_plan_marks_dependency_skip_as_degraded():
    plan = build_task_plan([{"worker_type": "topology", "instruction": "x"}], {"fault_service": None}, 0)
    entry = plan[0]
    assert entry["status"] == "skipped"
    assert entry["degraded"] is True
    assert entry["depends_on"] == ["fault_service"]
    assert "fault_service" in entry["skipped_reason"]
    assert entry["task_id"] == "topology:0"


def test_plan_pending_when_dependency_satisfied():
    plan = build_task_plan([{"worker_type": "topology", "instruction": "x"}], {"fault_service": "inventory-service"}, 2)
    entry = plan[0]
    assert entry["status"] == "pending"
    assert entry["degraded"] is False
    assert entry["task_id"] == "topology:2"


def test_plan_unknown_type_skipped_but_not_degraded():
    """未知 Worker 类型透明展示（skipped），但不进降级通道（degraded=False）"""
    plan = build_task_plan([{"worker_type": "log_woker", "instruction": "x"}], {"fault_service": "inventory-service"}, 0)
    assert plan[0]["status"] == "skipped"
    assert plan[0]["degraded"] is False
    assert plan[0]["skipped_reason"] == "未知 Worker 类型"


def test_plan_mixed_pending_and_skipped():
    plan = build_task_plan([
        {"worker_type": "metrics", "instruction": "cpu"},
        {"worker_type": "topology", "instruction": "topo"},
    ], {"fault_service": None}, 1)
    assert plan[0]["status"] == "pending"
    assert plan[1]["status"] == "skipped"


# ---------------------------------------------------------------------------
# route_after_decision —— 计划驱动派发（行为回归）
# ---------------------------------------------------------------------------

def test_route_skips_topology_without_service_and_degrades_to_summary():
    """旧硬门槛行为保持：只派 topology 且无 fault_service → 降级汇总"""
    state = _decision("call_workers", [{"worker_type": "topology", "instruction": "topo"}])
    assert route_after_decision(state) == "summary"


def test_route_dispatches_topology_when_service_confirmed():
    """服务已确认 → topology 正常派发（告警预填服务名后可直接查拓扑）"""
    state = _decision("call_workers", [{"worker_type": "topology", "instruction": "topo"}])
    state["fault_service"] = "inventory-service"
    result = route_after_decision(state)
    assert isinstance(result, list) and len(result) == 1
    assert result[0].arg["worker_type"] == "topology"


def test_route_unknown_type_still_filtered():
    """未知类型行为回归：仍被过滤，只派合法 Worker"""
    state = _decision("call_workers", [
        {"worker_type": "metrics", "instruction": "x"},
        {"worker_type": "log_woker", "instruction": "x"},
    ])
    result = route_after_decision(state)
    assert isinstance(result, list) and len(result) == 1
    assert result[0].arg["worker_type"] == "metrics"
    assert isinstance(result[0], Send)


# ---------------------------------------------------------------------------
# _upsert_task_dag reducer —— 深合并 / 重置 / 并行多条目
# ---------------------------------------------------------------------------

def test_reducer_deep_merge_preserves_plan_fields():
    """worker_executor 只写 {task_id, status}，深合并保留 router 的 depends_on"""
    plan_entry = {
        "task_id": "topology:0", "worker_type": "topology", "round": 0,
        "status": "pending", "depends_on": ["fault_service"],
        "skipped_reason": "", "degraded": False,
    }
    dag = _upsert_task_dag(None, [plan_entry])
    dag = _upsert_task_dag(dag, [{"task_id": "topology:0", "status": "completed"}])
    assert dag[0]["status"] == "completed"
    assert dag[0]["depends_on"] == ["fault_service"]
    assert dag[0]["worker_type"] == "topology"


def test_reducer_none_resets():
    """新查询开始传 None → 清空（同 degraded_workers 重置模式）"""
    dag = _upsert_task_dag(None, [{"task_id": "topology:0", "status": "pending"}])
    assert _upsert_task_dag(dag, None) == []


def test_reducer_merges_multiple_parallel_entries():
    """并行副本（多个 Worker 同轮）→ union，各自状态独立"""
    dag = _upsert_task_dag(None, [
        {"task_id": "metrics:0", "status": "pending"},
        {"task_id": "logs:0", "status": "pending"},
    ])
    dag = _upsert_task_dag(dag, [
        {"task_id": "metrics:0", "status": "completed"},
        {"task_id": "logs:0", "status": "failed"},
    ])
    by_id = {t["task_id"]: t["status"] for t in dag}
    assert by_id == {"metrics:0": "completed", "logs:0": "failed"}


# ---------------------------------------------------------------------------
# worker_executor_node —— 写 completed/failed + degraded
# ---------------------------------------------------------------------------

def test_worker_executor_marks_completed(monkeypatch):
    from backend.agents import WORKER_REGISTRY

    class FakeAgent:
        name = "fake_agent"

        async def run(self, instruction, round=None):
            return {"analysis": "ok", "status": "success"}

    monkeypatch.setitem(WORKER_REGISTRY, "fake", FakeAgent())
    result = asyncio.run(worker_executor_node({"worker_type": "fake", "instruction": "x", "round": 0}))
    assert result["task_dag"] == [{"task_id": "fake:0", "status": "completed"}]
    assert "degraded_workers" not in result


def test_worker_executor_marks_failed_and_degraded(monkeypatch):
    from backend.agents import WORKER_REGISTRY

    class FakeAgent:
        name = "fake_agent"

        async def run(self, instruction, round=None):
            return {"analysis": "boom", "status": "error"}

    monkeypatch.setitem(WORKER_REGISTRY, "fake", FakeAgent())
    result = asyncio.run(worker_executor_node({"worker_type": "fake", "instruction": "x", "round": 0}))
    assert result["task_dag"] == [{"task_id": "fake:0", "status": "failed"}]
    assert result["degraded_workers"] == ["fake"]


def test_worker_executor_unknown_type_failed_and_degraded(monkeypatch):
    """执行层第二道防线：未知类型兜底标 failed + degraded"""
    result = asyncio.run(worker_executor_node({"worker_type": "ghost", "instruction": "x", "round": 0}))
    assert result["task_dag"] == [{"task_id": "ghost:0", "status": "failed"}]
    assert result["degraded_workers"] == ["ghost"]
    assert result["ghost_result"].startswith("[未知 Worker 类型")
