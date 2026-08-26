"""动作执行节点测试 —— interrupt 冻结/续跑、批准执行、拒绝替代、记忆拼接。"""
import asyncio

from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from langgraph.errors import GraphInterrupt

import backend.supervisor.nodes as nodes
from backend.supervisor.models import SupervisorState
from backend.supervisor import action_execute_node


def _patch_executor(monkeypatch):
    async def fake_call_tool(action):
        return "[模拟执行] 已对 inventory-service 执行回滚：abc1234 → b8c3e2f"
    async def fake_verify(action):
        return "## 恢复验证\n- 状态 healthy"
    async def fake_alternative(reason, action, final_answer=""):
        return "建议分页查询改造后再上线。"
    monkeypatch.setattr(nodes, "call_dangerous_tool", fake_call_tool)
    monkeypatch.setattr(nodes, "verify_recovery", fake_verify)
    monkeypatch.setattr(nodes, "generate_alternative", fake_alternative)


def _mini_graph():
    builder = StateGraph(SupervisorState)
    builder.add_node("action_execute", action_execute_node)
    builder.add_edge(START, "action_execute")
    builder.add_edge("action_execute", END)
    return builder.compile(checkpointer=MemorySaver())


def _initial():
    return {
        "messages": [], "user_query": "支付延迟高", "conversation_id": "t1",
        "final_answer": "根因是 commit abc1234",
        "proposed_action": {"action_type": "rollback_service", "target_service": "inventory-service", "commit_id": "b8c3e2f", "description": "回滚", "risk_level": "high"},
    }


def test_interrupt_freezes_then_resume_approve(monkeypatch):
    _patch_executor(monkeypatch)
    graph = _mini_graph()
    config = {"configurable": {"thread_id": "t1"}}
    try:
        asyncio.run(graph.ainvoke(_initial(), config=config))
    except GraphInterrupt:
        pass  # ainvoke 遇 interrupt 抛 GraphInterrupt（0.3.14 实测）
    snap = asyncio.run(graph.aget_state(config))
    assert snap.tasks and snap.tasks[0].interrupts, "必须冻结在 action_execute 等待审批"
    assert snap.tasks[0].interrupts[0].value["action"]["target_service"] == "inventory-service"

    final = asyncio.run(graph.ainvoke(Command(resume={"decision": "approve"}), config=config))
    assert "回滚" in final["action_result"]
    assert "恢复验证" in final["action_result"]
    assert final["execution_mode"] == "approved"


def test_resume_reject_generates_alternative(monkeypatch):
    _patch_executor(monkeypatch)
    graph = _mini_graph()
    config = {"configurable": {"thread_id": "t2"}}
    try:
        asyncio.run(graph.ainvoke(_initial(), config=config))
    except GraphInterrupt:
        pass
    final = asyncio.run(graph.ainvoke(Command(resume={"decision": "reject", "comment": "风险太大"}), config=config))
    assert "风险太大" in final["action_result"]
    assert "分页查询改造" in final["action_result"]


def test_memory_extract_appends_action_result(monkeypatch, temp_data_dirs):
    """记忆落库的助手消息 = final_answer + action_result（extract 拿到拼接后的完整文本）。"""
    from backend.supervisor import nodes as n

    captured = {}

    async def spy_extract(query, answer, old_summary, need_summary=False, history_text=""):
        captured["answer"] = answer
        return {"key_facts": ["fact1"], "updated_summary": "摘要"}

    # 避免真实 ChromaDB 依赖：add_memory 置为 no-op
    async def noop_add_memory(*a, **k):
        return None
    monkeypatch.setattr("backend.memory.recall.add_memory", noop_add_memory)
    monkeypatch.setattr("backend.memory.extract.extract_memory", spy_extract)

    state = {
        "final_answer": "诊断报告", "action_result": "[模拟执行] 已回滚",
        "user_query": "q", "conversation_id": "c1",
    }
    out = asyncio.run(n.memory_extract_node(state))
    assert "诊断报告" in captured["answer"]
    assert "已回滚" in captured["answer"]
    # 该 state 无 messages → 短对话不触发压缩 → 不返回 conversation_summary（新动态压缩设计）
    assert out == {}, "短对话不触发压缩，不应返回 conversation_summary"


def test_low_risk_action_auto_executes_without_interrupt(monkeypatch):
    """clear_cache 为 low → 不 interrupt，直接自动执行 + execution_mode=auto。"""
    _patch_executor(monkeypatch)
    graph = _mini_graph()
    config = {"configurable": {"thread_id": "t3"}}
    initial = dict(_initial(), proposed_action={
        "action_type": "clear_cache", "target_service": "inventory-service",
        "description": "清缓存", "risk_level": "low"})
    final = asyncio.run(graph.ainvoke(initial, config=config))
    assert "自动执行（低风险）" in final["action_result"]
    assert final["execution_mode"] == "auto"
    snap = asyncio.run(graph.aget_state(config))
    assert not (snap.tasks and snap.tasks[0].interrupts), "低风险动作不应触发 interrupt"
