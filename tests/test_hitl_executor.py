"""模拟执行器测试 —— rollback/restart 状态翻转、验证如实呈现、拒绝替代建议。"""
import asyncio
import json
from pathlib import Path

import pytest

import backend.factory
from backend.supervisor import action_executor as executor


@pytest.fixture()
def tmp_state(monkeypatch):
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
    # 真实 query_error_logs 返回 Loki query_range 原生响应，无 summary 键 —— fake 必须用真实结构
    async def fake_loki(service, limit=50):
        return {"data": {"result": [
            {"stream": {"app": service}, "values": [["t1", "err a"], ["t2", "err b"]]},
        ]}}

    # verify_recovery 内部 from-import 工具，patch 其来源模块
    import backend.tools.loki_tool
    monkeypatch.setattr(backend.tools.loki_tool, "query_error_logs", fake_loki)
    text = asyncio.run(executor.verify_recovery({"action_type": "rollback", "target_service": "inventory-service"}))
    assert "inventory-service" in text
    assert "2 条" in text
    assert "查询窗口 24h" in text
    assert "恢复验证" in text


def test_verify_recovery_zero_matches(monkeypatch, tmp_state):
    """result 为空时如实输出 0 条（不带编造文案）。"""
    async def fake_loki(service, limit=50):
        return {"data": {"result": []}}

    import backend.tools.loki_tool
    monkeypatch.setattr(backend.tools.loki_tool, "query_error_logs", fake_loki)
    text = asyncio.run(executor.verify_recovery({"action_type": "rollback", "target_service": "inventory-service"}))
    assert "0 条" in text


def test_verify_recovery_loki_failure_is_honest(monkeypatch, tmp_state):
    """Loki 查询抛异常时如实标注查询失败，不影响结论行。"""
    async def fake_loki(service, limit=50):
        raise RuntimeError("loki down")

    import backend.tools.loki_tool
    monkeypatch.setattr(backend.tools.loki_tool, "query_error_logs", fake_loki)
    text = asyncio.run(executor.verify_recovery({"action_type": "rollback", "target_service": "inventory-service"}))
    assert "查询失败" in text
    assert "部署状态" in text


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
