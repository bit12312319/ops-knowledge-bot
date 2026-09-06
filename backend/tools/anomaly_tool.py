"""backend/tools/anomaly_tool.py

Prometheus 范围数据上的确定性异常检测工具：
拉一条/多条时序 → 三算法投票 → 输出结构化异常片段（时间戳 + HH:MM-HH:MM + severity），
同一指纹窗口内重复命中自动抑制（防告警刷屏）。

供 metrics agent 在排查时先拿"算法判定的时间窗/严重度"，再解释原因——
异常窗口不再靠 LLM 肉眼猜。severity 与 dedup 由代码确定性给出。
"""
import time

from backend.tools.prometheus_tool import query_prometheus_range
from backend.tools.anomaly_detection import detect_segments, FingerprintWindow

# 模块级指纹窗口：多次工具调用共享（300s 内同服务同指标重复异常只报一次）。
_FINGERPRINT = FingerprintWindow(window_seconds=300.0)


def parse_range_result(data: dict) -> list:
    """把 Prometheus query_range JSON 解析成内部向量。

    Returns:
        [{"labels": dict, "points": [(ts:int, val:float), ...]}, ...]
    """
    vectors = []
    for item in (data.get("data") or {}).get("result", []):
        labels = item.get("metric") or {}
        points = []
        for ts, val in item.get("values") or []:
            try:
                points.append((int(float(ts)), float(val)))
            except (TypeError, ValueError):
                continue  # 单点解析失败跳过，不炸整条
        vectors.append({"labels": labels, "points": points})
    return vectors


def _window_label(ts: int) -> str:
    """epoch 秒 → HH:MM（本地时间），供 LLM 转写为 HH:MM-HH:MM 信号。"""
    return time.strftime("%H:%M", time.localtime(ts))


def analyze_vectors(vectors: list, window: int = 8,
                    fingerprint: FingerprintWindow | None = None) -> list:
    """对每个向量跑三算法投票检测，输出结构化结果（含 severity 与指纹去重）。

    Args:
        vectors: parse_range_result 的输出
        window: 滞后窗口采样点数（按 step 换算时间跨度）
        fingerprint: 传入则做指纹去重（重复命中置 anomalous=False 并标 suppressed）

    Returns:
        [{"service","anomalous","segments","count","dedup","suppressed"}]
        segments: [{"start_ts","end_ts","start_time","end_time","peak_z","severity"}]
    """
    out = []
    for vec in vectors:
        labels = vec["labels"]
        service = labels.get("app") or labels.get("service") or labels.get("__name__") or "unknown"
        points = vec["points"]
        values = [v for (_t, v) in points]
        segs = []
        if len(values) >= 6:  # 点太少不判，避免冷启动误报
            for s in detect_segments(values, window=window):
                i0, i1 = s["start"], s["end"]
                i1 = min(i1, len(points) - 1)
                ts0 = points[i0][0] if points else 0
                ts1 = points[i1][0] if points else 0
                segs.append({
                    "start_ts": ts0, "end_ts": ts1,
                    "start_time": _window_label(ts0), "end_time": _window_label(ts1),
                    "peak_z": s["peak_z"], "severity": s["severity"],
                })
        dedup = False
        suppressed = None
        if segs and fingerprint is not None:
            if fingerprint.check_and_mark(labels.items()):
                dedup = True
                suppressed = "duplicate"
                segs = []
        out.append({
            "service": service,
            "anomalous": bool(segs),
            "segments": segs,
            "count": len(segs),
            "dedup": dedup,
            "suppressed": suppressed,
        })
    return out


async def detect_metric_anomaly(promql: str, start: str = "now-2h",
                                end: str = "now", step: str = "1m") -> dict:
    """工具入口：执行范围查询 + 异常检测，返回结构化结果（供 @tool_action 包装）。

    start/end/step 复用 prometheus_tool 的时间解析（支持 now-2h 这类相对时间）。
    模块级指纹窗口对重复调用做告警收敛。
    """
    data = await query_prometheus_range(promql, start, end, step)
    vectors = parse_range_result(data)
    analyzed = analyze_vectors(vectors, fingerprint=_FINGERPRINT)
    return {
        "query": promql,
        "window": f"{start} ~ {end} step={step}",
        "series": analyzed,
        "summary": [
            f"{a['service']}: {'异常' if a['anomalous'] else ('重复抑制' if a['dedup'] else '正常')}"
            for a in analyzed
        ],
    }
