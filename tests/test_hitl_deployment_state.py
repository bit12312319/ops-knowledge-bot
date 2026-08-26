"""deployment_state.json 契约测试 —— 与 mock 提交链对齐、字段合法。"""
import json

from backend.config import settings


def _load():
    with open(settings.DEPLOYMENT_STATE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def test_file_exists_and_valid_json():
    state = _load()
    assert "inventory-service" in state


def test_inventory_rollback_target_matches_mock():
    """回滚方向核实：当前=问题版 abc1234，回滚目标=上一版分页修复 b8c3e2f。"""
    svc = _load()["inventory-service"]
    assert svc["current_commit"] == "abc1234"
    assert svc["previous_commit"] == "b8c3e2f"
    assert svc["status"] == "degraded"


def test_payment_service_commits_match_mock():
    """payment-service 的 current/previous 必须取自其 mock 链（a7f3b2c 最新）。"""
    svc = _load()["payment-service"]
    assert svc["current_commit"] == "a7f3b2c"
    assert svc["previous_commit"] == "9e4d1a8"
    assert svc["status"] == "healthy"


def test_services_have_replicas_and_cache_fields():
    state = _load()
    for svc in ["inventory-service", "payment-service"]:
        assert "replicas" in state[svc], f"{svc} 缺 replicas 字段"
        assert "cache_cleared_at" in state[svc], f"{svc} 缺 cache_cleared_at 字段"
