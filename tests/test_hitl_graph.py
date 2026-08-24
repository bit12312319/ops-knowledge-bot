"""全图集成测试 —— summary 后插入 HITL，批准/无动作两分支（拒绝分支在 Task 6 已覆盖）。"""
import asyncio

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from langgraph.errors import GraphInterrupt

import backend.factory
import backend.supervisor.nodes as nodes
from backend.supervisor import build_graph
from backend.supervisor.models import ActionProposal, ProposedAction, SupervisorDecision


class _Stub:
    def __init__(self, fn):
        self._fn = fn
    def invoke(self, messages):
        return self._fn(messages)


def _make_initial(thread_id: str, query: str) -> dict:
    """构造完整初始 State（含 Task 1 新增字段）。"""
    return {
        "messages": [], "user_query": query, "conversation_id": thread_id,
        "metrics_available": False, "logs_available": False, "trace_available": False,
        "change_available": False, "history_available": False, "topology_available": False,
        "round": -1, "round_results": None, "supervisor_decision": None,
        "instruction": None, "recalled_memories": None, "degraded_workers": None,
        "anomaly_time_range": None, "fault_service": None, "change_time_window": None,
        "proposed_action": None, "action_result": None, "final_answer": None,
        "metrics_result": None, "logs_result": None, "trace_result": None,
        "change_result": None, "history_result": None, "topology_result": None,
        "worker_type": None,
    }


def _patch_all_llms(monkeypatch, proposal_factory):
    """router/summary/propose 全用 fake；memory 读写全部绕过。

    - decision_llm（backend.factory）：supervisor_router_node / action_propose_node
      都是函数内 `from backend.factory import decision_llm`，patch factory 生效。
    - worker_llm（backend.supervisor.nodes）：summary_node 用模块级 import，
      必须 patch nodes.worker_llm（不是 backend.factory）。
    - search_memories / extract_memory / add_memory：避免真实 ChromaDB/LLM。
    """
    # decision_llm 同时被 router 与 action_propose 使用，按 schema 分发
    class FakeDecisionLLM:
        def with_structured_output(self, schema, method=None):
            if schema is SupervisorDecision:
                return _Stub(lambda msgs: SupervisorDecision(
                    next_action="summarize", workers=[], reasoning="fake", key_findings=None))
            if schema is ActionProposal:
                # action_propose_node 传给 structured_llm.invoke 的是字符串 prompt
                # （非消息列表），需兼容两种形态；测试工厂不依赖 content，直接透传。
                return _Stub(lambda msgs: proposal_factory(
                    msgs[-1].content if isinstance(msgs, list) else msgs))
            raise AssertionError(f"未预料的 schema: {schema}")

    class FakeSummary:
        def invoke(self, msgs):
            return type("R", (), {"content": "根因：inventory-service commit abc1234 引发 OOM。"})()

    monkeypatch.setattr(backend.factory, "decision_llm", FakeDecisionLLM())
    monkeypatch.setattr(nodes, "worker_llm", FakeSummary())

    # search_memories / add_memory 生产代码是同步函数（节点经 asyncio.to_thread 调用），
    # 测试必须用同步 stub，否则 to_thread 会返回协程对象而非结果。
    def no_memories(*a, **k):
        return []
    def noop(*a, **k):
        return None
    # extract_memory 生产代码是 async，节点直接 await，测试用 async stub。
    async def fake_extract(q, a, s, need_summary=False, history_text=""):
        return {"key_facts": [], "updated_summary": "摘要"}
    monkeypatch.setattr("backend.memory.recall.search_memories", no_memories)
    monkeypatch.setattr("backend.memory.recall.add_memory", noop)
    monkeypatch.setattr("backend.memory.extract.extract_memory", fake_extract)


def _real_compile():
    return build_graph().compile(checkpointer=MemorySaver())


def test_full_flow_interrupt_then_approve(monkeypatch, temp_data_dirs):
    def has_action_proposal(content):
        return ActionProposal(has_action=True, action=ProposedAction(
            action_type="rollback", target_service="inventory-service",
            commit_id="b8c3e2f", description="回滚", risk_level="high"))
    _patch_all_llms(monkeypatch, has_action_proposal)

    # 生产 execute_action 为同步（节点经 asyncio.to_thread 调用），须用同步 stub
    def fake_execute(action):
        return "[模拟执行] 已回滚"
    async def fake_verify(action):
        return "## 恢复验证\n- healthy"
    monkeypatch.setattr(nodes, "execute_action", fake_execute)
    monkeypatch.setattr(nodes, "verify_recovery", fake_verify)

    graph = _real_compile()
    config = {"configurable": {"thread_id": "f1"}}
    initial = _make_initial("f1", "你好")  # 非运维关键词 → router 直接 summarize，不触发 Round 0 守卫
    try:
        asyncio.run(graph.ainvoke(initial, config=config))
    except GraphInterrupt:
        pass
    snap = asyncio.run(graph.aget_state(config))
    assert snap.tasks and snap.tasks[0].interrupts, "全图必须冻结等待审批"

    final = asyncio.run(graph.ainvoke(Command(resume={"decision": "approve"}), config=config))
    assert "已回滚" in final["action_result"]


def test_full_flow_no_action_ends_without_interrupt(monkeypatch, temp_data_dirs):
    _patch_all_llms(monkeypatch, lambda content: ActionProposal(has_action=False))
    graph = _real_compile()
    config = {"configurable": {"thread_id": "f2"}}
    initial = _make_initial("f2", "你好")
    final = asyncio.run(graph.ainvoke(initial, config=config))
    assert final["proposed_action"] is None
    assert final.get("action_result") is None
