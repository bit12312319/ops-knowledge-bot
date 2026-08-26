"""HITL API 测试 —— 用 TestClient + 假的 get_graph，验证 resume 接口契约与 stream 兼容。"""
from fastapi.testclient import TestClient

from backend.main import app


class _FakeGraph:
    """假的 graph：astream_events 产出一个 action_result 事件 + 检查点。"""

    def __init__(self):
        self.checkpointer = None

    async def astream_events(self, input, config=None, version="v2"):
        yield {"event": "on_chain_start", "name": "action_execute",
               "data": {"input": {"worker_type": None}}}
        yield {"event": "on_chain_end", "name": "action_execute",
               "data": {"output": {"action_result": "[模拟执行] 已回滚\n\n## 恢复验证\n- healthy",
                                   "execution_mode": "approved"}}}
        yield {"event": "on_chain_end", "name": "memory_extract",
               "data": {"output": {"conversation_summary": "摘要"}}}

    async def aget_state(self, config):
        class _Task:
            class _I:
                value = {"action": {"action_type": "rollback_service", "target_service": "inventory-service"}, "question": "是否批准"}
            interrupts = [_I()]
        class _Snap:
            tasks = [_Task()]
            next = ("action_execute",)
        return _Snap()


def test_resume_endpoint_streams_action_result(monkeypatch):
    async def fake_get():
        return _FakeGraph()
    monkeypatch.setattr("backend.main.get_graph", fake_get)

    client = TestClient(app)
    with client.stream("POST", "/api/chat/resume",
                       json={"conversation_id": "c1", "decision": "approve"}) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
    assert "action_result" in body
    assert "已回滚" in body
    assert '"execution_mode": "approved"' in body or '"execution_mode":"approved"' in body


def test_resume_endpoint_missing_conversation_id_400():
    client = TestClient(app)
    resp = client.post("/api/chat/resume", json={"decision": "approve"})
    assert resp.status_code == 400


def test_chat_stream_still_works(monkeypatch):
    """原 stream 接口在 helper 抽取后不回归（事件类型仍完整）。"""
    async def fake_get():
        return _FakeGraph()
    monkeypatch.setattr("backend.main.get_graph", fake_get)

    client = TestClient(app)
    with client.stream("POST", "/api/chat/stream",
                       json={"query": "查一下", "conversation_id": "c2"}) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
    assert "approval_pending" in body
    assert '"type": "approval_pending"' in body or '"type":"approval_pending"' in body


class _AutoFakeGraph:
    """假的 graph：低风险动作自动执行完成（execution_mode=auto），无 interrupt。"""

    def __init__(self):
        self.checkpointer = None

    async def astream_events(self, input, config=None, version="v2"):
        yield {"event": "on_chain_start", "name": "action_execute",
               "data": {"input": {"worker_type": None}}}
        yield {"event": "on_chain_end", "name": "action_execute",
               "data": {"output": {"action_result": "[自动执行（低风险）] 已清空 inventory-service 缓存\n\n## 恢复验证\n- healthy",
                                   "execution_mode": "auto"}}}
        yield {"event": "on_chain_end", "name": "memory_extract",
               "data": {"output": {"conversation_summary": "摘要"}}}

    async def aget_state(self, config):
        class _Snap:
            tasks = []
            next = ()
        return _Snap()


def test_chat_stream_emits_auto_action_result(monkeypatch):
    """低风险动作自动执行：初始 stream 必须推送 action_result + execution_mode=auto（不能丢结果）。"""
    async def fake_get():
        return _AutoFakeGraph()
    monkeypatch.setattr("backend.main.get_graph", fake_get)

    client = TestClient(app)
    with client.stream("POST", "/api/chat/stream",
                       json={"query": "清一下缓存", "conversation_id": "c3"}) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
    assert "event: action_result" in body  # SSE 事件名（非 JSON data 里的字段）
    assert '"type": "action_result"' in body or '"type":"action_result"' in body
    assert "自动执行（低风险）" in body
    assert '"execution_mode": "auto"' in body or '"execution_mode":"auto"' in body
