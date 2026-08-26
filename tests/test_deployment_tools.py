"""高危写工具测试 —— 4 工具 happy path / 服务不存在 / 参数校验 / dangerous 标记 / risk 映射。"""
import asyncio
import json
from pathlib import Path

import pytest

import backend.tools.deployment_tool as dt


@pytest.fixture()
def tmp_state(monkeypatch):
    import tempfile
    tmp = Path(tempfile.mkdtemp(prefix="deploy-tool-")) / "deployment_state.json"
    tmp.write_text(json.dumps({
        "inventory-service": {
            "current_commit": "abc1234", "previous_commit": "b8c3e2f",
            "status": "degraded", "deployed_at": "2026-08-14 00:05:00",
            "replicas": 2, "cache_cleared_at": None,
        }
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(dt.settings, "DEPLOYMENT_STATE_FILE", str(tmp))
    return tmp


def test_rollback_service_happy_path(tmp_state):
    result = asyncio.run(dt._rollback_service(service="inventory-service", commit_id="b8c3e2f"))
    assert "abc1234 → b8c3e2f" in result
    svc = dt.load_deployment_state()["inventory-service"]
    assert svc["current_commit"] == "b8c3e2f"
    assert svc["status"] == "healthy"


def test_rollback_wrong_commit_rejected(tmp_state):
    result = asyncio.run(dt._rollback_service(service="inventory-service", commit_id="9e4d1a8"))
    assert "不符" in result
    assert dt.load_deployment_state()["inventory-service"]["current_commit"] == "abc1234"


def test_restart_service_refreshes(tmp_state):
    result = asyncio.run(dt._restart_service(service="inventory-service"))
    assert "重启" in result
    svc = dt.load_deployment_state()["inventory-service"]
    assert svc["status"] == "healthy"
    assert svc["deployed_at"] != "2026-08-14 00:05:00"


def test_scale_service_updates_replicas(tmp_state):
    result = asyncio.run(dt._scale_service(service="inventory-service", replicas=4))
    assert "副本数" in result
    assert dt.load_deployment_state()["inventory-service"]["replicas"] == 4


def test_scale_invalid_replicas_rejected(tmp_state):
    result = asyncio.run(dt._scale_service(service="inventory-service", replicas=0))
    assert "正整数" in result
    assert dt.load_deployment_state()["inventory-service"]["replicas"] == 2


def test_clear_cache_records_timestamp(tmp_state):
    result = asyncio.run(dt._clear_cache(service="inventory-service"))
    assert "清空" in result
    assert dt.load_deployment_state()["inventory-service"]["cache_cleared_at"] is not None


def test_unknown_service_reports_failure(tmp_state):
    result = asyncio.run(dt._restart_service(service="nope"))
    assert "不存在" in result


def test_dangerous_flag_on_all_write_tools():
    # 直接断言模块内工具实例属性（registry 注册在 Task 3，本任务不依赖）
    for tool in [dt._clear_cache, dt._scale_service, dt._restart_service, dt._rollback_service]:
        assert tool.dangerous is True, f"{tool.name} 必须标 dangerous=True"


def test_risk_mapping():
    assert dt.ACTION_RISK == {
        "clear_cache": "low", "scale_service": "medium",
        "restart_service": "medium", "rollback_service": "high",
    }
