"""Supervisor 路由 / 轮次逻辑测试 —— 防止 ReAct 无限循环回归"""

from langgraph.types import Send

from backend.supervisor import route_after_decision, worker_executor_node


def _decision(next_action: str, workers: list) -> dict:
    return {
        "round": 0,
        "supervisor_decision": {"next_action": next_action, "workers": workers},
    }


def test_round_limit_forces_summary():
    """round >= 3 时即便决策 call_workers 也必须强制汇总（防无限循环）"""
    state = _decision("call_workers", [{"worker_type": "metrics", "instruction": "x"}])
    state["round"] = 3
    assert route_after_decision(state) == "summary"


def test_below_limit_dispatches_workers():
    """round < 3 时按决策扇出 Worker"""
    state = _decision("call_workers", [{"worker_type": "metrics", "instruction": "x"}])
    state["round"] = 1
    result = route_after_decision(state)
    assert isinstance(result, list) and len(result) == 1
    assert isinstance(result[0], Send)
    assert result[0].arg["worker_type"] == "metrics"


def test_summarize_decision_routes_to_summary():
    state = _decision("summarize", [])
    state["round"] = 1
    assert route_after_decision(state) == "summary"


def test_empty_workers_degrades_to_summary():
    state = _decision("call_workers", [])
    state["round"] = 1
    assert route_after_decision(state) == "summary"


def test_unknown_worker_filtered_out():
    """未知 Worker 类型在派发前被过滤（垃圾拦在派发之前，执行层兜底保留为第二道防线）。

    对应面试/简历点：LLM 拼错的幻影 Worker（log_woker）不进 Send 列表，
    避免把它发到执行层才发现是未知类型。
    """
    state = _decision("call_workers", [
        {"worker_type": "metrics", "instruction": "x"},
        {"worker_type": "log_woker", "instruction": "x"},  # LLM 拼错的幻影 Worker
    ])
    state["round"] = 1
    result = route_after_decision(state)
    assert isinstance(result, list) and len(result) == 1
    assert result[0].arg["worker_type"] == "metrics"


def test_all_unknown_workers_degrade_to_summary():
    """决策全派未知 Worker → 过滤后无可用 Worker，降级汇总（流程不中断）。"""
    state = _decision("call_workers", [
        {"worker_type": "log_woker", "instruction": "x"},
        {"worker_type": "metrics_agen", "instruction": "x"},
    ])
    state["round"] = 1
    assert route_after_decision(state) == "summary"


def test_worker_executor_increments_round_and_records_result(monkeypatch):
    """Worker 完成后必须推进 round 并把结果写回 round_results（否则 router 看不到结果、无法收敛）"""
    import asyncio

    from backend.agents import WORKER_REGISTRY

    class FakeAgent:
        name = "fake_agent"

        async def run(self, instruction, round=None):
            return {"analysis": "fake result 123", "status": "success"}

    monkeypatch.setitem(WORKER_REGISTRY, "fake", FakeAgent())
    state = {"worker_type": "fake", "instruction": "do something", "round": 0}
    result = asyncio.run(worker_executor_node(state))

    assert result["round"] == 1, "round 必须递增，否则轮数上限永不触发"
    assert result["round_results"] == [{"round": 0, "worker": "fake", "summary": "fake result 123"}]
    assert result["fake_result"] == "fake result 123"
