"""确定性时序异常检测 —— 3-Sigma / EWMA / MAD 三算法投票 + 偏离分级 + 告警指纹去重。

纯标准库，无第三方依赖（不引 numpy/sklearn）。

设计要点（面试口径）：
- 三个检测器的基线一律取"当前点之前的窗口"（滞后窗口，不含当前点）。
  否则一个长期平台会把基线拉平、把异常段自掩蔽掉。
- 同一点 ≥2/3 算法判异常 → 进入异常片段（对齐参考项目 monitor_agent 的投票思想）。
- 持续平台只保证检出"起始段"（约 window 个点），这是滞后窗口的固有行为——
  检出的语义是"从何时起开始持续偏离基线"，而不是"平台的全长"。
- severity 按片段内最大偏离 z 分级：>5 critical / >4 high / >3 medium / else low
  （分数分级思想对齐参考项目，阈值抽成常量便于按数据分布重标定）。
"""

import hashlib
import time

# 偏离分级阈值（z-score）。z 无单位，只依赖分布形态，可按实测重新标定。
SEVERITY_CRITICAL = 5.0
SEVERITY_HIGH = 4.0
SEVERITY_MEDIUM = 3.0


def severity_for(z: float) -> str:
    """按最大偏离分数分级：z>5 critical / z>4 high / z>3 medium / else low。"""
    if z > SEVERITY_CRITICAL:
        return "critical"
    if z > SEVERITY_HIGH:
        return "high"
    if z > SEVERITY_MEDIUM:
        return "medium"
    return "low"


def _floor(mean: float) -> float:
    """数值地板：std 退到接近 0（干净基线）时用相对地板，避免除零。

    例如平线 2.0，某点突然到 20.0，若 std≈0 则 z 会无穷大；
    给一个相对地板让判定有限且可复现。
    """
    return max(abs(mean) * 0.15, 1e-6)


def trailing_stats(values, window: int = 10):
    """滞后滚动统计：第 i 点的 (mean, std) 由 values[max(0,i-window):i] 算出（不含 i）。

    返回两个与 values 等长的 list[float]。首点前面无数据 → 基线退化为自身。
    """
    n = len(values)
    mean = [0.0] * n
    std = [0.0] * n
    for i in range(n):
        seg = values[max(0, i - window):i] if i > 0 else [values[0]]
        m = sum(seg) / len(seg)
        var = sum((x - m) ** 2 for x in seg) / len(seg)
        mean[i] = m
        std[i] = var ** 0.5
    return mean, std


def detect_zscore(values, window: int = 10, sigma: float = 3.0) -> list:
    """3-Sigma：当前点相对滞后窗口的 z-score 超过 sigma 即异常（抓突刺）。"""
    mean, std = trailing_stats(values, window)
    out = []
    for i, v in enumerate(values):
        s = std[i] if std[i] > _floor(mean[i]) else _floor(mean[i])
        out.append(abs(v - mean[i]) / s >= sigma)
    return out


def detect_ewma(values, alpha: float = 0.3, k: float = 3.0) -> list:
    """EWMA 残差：当前点 vs 历史 EMA 基线（滞后），残差超过 k*std 即异常（抓趋势漂移）。"""
    out = []
    if not values:
        return out
    ema_mean = values[0]
    ema_var = 0.0
    for i, v in enumerate(values):
        if i == 0:
            out.append(False)
            continue
        std = ema_var ** 0.5 if ema_var > 0 else 0.0
        s = std if std > _floor(ema_mean) else _floor(ema_mean)
        out.append(abs(v - ema_mean) / s >= k)
        delta = v - ema_mean
        ema_mean = ema_mean + alpha * delta
        ema_var = (1 - alpha) * (ema_var + alpha * delta * delta)
    return out


def detect_mad(values, window: int = 10, threshold: float = 3.0) -> list:
    """滚动 MAD：相对滞后窗口中位数的稳健偏离（对野点不敏感）。"""
    out = []
    for i, v in enumerate(values):
        seg = values[max(0, i - window):i] if i > 0 else [values[0]]
        med = sorted(seg)[len(seg) // 2]
        mad = sorted(abs(x - med) for x in seg)[len(seg) // 2]
        s = mad if mad > _floor(med) else _floor(med)
        out.append(abs(v - med) / s >= threshold)
    return out


def vote_counts(detectors) -> list:
    """把多个检测器的 bool 序列逐点相加 → 每个点的投票数 list[int]。"""
    if not detectors:
        return []
    n = len(detectors[0])
    out = [0] * n
    for det in detectors:
        for i in range(n):
            if det[i]:
                out[i] += 1
    return out


def detect_segments(values, window: int = 10, sigma: float = 3.0,
                    alpha: float = 0.3, k: float = 3.0, threshold: float = 3.0,
                    min_votes: int = 2, min_gap: int = 3) -> list:
    """投票后把异常点合并成半开区间片段。

    Returns:
        [{"start", "end", "peak_z", "severity"}] —— start/end 为 values 下标，
        peak_z 取片段内滞后窗口 z-score 最大值，severity 由其分级。
    """
    counts = vote_counts([
        detect_zscore(values, window, sigma),
        detect_ewma(values, alpha, k),
        detect_mad(values, window, threshold),
    ])
    flagged = [c >= min_votes for c in counts]
    n = len(flagged)

    runs = []
    i = 0
    while i < n:
        if not flagged[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and flagged[j + 1]:
            j += 1
        runs.append([i, j + 1])
        i = j + 1

    merged = []
    for start, end in runs:
        if merged and start - merged[-1][1] <= min_gap:
            merged[-1][1] = end
        else:
            merged.append([start, end])

    mean, std = trailing_stats(values, window)
    z_arr = []
    for idx, v in enumerate(values):
        s = std[idx] if std[idx] > _floor(mean[idx]) else _floor(mean[idx])
        z_arr.append(abs(v - mean[idx]) / s if s > 0 else 0.0)

    segs = []
    for s, e in merged:
        peak = round(max(z_arr[s:e], default=0.0), 3)
        segs.append({"start": s, "end": e, "peak_z": peak, "severity": severity_for(peak)})
    return segs


class FingerprintWindow:
    """告警指纹去重：同一 key（如 服务+指标 标签）在窗口内重复命中只算一次。

    对齐参考项目 monitor_agent 的 AlertFingerprint 思想——防同一异常被重复上报成告警风暴。
    key 建议用 repr(sorted(labels.items()))；now 可注入以便确定性测试。
    """

    def __init__(self, window_seconds: float = 300.0):
        self._window = window_seconds
        self._seen: dict[str, float] = {}

    def _key(self, parts) -> str:
        if isinstance(parts, dict):
            parts = sorted(parts.items())
        else:
            parts = sorted(parts)
        return hashlib.md5(repr(parts).encode("utf-8")).hexdigest()

    def check_and_mark(self, parts, now: float | None = None) -> bool:
        """返回 True 表示窗口内重复（应抑制）；首次/超窗则记录并返回 False。"""
        now = time.time() if now is None else now
        key = self._key(parts)
        last = self._seen.get(key)
        if last is not None and now - last < self._window:
            return True
        self._seen[key] = now
        self._cleanup(now)
        return False

    def _cleanup(self, now: float) -> None:
        expired = [k for k, v in self._seen.items() if now - v >= self._window]
        for k in expired:
            del self._seen[k]
