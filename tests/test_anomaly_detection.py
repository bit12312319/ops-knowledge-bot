"""WS-A1 异常检测纯模块 + 偏离分级 的测试。

数据设计：滞后窗口（基线不含当前点），干净阶跃的"起始段"应被三算法共同命中。
"""

from backend.tools.anomaly_detection import (
    severity_for,
    detect_zscore,
    detect_ewma,
    detect_mad,
    vote_counts,
    detect_segments,
    FingerprintWindow,
)


def _step_series():
    """平线 2.0 持续 15 点后阶跃到 20.0 持续 10 点（不回落），onset = 15。"""
    return [2.0] * 15 + [20.0] * 10


def test_flat_series_no_anomaly():
    vals = [2.0] * 30
    assert detect_zscore(vals) == [False] * 30
    assert detect_ewma(vals) == [False] * 30
    assert detect_mad(vals) == [False] * 30
    assert detect_segments(vals) == []


def test_step_onset_detected_by_all_three():
    vals = _step_series()
    counts = vote_counts([
        detect_zscore(vals), detect_ewma(vals), detect_mad(vals),
    ])
    onset = 15
    assert any(c == 3 for c in counts[onset:onset + 10])


def test_segments_cover_onset_region_only():
    vals = _step_series()
    segs = detect_segments(vals, min_votes=2)
    assert len(segs) >= 1
    for seg in segs:
        assert seg["start"] >= 14
        assert seg["start"] < seg["end"]


def test_segments_carry_severity():
    vals = _step_series()
    segs = detect_segments(vals)
    assert segs
    for seg in segs:
        assert seg["severity"] in {"low", "medium", "high", "critical"}
        assert seg["severity"] == severity_for(seg["peak_z"])


def test_severity_for_boundaries():
    assert severity_for(6.5) == "critical"
    assert severity_for(5.0) == "high"
    assert severity_for(4.5) == "high"
    assert severity_for(3.5) == "medium"
    assert severity_for(2.0) == "low"


def test_fingerprint_window_dedup_within_window():
    fp = FingerprintWindow(window_seconds=300)
    labels = {"app": "inventory-service"}
    assert fp.check_and_mark(labels, now=1_000.0) is False   # 首次：放行
    assert fp.check_and_mark(labels, now=1_150.0) is True    # 窗口内(<300s)：抑制
    assert fp.check_and_mark(labels, now=1_250.0) is True    # 仍 <300s：抑制


def test_fingerprint_window_expires_after_window():
    fp = FingerprintWindow(window_seconds=300)
    labels = {"app": "inventory-service"}
    assert fp.check_and_mark(labels, now=1_000.0) is False
    assert fp.check_and_mark(labels, now=1_000.0 + 300.0) is False  # 恰好过窗：放行


def test_fingerprint_window_distinct_keys_no_crosstalk():
    fp = FingerprintWindow(window_seconds=300)
    assert fp.check_and_mark({"app": "inventory-service"}, now=1_000.0) is False
    assert fp.check_and_mark({"app": "payment-service"}, now=1_200.0) is False  # 不同服务不误伤
