"""AMP 闭环测试 —— Supervisor 决策 prompt 注入未决 ASK/PROPOSE。

对应面试/简历点：双层通信闭环 —— Worker 的 ASK（请求裁决）与 PROPOSE（下一步建议）
生成后，Supervisor 下一轮决策能看到并裁决，而非"消息生成后没人消费"。
"""

import asyncio

import backend.factory
from backend.supervisor import supervisor_router_node
from backend.supervisor.nodes import build_supervisor_prompt


# ---------------------------------------------------------------------------
# build_supervisor_prompt：amp_context 注入
# ---------------------------------------------------------------------------

def test_prompt_includes_amp_context():
    """传入 amp_context 时，prompt 含"待裁决的 Worker 请求"段。"""
    prompt = build_supervisor_prompt(
        user_query="排查支付慢",
        round_history=[],
        current_round=1,
        amp_context="- [Round 0][logs] 求助: OOM 是根因吗？\n- [Round 0][change] 建议: 回滚 abc1234",
    )
    assert "待裁决的 Worker 请求" in prompt
    assert "OOM 是根因吗" in prompt
    assert "回滚 abc1234" in prompt


def test_prompt_without_amp_context():
    """无 amp_context → 不注入该段。"""
    prompt = build_supervisor_prompt(
        user_query="你好",
        round_history=[],
        current_round=0,
    )
    assert "待裁决的 Worker 请求" not in prompt


# ---------------------------------------------------------------------------
# supervisor_router_node：从 protocol_messages 提取 ASK/PROPOSE 注入 prompt
# ---------------------------------------------------------------------------

class _DecisionStub:
    """捕获 supervisor_router_node 发给 LLM 的 prompt，供断言。"""
    def __init__(self):
        self.prompt = None

    def invoke(self, prompt):
        # supervisor_router_node 直接传字符串 prompt（非消息列表）
        self.prompt = prompt
        # 返回一个合法的 SupervisorDecision（汇总，避免触发后续派发）
        from backend.supervisor.models import SupervisorDecision
        return SupervisorDecision(next_action="summarize", workers=[], reasoning="test")


class _FakeLLM:
    def __init__(self, stub):
        self._stub = stub

    def with_structured_output(self, schema, method=None):
        return self._stub


def _patch_decision_llm(monkeypatch, stub):
    monkeypatch.setattr(backend.factory, "decision_llm", _FakeLLM(stub))


def test_router_injects_ask_propose(monkeypatch):
    """protocol_messages 含 ASK/PROPOSE → router 决策 prompt 注入它们。"""
    stub = _DecisionStub()
    _patch_decision_llm(monkeypatch, stub)

    state = {
        "user_query": "排查支付慢",
        "round": 1,
        "round_results": [
            {"round": 0, "worker": "logs", "summary": "发现 OOM"},
            {"round": 0, "worker": "change", "summary": "定位 abc1234"},
        ],
        "protocol_messages": [
            {"msg_id": "m1", "type": "REPORT", "source": "logs", "round": 0,
             "payload": {"summary": "发现 OOM"}},
            {"msg_id": "m2", "type": "ASK", "source": "logs", "round": 0,
             "payload": {"question": "OOM 是根因还是表象？"}},
            {"msg_id": "m3", "type": "PROPOSE", "source": "change", "round": 0,
             "payload": {"suggestion": "建议回滚 abc1234"}},
        ],
        # 本轮有 Worker 已运行，has_work=True 才能看到 round_results
        "logs_available": True,
        "change_available": True,
        # 其余字段给默认，避免 build_context_block 等出错
        "messages": [],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
        "recalled_memories": None,
        "conversation_summary": None,
        "conversation_id": "test",
        "degraded_workers": None,
    }

    asyncio.run(supervisor_router_node(state))

    assert stub.prompt is not None
    assert "待裁决的 Worker 请求" in stub.prompt
    assert "OOM 是根因还是表象" in stub.prompt, "ASK 应注入决策 prompt"
    assert "建议回滚 abc1234" in stub.prompt, "PROPOSE 应注入决策 prompt"


def test_router_without_protocol_messages(monkeypatch):
    """protocol_messages 为空 → 不注入"待裁决"段。"""
    stub = _DecisionStub()
    _patch_decision_llm(monkeypatch, stub)

    state = {
        "user_query": "你好",
        "round": 0,
        "round_results": [],
        "protocol_messages": [],
        "messages": [],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
        "recalled_memories": None,
        "conversation_summary": None,
        "conversation_id": "test",
        "degraded_workers": None,
    }

    asyncio.run(supervisor_router_node(state))

    assert stub.prompt is not None
    assert "待裁决的 Worker 请求" not in stub.prompt
