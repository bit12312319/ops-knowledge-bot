"""Supervisor 路由 / 轮次逻辑测试 —— 防止 ReAct 无限循环回归"""

import asyncio

from langgraph.types import Send

from backend.supervisor import route_after_decision, worker_executor_node, supervisor_router_node
from backend.supervisor.models import SupervisorDecision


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


def test_duplicate_worker_dispatched_only_once():
    """同一轮 LLM 重复派发同一 Worker → 只保留一个 Send。

    回归用例：两个同类型 worker_executor 并行写同一 result 通道（metrics_result
    是普通通道，每步只收一个值）会抛 InvalidUpdateError 炸掉整条流。
    对应 main.py SSE 层"诊断过程出错"。
    """
    state = _decision("call_workers", [
        {"worker_type": "metrics", "instruction": "查询指标"},
        {"worker_type": "change", "instruction": "查变更"},
        {"worker_type": "metrics", "instruction": "再查一次指标"},  # LLM 结构化输出重复
    ])
    state["round"] = 1
    result = route_after_decision(state)
    assert isinstance(result, list) and len(result) == 2
    types = [s.arg["worker_type"] for s in result]
    assert types == ["metrics", "change"], "重复 Worker 必须只保留一个 Send"


def test_router_forces_minimum_3_rounds(monkeypatch):
    """宁多勿省：已派发 Worker 后 LLM 在第 1/2 轮提前 summarize → 强制改为派发。

    真实运维宁可多花 token 深挖，也不能因省 token 漏掉根因。最少跑满 3 轮（round 0/1/2 都派发）。
    """
    import backend.factory

    class Stub:
        def invoke(self, prompt):
            return SupervisorDecision(next_action="summarize", workers=[], reasoning="测试: 想收工")

    class FakeLLM:
        def with_structured_output(self, schema, method=None):
            return Stub()

    monkeypatch.setattr(backend.factory, "decision_llm", FakeLLM())

    state = {
        "user_query": "排查支付慢",
        "round": 1,
        "round_results": [{"round": 0, "worker": "metrics", "summary": "CPU 高"}],
        "metrics_available": True,  # has_work=True：本轮已派发过 Worker
        "messages": [],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
        "recalled_memories": None,
        "conversation_summary": None,
        "conversation_id": "test",
        "protocol_messages": None,
    }
    ret = asyncio.run(supervisor_router_node(state))
    assert ret["supervisor_decision"]["next_action"] == "call_workers", \
        "round<3 且已派发 Worker 时，LLM 想汇总必须被强制改为派发（宁多勿省）"
    assert ret["supervisor_decision"]["workers"], "强制派发必须有 Worker"


def test_router_allows_summary_at_round_3(monkeypatch):
    """round>=3 时允许汇总（宁多勿省只约束前 3 轮，不拖长无意义的排查）。"""
    import backend.factory

    class Stub:
        def invoke(self, prompt):
            return SupervisorDecision(next_action="summarize", workers=[], reasoning="测试: 已跑满")

    class FakeLLM:
        def with_structured_output(self, schema, method=None):
            return Stub()

    monkeypatch.setattr(backend.factory, "decision_llm", FakeLLM())

    state = {
        "user_query": "排查支付慢",
        "round": 3,
        "round_results": [{"round": 2, "worker": "metrics", "summary": "CPU 高"}],
        "metrics_available": True,
        "messages": [],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
        "recalled_memories": None,
        "conversation_summary": None,
        "conversation_id": "test",
        "protocol_messages": None,
    }
    ret = asyncio.run(supervisor_router_node(state))
    assert ret["supervisor_decision"]["next_action"] == "summarize", \
        "round>=3 时允许正常汇总"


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
