"""mock-exporter 时间演化纯函数单测（不启动 HTTP）。"""

import sys
import pathlib

# docker/mock-exporter 不是包，直接把其目录注入 sys.path 后按模块名导入
_EXPORTER_DIR = pathlib.Path(__file__).resolve().parents[1] / "docker" / "mock-exporter"
if str(_EXPORTER_DIR) not in sys.path:
    sys.path.insert(0, str(_EXPORTER_DIR))

from metrics_exporter import episode_weight, blend_values, BASELINE  # noqa: E402


def test_episode_weight_before_onset_zero():
    assert episode_weight(elapsed=10, onset=60, duration=600, ramp=60) == 0.0


def test_episode_weight_ramp_midpoint():
    w = episode_weight(elapsed=90, onset=60, duration=600, ramp=60)
    assert abs(w - 0.5) < 1e-9


def test_episode_weight_plateau_one():
    assert episode_weight(elapsed=400, onset=60, duration=600, ramp=60) == 1.0


def test_episode_weight_decays_after_duration():
    assert episode_weight(elapsed=660, onset=60, duration=600, ramp=60) == 1.0
    assert episode_weight(elapsed=720, onset=60, duration=600, ramp=60) == 0.0
    w = episode_weight(elapsed=690, onset=60, duration=600, ramp=60)
    assert abs(w - 0.5) < 1e-9


def test_blend_values_zero_weight_keeps_baseline():
    fault = dict(BASELINE)
    fault["memory_percent"] = 96.0
    blended = blend_values(dict(BASELINE), fault, weight=0.0)
    assert blended["memory_percent"] == BASELINE["memory_percent"]


def test_blend_values_full_weight_reaches_fault():
    fault = dict(BASELINE)
    fault["memory_percent"] = 96.0
    blended = blend_values(dict(BASELINE), fault, weight=1.0)
    assert abs(blended["memory_percent"] - 96.0) < 1e-6
