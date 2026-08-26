"""HITL 动作辅助测试 —— 提案校验 + 高危工具调用 + 恢复验证 + 拒绝替代建议。"""
import asyncio
import json
from pathlib import Path

import pytest

import backend.factory
import backend.tools.deployment_tool as dt
from backend.supervisor import action_executor as executor


@pytest.fixture()
def tmp_state(monkeypatch):
    import tempfile
    tmp = Path(tempfile.mkdtemp(prefix="hitl-test-")) / "deployment_state.json"
    tmp.write_text(json.dumps({
        "inventory-service": {
            "current_commit": "abc1234", "previous_commit": "b8c3e2f",
            "status": "degraded", "deployed_at": "2026-08-14 00:05:00",
            "replicas": 2, "cache_cleared_at": None,
        }
    }, ensure_ascii=False), encoding="utf-8")
    # 状态读写已迁入 deployment_tool，patch 其 settings
    monkeypatch.setattr(dt.settings, "DEPLOYMENT_STATE_FILE", str(tmp))
    return tmp


def test_validate_action_params_accepts_valid():
    assert executor.validate_action_params({"action_type": "rollback_service", "target_service": "inventory-service", "commit_id": "b8c3e2f"}) is True
    assert executor.validate_action_params({"action_type": "scale_service", "target_service": "inventory-service", "replicas": 4}) is True
    assert executor.validate_action_params({"action_type": "restart_service", "target_service": "inventory-service"}) is True
    assert executor.validate_action_params({"action_type": "clear_cache", "target_service": "inventory-service"}) is True


def test_validate_action_params_rejects_invalid():
    assert executor.validate_action_params({"action_type": "rollback_service", "target_service": "inventory-service"}) is False
    assert executor.validate_action_params({"action_type": "scale_service", "target_service": "inventory-service", "replicas": 0}) is False
    assert executor.validate_action_params({"action_type": "scale_service", "target_service": "inventory-service", "replicas": "4"}) is False
    assert executor.validate_action_params({"action_type": "scale_service", "target_service": "inventory-service", "replicas": True}) is False
    assert executor.validate_action_params({"action_type": "unknown_action", "target_service": "inventory-service"}) is False
    assert executor.validate_action_params({"action_type": "restart_service"}) is False


def test_call_dangerous_tool_rollback(tmp_state):
    result = asyncio.run(executor.call_dangerous_tool(
        {"action_type": "rollback_service", "target_service": "inventory-service", "commit_id": "b8c3e2f"}))
    assert "abc1234 → b8c3e2f" in result
    assert dt.load_deployment_state()["inventory-service"]["status"] == "healthy"


def test_call_dangerous_tool_clear_cache(tmp_state):
    result = asyncio.run(executor.call_dangerous_tool(
        {"action_type": "clear_cache", "target_service": "inventory-service"}))
    assert "清空" in result


def test_call_dangerous_tool_unknown_action_type(tmp_state):
    """陈旧检查点可能带旧 action_type（propose 已过滤，续跑能绕过）：防御返回错误文案而非 KeyError 500。"""
    result = asyncio.run(executor.call_dangerous_tool(
        {"action_type": "restart", "target_service": "inventory-service"}))
    assert "未知动作类型" in result
    assert "restart" in result


def test_verify_recovery_reports_state_and_loki(monkeypatch, tmp_state):
    async def fake_loki(service, limit=50):
        return {"data": {"result": [
            {"stream": {"app": service}, "values": [["t1", "err a"], ["t2", "err b"]]},
        ]}}

    import backend.tools.loki_tool
    monkeypatch.setattr(backend.tools.loki_tool, "query_error_logs", fake_loki)
    text = asyncio.run(executor.verify_recovery({"action_type": "rollback_service", "target_service": "inventory-service"}))
    assert "inventory-service" in text
    assert "2 条" in text
    assert "恢复验证" in text


def test_verify_recovery_zero_matches(monkeypatch, tmp_state):
    async def fake_loki(service, limit=50):
        return {"data": {"result": []}}

    import backend.tools.loki_tool
    monkeypatch.setattr(backend.tools.loki_tool, "query_error_logs", fake_loki)
    text = asyncio.run(executor.verify_recovery({"action_type": "rollback_service", "target_service": "inventory-service"}))
    assert "0 条" in text


def test_verify_recovery_loki_failure_is_honest(monkeypatch, tmp_state):
    async def fake_loki(service, limit=50):
        raise RuntimeError("loki down")

    import backend.tools.loki_tool
    monkeypatch.setattr(backend.tools.loki_tool, "query_error_logs", fake_loki)
    text = asyncio.run(executor.verify_recovery({"action_type": "rollback_service", "target_service": "inventory-service"}))
    assert "查询失败" in text
    assert "部署状态" in text


def test_verify_recovery_does_not_modify_state(monkeypatch, tmp_state):
    """verify 只读断言（评审 #2）：恢复验证绝不改写部署状态文件。"""
    before = json.loads(tmp_state.read_text(encoding="utf-8"))
    async def fake_loki(service, limit=50):
        return {"data": {"result": []}}

    import backend.tools.loki_tool
    monkeypatch.setattr(backend.tools.loki_tool, "query_error_logs", fake_loki)
    asyncio.run(executor.verify_recovery({"action_type": "rollback_service", "target_service": "inventory-service"}))
    after = json.loads(tmp_state.read_text(encoding="utf-8"))
    assert before == after, "verify_recovery 只读，不应改动部署状态"


def test_generate_alternative_uses_llm(monkeypatch, tmp_state):
    class _Stub:
        def invoke(self, messages):
            return type("R", (), {"content": "建议分页查询改造后再上线。"})()

    class FakeLLM:
        def __init__(self): self._stub = _Stub()
        def __getattr__(self, name):
            return getattr(self._stub, name)

    monkeypatch.setattr(backend.factory, "worker_llm", FakeLLM())
    text = asyncio.run(executor.generate_alternative(
        "回滚风险太大", {"action_type": "rollback_service", "target_service": "inventory-service"}))
    assert "分页查询改造" in text
