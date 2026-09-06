"""告警 Worker 7 接线测试 —— 注册 / 工具绑定 / State 字段 / prompts / 入口映射。

覆盖：
1. WORKER_REGISTRY["alert"] 已注册且绑定 ALERT_SYSTEM_PROMPT
2. ALERT_TOOLS 已绑定两个告警工具
3. SupervisorState 含 alert_result / alert_available
4. SUMMARY_PROMPT / SUPERVISOR_ROUTER_PROMPT 已补 alert
5. 告警入口辅助函数：_extract_first_alert / _alert_fingerprint / _build_alert_initial_state
"""

from backend.agents import WORKER_REGISTRY
from backend.prompts import (
    ALERT_SYSTEM_PROMPT, SUMMARY_PROMPT, SUPERVISOR_ROUTER_PROMPT,
)
from backend.supervisor.models import SupervisorState
from backend.tools.registry import ALERT_TOOLS
from backend.main import (
    _extract_first_alert, _alert_fingerprint, _build_alert_initial_state,
)


def test_alert_worker_registered():
    agent = WORKER_REGISTRY["alert"]
    assert agent.name == "alert_agent"
    assert agent.system_prompt is ALERT_SYSTEM_PROMPT


def test_alert_tools_bound():
    assert [t.name for t in ALERT_TOOLS] == ["get_active_alerts", "get_alerts_by_service"]
    assert [t.name for t in WORKER_REGISTRY["alert"].tools] == [
        "get_active_alerts", "get_alerts_by_service",
    ]


def test_state_has_alert_fields():
    annotations = SupervisorState.__annotations__
    assert "alert_result" in annotations
    assert "alert_available" in annotations


def test_summary_prompt_mentions_alert():
    assert "alert_agent" in SUMMARY_PROMPT


def test_router_prompt_has_alert_row():
    assert "| alert |" in SUPERVISOR_ROUTER_PROMPT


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


def test_extract_first_alert():
    alert = _extract_first_alert(_sample_webhook())
    assert alert["labels"]["alertname"] == "HighCPU"


def test_extract_missing_alertname_returns_none():
    assert _extract_first_alert({"labels": {}}) is None
    assert _extract_first_alert({"alerts": [{"labels": {"foo": "bar"}}]}) is None


def test_alert_fingerprint_deterministic():
    a = _extract_first_alert(_sample_webhook())
    assert _alert_fingerprint(a) == _alert_fingerprint(a)
    assert len(_alert_fingerprint(a)) == 16


def test_build_alert_initial_state_maps_signals():
    alert = _extract_first_alert(_sample_webhook())
    st = _build_alert_initial_state(alert, "conv-1")
    assert st["user_query"].startswith("[告警触发]")
    assert st["fault_service"] == "inventory-service"
    assert st["anomaly_time_range"] == "02:03-02:13"
    assert st["change_time_window"] is None
    assert st["task_dag"] is None
    assert st["round"] == -1


def test_build_alert_initial_state_unmatched_service():
    """labels.service 不在注册表 → fault_service=None（交给 signal_extract 后续发现，不硬猜）"""
    webhook = _sample_webhook()
    webhook["alerts"][0]["labels"]["service"] = "不存在的服务XYZ"
    st = _build_alert_initial_state(_extract_first_alert(webhook), "conv-1")
    assert st["fault_service"] is None
    # 原始线索仍在 user_query 里，不丢
    assert "不存在的服务XYZ" in st["user_query"]
