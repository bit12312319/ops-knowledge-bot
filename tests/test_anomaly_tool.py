"""WS-A2 工具层（Prometheus range 解析 + 三算法投票组装 + 指纹去重）测试。"""

from backend.tools.anomaly_tool import parse_range_result, analyze_vectors
from backend.tools.anomaly_detection import FingerprintWindow
from backend.tools.registry import registry, METRICS_TOOLS


def _range_json():
    """Prometheus query_range 标准响应：12 点基线 2.0 + 6 点阶跃 20.0（onset 下标 12）。"""
    base_ts = 1700000000
    points = [[base_ts + i * 60, "2.0"] for i in range(12)]
    points += [[base_ts + i * 60, "20.0"] for i in range(12, 18)]
    return {
        "status": "success",
        "data": {
            "resultType": "matrix",
            "result": [
                {"metric": {"app": "inventory-service"}, "values": points},
            ],
        },
    }


def test_parse_range_result():
    vectors = parse_range_result(_range_json())
    assert len(vectors) == 1
    v = vectors[0]
    assert v["labels"] == {"app": "inventory-service"}
    assert v["points"][0] == (1700000000, 2.0)
    assert v["points"][12] == (1700000720, 20.0)


def test_analyze_vectors_detects_step_with_severity():
    vectors = parse_range_result(_range_json())
    result = analyze_vectors(vectors)
    assert len(result) == 1
    series = result[0]
    assert series["service"] == "inventory-service"
    assert series["anomalous"] is True
    assert series["count"] >= 1
    seg = series["segments"][0]
    assert seg["severity"] in {"low", "medium", "high", "critical"}
    assert seg["start_ts"] <= 1700000720
    assert seg["peak_z"] > 0


def test_analyze_vectors_flat_no_anomaly():
    vectors = [{
        "labels": {"app": "gateway"},
        "points": [(1700000000 + i * 60, 3.0) for i in range(20)],
    }]
    result = analyze_vectors(vectors)
    assert result[0]["anomalous"] is False
    assert result[0]["segments"] == []


def test_fingerprint_suppresses_second_call():
    fp = FingerprintWindow(window_seconds=300)
    vectors = parse_range_result(_range_json())
    first = analyze_vectors(vectors, fingerprint=fp)[0]
    second = analyze_vectors(vectors, fingerprint=fp)[0]
    assert first["anomalous"] is True and first["dedup"] is False
    assert second["anomalous"] is False and second["dedup"] is True
    assert second["suppressed"] == "duplicate"


def test_no_fingerprint_keeps_every_call():
    vectors = parse_range_result(_range_json())
    a = analyze_vectors(vectors)[0]
    b = analyze_vectors(vectors)[0]
    assert a["anomalous"] is True and b["anomalous"] is True
    assert b["dedup"] is False


def test_detect_metric_anomaly_registered_and_readonly():
    assert "detect_metric_anomaly" in registry
    assert registry.get("detect_metric_anomaly").dangerous is False


def test_detect_metric_anomaly_in_metrics_tools():
    names = [t.name for t in METRICS_TOOLS]
    assert "detect_metric_anomaly" in names
