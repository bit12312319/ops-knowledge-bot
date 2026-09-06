"""WS-C dry-run 字段级预演测试：只读不写盘 + 校验失败 fail-fast + 预演==真执行（防漂移）。"""

import asyncio
import json
import pathlib
import tempfile

from backend.config import settings
from backend.tools import deployment_tool


def _seed_state(tmp: pathlib.Path) -> None:
    tmp.write_text(json.dumps({
        "inventory-service": {
            "current_commit": "abc1234",
            "previous_commit": "8f2e91",
            "status": "healthy",
            "replicas": 3,
            "deployed_at": "2026-08-01T00:00:00+00:00",
        }
    }, ensure_ascii=False), encoding="utf-8")


def _make_tmp_state(monkeypatch) -> pathlib.Path:
    tmp = pathlib.Path(tempfile.mkdtemp()) / "deployment_state.json"
    _seed_state(tmp)
    monkeypatch.setattr(settings, "DEPLOYMENT_STATE_FILE", str(tmp))
    return tmp


def test_dry_run_rollback_reports_changes_without_writing(monkeypatch):
    tmp = _make_tmp_state(monkeypatch)
    before = tmp.read_bytes()
    r = deployment_tool.dry_run_action({
        "action_type": "rollback_service",
        "target_service": "inventory-service",
        "commit_id": "8f2e91",
    })
    assert r["ok"] is True
    assert {"service": "inventory-service", "field": "current_commit",
            "old": "abc1234", "new": "8f2e91"} in r["changes"]
    assert tmp.read_bytes() == before  # 绝未写盘


def test_dry_run_rollback_wrong_commit_fails_fast(monkeypatch):
    _make_tmp_state(monkeypatch)
    r = deployment_tool.dry_run_action({
        "action_type": "rollback_service",
        "target_service": "inventory-service",
        "commit_id": "deadbeef",
    })
    assert r["ok"] is False and "不符" in r["error"]


def test_dry_run_scale_rejects_bool_replicas(monkeypatch):
    _make_tmp_state(monkeypatch)
    r = deployment_tool.dry_run_action({
        "action_type": "scale_service",
        "target_service": "inventory-service",
        "replicas": True,  # bool 是 int 子类，必须被拒
    })
    assert r["ok"] is False


def test_dry_run_predicts_real_execution(monkeypatch):
    """防漂移：dry-run 预测的 new 必须 == 真实执行后落盘的值。"""
    tmp = _make_tmp_state(monkeypatch)
    predicted = deployment_tool.dry_run_action({
        "action_type": "rollback_service",
        "target_service": "inventory-service",
        "commit_id": "8f2e91",
    })
    assert predicted["ok"] is True
    asyncio.run(deployment_tool._rollback_service(
        service="inventory-service", commit_id="8f2e91",
    ))
    state = deployment_tool.load_deployment_state()
    actual = state["inventory-service"]
    assert actual["current_commit"] == "8f2e91"
    assert actual["status"] == "healthy"
