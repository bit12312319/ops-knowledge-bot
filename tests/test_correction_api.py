"""纠错接口测试 —— 成功 / 400 / 404 / 降级。"""
from fastapi.testclient import TestClient

from backend.main import app


def test_correction_success(monkeypatch):
    calls = []
    async def fake_get_conv(cid):
        return {"id": cid}
    def fake_add(conversation_id, corrected, original):
        calls.append((conversation_id, corrected, original))
    monkeypatch.setattr("backend.memory.store.async_get_conversation", fake_get_conv)
    monkeypatch.setattr("backend.memory.correction.add_correction", fake_add)

    client = TestClient(app)
    resp = client.post("/api/conversations/c1/correction",
                       json={"corrected_conclusion": "根因是超时配置", "original_conclusion": "根因是 OOM"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    assert calls == [("c1", "根因是超时配置", "根因是 OOM")]


def test_correction_empty_400():
    client = TestClient(app)
    resp = client.post("/api/conversations/c1/correction", json={"corrected_conclusion": "  "})
    assert resp.status_code == 400


def test_correction_conversation_not_found_404(monkeypatch):
    async def fake_get_conv(cid):
        return None
    monkeypatch.setattr("backend.memory.store.async_get_conversation", fake_get_conv)

    client = TestClient(app)
    resp = client.post("/api/conversations/c1/correction",
                       json={"corrected_conclusion": "根因是超时配置"})
    assert resp.status_code == 404


def test_correction_degraded_when_add_raises(monkeypatch):
    async def fake_get_conv(cid):
        return {"id": cid}
    def boom(conversation_id, corrected, original):
        raise RuntimeError("chroma down")
    monkeypatch.setattr("backend.memory.store.async_get_conversation", fake_get_conv)
    monkeypatch.setattr("backend.memory.correction.add_correction", boom)

    client = TestClient(app)
    resp = client.post("/api/conversations/c1/correction",
                       json={"corrected_conclusion": "根因是超时配置"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "degraded"
