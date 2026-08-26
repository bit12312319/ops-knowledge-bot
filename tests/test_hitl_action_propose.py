"""动作提案节点测试 —— 该不该动、路由、LLM 失败降级。"""
import asyncio

import pytest

import backend.factory
from backend.supervisor import route_after_action_propose, action_propose_node


class _Stub:
    def __init__(self, proposal):
        self._p = proposal

    def invoke(self, messages):
        return self._p


def _patch_llm(monkeypatch, proposal):
    class FakeLLM:
        def with_structured_output(self, schema, method=None):
            return _Stub(proposal)
    monkeypatch.setattr(backend.factory, "decision_llm", FakeLLM())


def _run(state):
    return asyncio.run(action_propose_node(state))


def test_has_action_true(monkeypatch):
    from backend.supervisor.models import ActionProposal, ProposedAction
    p = ActionProposal(has_action=True, action=ProposedAction(
        action_type="rollback_service", target_service="inventory-service",
        commit_id="b8c3e2f", description="回滚", risk_level="high"))
    _patch_llm(monkeypatch, p)
    out = _run({"final_answer": "根因是 commit abc1234", "user_query": "延迟高"})
    assert out["proposed_action"]["action_type"] == "rollback_service"


def test_has_action_false(monkeypatch):
    _patch_llm(monkeypatch, None)  # LLM 失败 → 走降级 has_action=False

    class FakeLLM:
        def with_structured_output(self, schema, method=None):
            raise RuntimeError("llm down")
    import backend.factory
    monkeypatch.setattr(backend.factory, "decision_llm", FakeLLM())

    out = _run({"final_answer": "你好", "user_query": "你是谁"})
    assert out["proposed_action"] is None


def test_llm_failure_degrades_to_no_action(monkeypatch):
    _patch_llm(monkeypatch, None)
    out = _run({"final_answer": "分析正常", "user_query": "看一下"})
    assert out["proposed_action"] is None


def test_route_has_action_goes_execute():
    assert route_after_action_propose({"proposed_action": {"action_type": "restart_service"}}) == "action_execute"


def test_route_no_action_goes_memory():
    assert route_after_action_propose({"proposed_action": None}) == "memory_extract"


def test_invalid_params_degrades_to_no_action(monkeypatch):
    from backend.supervisor.models import ActionProposal, ProposedAction
    p = ActionProposal(has_action=True, action=ProposedAction(
        action_type="rollback_service", target_service="inventory-service",
        description="缺 commit_id", risk_level="high"))  # 缺 commit_id → 无效提案
    _patch_llm(monkeypatch, p)
    out = _run({"final_answer": "根因是 commit abc1234", "user_query": "延迟高"})
    assert out["proposed_action"] is None


def test_risk_level_overridden_by_code(monkeypatch):
    """LLM 输出的 risk_level 一律被 ACTION_RISK 覆盖（确定性优先）。"""
    from backend.supervisor.models import ActionProposal, ProposedAction
    p = ActionProposal(has_action=True, action=ProposedAction(
        action_type="clear_cache", target_service="inventory-service",
        description="清缓存", risk_level="high"))  # LLM 胡说 high → 代码覆盖为 low
    _patch_llm(monkeypatch, p)
    out = _run({"final_answer": "缓存脏数据", "user_query": "支付数据不对"})
    assert out["proposed_action"]["risk_level"] == "low"
