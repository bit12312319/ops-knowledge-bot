"""模拟执行器测试 —— rollback/restart 状态翻转、验证如实呈现、拒绝替代建议。"""
import asyncio
import json
from pathlib import Path

import pytest

import backend.factory
from backend.supervisor import action_executor as executor

STATE_FILE = Path(__file__).resolve().parent / ".." / "backend" / "data" / "deployment_state.json"


@pytest.fixture()
def tmp_state(monkeypatch, tmp_path_factory):
    import tempfile
    tmp = Path(tempfile.mkdtemp(prefix="hitl-test-")) / "deployment_state.json"
    tmp.write_text(json.dumps({
        "inventory-service": {
            "current_commit": "abc1234", "previous_commit": "b8c3e2f",
            "status": "degraded", "deployed_at": "2026-08-14 00:05:00",
        }
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(executor.settings, "DEPLOYMENT_STATE_FILE", str(tmp))
    return tmp


def test_rollback_flips_state(tmp_state):
    result = executor.execute_action({"action_type": "rollback", "target_service": "inventory-service"})
    assert "abc1234 → b8c3e2f" in result
    state = executor.load_deployment_state()["inventory-service"]
    assert state["current_commit"] == "b8c3e2f"
    assert state["status"] == "healthy"


def test_restart_refreshes_timestamp(tmp_state):
    result = executor.execute_action({"action_type": "restart", "target_service": "inventory-service"})
    assert "重启" in result
    state = executor.load_deployment_state()["inventory-service"]
    assert state["status"] == "healthy"
    assert state["deployed_at"] != "2026-08-14 00:05:00"


def test_unknown_service_reports_failure(tmp_state):
    result = executor.execute_action({"action_type": "rollback", "target_service": "nope"})
    assert "不存在" in result


def test_unknown_action_type_reports_failure(tmp_state):
    result = executor.execute_action({"action_type": "reboot", "target_service": "inventory-service"})
    assert "未知动作类型" in result


def test_verify_recovery_reports_state_and_loki(monkeypatch, tmp_state):
    async def fake_loki(service, limit=50):
        return {"summary": f"{service} 近5分钟无新 ERROR"}

    import backend.supervisor.action_executor as ex
    # verify_recovery 内部 from-import 工具，patch 其来源模块
    import backend.tools.loki_tool
    monkeypatch.setattr(backend.tools.loki_tool, "query_error_logs", fake_loki)
    text = asyncio.run(ex.verify_recovery({"action_type": "rollback", "target_service": "inventory-service"}))
    assert "inventory-service" in text
    assert "近5分钟无新 ERROR" in text
    assert "恢复验证" in text


def test_generate_alternative_uses_llm(monkeypatch, tmp_state):
    class _Stub:
        def invoke(self, messages):
            return type("R", (), {"content": "建议分页查询改造后再上线。"})()

    class FakeLLM:
        def __init__(self): self._stub = _Stub()
        def __getattr__(self, name):
            return getattr(self._stub, name)

    monkeypatch.setattr(backend.factory, "worker_llm", FakeLLM())
    text = asyncio.run(executor.generate_alternative("回滚风险太大", {"action_type": "rollback", "target_service": "inventory-service"}))
    assert "分页查询改造" in text
