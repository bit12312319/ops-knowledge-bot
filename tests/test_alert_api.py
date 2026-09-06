"""告警触发 API 测试 —— POST /api/alerts/trigger 契约（TestClient + fake graph）。

覆盖：
1. 合法 webhook → SSE 流 start 事件带 source="alert" + 正常 end
2. 缺 alertname → 400
（信号预填的正确性由 tests/test_alert_agent.py 的 _build_alert_initial_state 单元测试覆盖）
"""
from fastapi.testclient import TestClient

from backend.main import app


class _FakeGraph:
    """假的 graph：产出 router 开始/结束事件（无 worker），aget_state 无挂起审批。"""

    def __init__(self):
        self.checkpointer = None

    async def astream_events(self, input, config=None, version="v2"):
        yield {"event": "on_chain_start", "name": "supervisor_router",
               "data": {"input": {"round": 0}}}
        yield {"event": "on_chain_end", "name": "supervisor_router",
               "data": {"output": {"supervisor_decision": {"reasoning": "r"},
                                   "round": 0, "task_dag": []}}}

    async def aget_state(self, config):
        class _Snap:
            next = ()
            tasks = []
        return _Snap()


def _sample_webhook():
    return {
        "alerts": [{
            "labels": {
                "alertname": "HighCPU",
                "severity": "critical",
                "service": "inventory-service",
            },
            "annotations": {"summary": "CPU > 90%"},
            "startsAt": "2026-08-27T02:03:00Z",
        }],
    }


def test_alert_trigger_streams_with_source_alert(monkeypatch):
    async def fake_get():
        return _FakeGraph()
    monkeypatch.setattr("backend.main.get_graph", fake_get)

    client = TestClient(app)
    with client.stream("POST", "/api/alerts/trigger", json=_sample_webhook()) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
    assert '"source": "alert"' in body
    assert '"type": "start"' in body or '"type":"start"' in body
    assert '"type": "end"' in body or '"type":"end"' in body


def test_alert_trigger_missing_alertname_400():
    client = TestClient(app)
    resp = client.post("/api/alerts/trigger", json={"labels": {"foo": "bar"}})
    assert resp.status_code == 400
