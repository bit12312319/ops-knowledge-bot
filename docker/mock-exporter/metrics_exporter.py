"""Mock 指标导出器 —— 为模拟运维故障提供 Prometheus 指标数据。

背景：真实 Prometheus 只抓取 node-exporter（宿主机指标），没有 `app="inventory-service"`
这类服务级标签。metrics agent 去查服务级指标永远是空的。这个导出器补齐缺口：
它暴露一套"模拟微服务"的完整指标（CPU/内存/GC/延迟/错误率），并叠加当前激活的故障场景，
让 agent 在排查 case_001（OOM）/ case_002（CPU 飙升）等案例时能查到与日志/链路一致的指标证据。

用法：
- 本地调试: python docker/mock-exporter/metrics_exporter.py  （默认端口 9600）
- Docker: docker compose up -d mock_exporter（Dockerfile 已配好）
- Prometheus 抓取: prometheus.yml 加 static_configs target "mock_exporter:9600"

设计要点：
- 场景驱动：SCENARIOS 是"当前模拟世界里正在发生的故障"列表，每项定义哪个服务、什么指标异常。
  换故障 = 改配置，不用改代码（后续可扩展 磁盘满/网络超时/服务 Crash 等类别）。
- Gauge 直接暴露配置值；Counter 按"故障速率"随时间单调递增，让 rate() 查询有意义。
- 指标名/标签对齐 metrics agent 实际会查询的 PromQL（app= 标签约定，见 METRICS_SYSTEM_PROMPT）。
"""

import http.server
import time
from typing import Dict, Tuple

PORT = 9600

# 模拟世界里的应用服务（对齐 backend/data/topology.json）
SERVICES = [
    "gateway",
    "payment-service",
    "order-service",
    "inventory-service",
    "warehouse-service",
    "notification-service",
    "user-service",
]

# 服务正常状态下的基线指标
BASELINE = {
    "cpu_percent": 22.0,        # CPU 使用率 %
    "memory_percent": 42.0,     # 内存使用率 %
    "memory_bytes": 1.2e9,      # 内存用量（字节）
    "http_p99_ms": 180.0,       # p99 延迟（毫秒）
    "error_rate": 0.01,         # 错误率（500/总请求）
    "gc_per_sec": 0.02,         # GC 暂停次数 / 秒
    "rps": 50.0,                # 每秒请求数
}

# 活跃故障场景（模拟世界里"正在发生"的事件）。
# category 预留：oom / cpu / network_timeout / crash / disk_io —— 未来扩展直接加配置。
# case_001: inventory-service 全量加载 OOM（CLAUDE.md Demo 场景）
# case_002: 第三方支付渠道变慢 → payment-service CPU 飙升至 95%
SCENARIOS = [
    {
        "category": "oom",
        "service": "inventory-service",
        "cpu_percent": 85.0,
        "memory_percent": 96.0,
        "memory_bytes": 4.9e9,
        "http_p99_ms": 4800.0,
        "error_rate": 0.15,
        "gc_per_sec": 2.5,
        "rps": 120.0,
    },
    {
        "category": "cpu",
        "service": "payment-service",
        "cpu_percent": 95.0,
        "memory_percent": 58.0,
        "memory_bytes": 1.8e9,
        "http_p99_ms": 1200.0,
        "error_rate": 0.08,
        "gc_per_sec": 0.5,
        "rps": 200.0,
    },
]

# p99 直方图桶（秒）+ 每桶累计请求占比（CDF）。
# histogram_quantile(0.99, rate(bucket[5m])) 会在这个分布里插值出接近场景 p99 的值。
# case_001 p99=4.8s → 5.0s 桶累计 0.99，2.0s 桶累计 0.94 → 0.99 分位落在 ~4.8s。
HIST_BUCKETS = [0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0]
CDF = [0.10, 0.30, 0.60, 0.80, 0.88, 0.94, 0.99, 0.995, 1.0]


def _scenario_for(service: str) -> dict | None:
    return next((s for s in SCENARIOS if s["service"] == service), None)


# 时间演化：故障场景相对 exporter 启动时刻的 onset/duration/ramp（秒）。
# Prometheus 每 15s 抓一次 → 会累积出"基线→爬升→平台→回落"的真实曲线。
_START = time.time()
_RAMP_SECONDS = 60.0


def episode_weight(elapsed: float, onset: float, duration: float, ramp: float = 60.0) -> float:
    """elapsed 秒处该场景的"故障强度"权重 ∈ [0,1]。

    - elapsed < onset                 → 0（故障未开始）
    - onset..onset+ramp               → 0→1 线性爬升
    - onset+ramp..onset+duration      → 1（平台）
    - onset+duration..+ramp 后        → 1→0 线性回落
    """
    if elapsed < onset:
        return 0.0
    rise = min(1.0, (elapsed - onset) / ramp) if ramp > 0 else 1.0
    if elapsed >= onset + duration + ramp:
        return 0.0
    if elapsed > onset + duration:
        fall = 1.0 - (elapsed - (onset + duration)) / ramp
        return max(0.0, min(rise, fall))
    return rise


def blend_values(base: dict, fault: dict, weight: float) -> dict:
    """按 weight 把故障值插值回基线：v = base + (fault - base) * weight。

    只在 fault 出现的指标上插值，其余指标保持基线。
    """
    out = dict(base)
    for key in ("cpu_percent", "memory_percent", "memory_bytes", "http_p99_ms",
                "error_rate", "gc_per_sec", "rps"):
        if key in fault:
            out[key] = base[key] + (fault[key] - base[key]) * weight
    return out


def _profile(service: str) -> dict:
    """该服务的指标画像 = 基线 + 时间演化的激活场景覆盖。

    场景时间字段（秒，可选）：onset_minutes（启动后第几分钟爆发，默认 0）、
    duration_minutes（持续多久，默认 60）。ramp 固定 60s，让爬升/回落平滑。
    """
    sc = _scenario_for(service)
    if sc is None:
        return dict(BASELINE)
    elapsed = time.time() - _START
    onset = sc.get("onset_minutes", 0) * 60.0
    duration = sc.get("duration_minutes", 60) * 60.0
    weight = episode_weight(elapsed, onset, duration, ramp=_RAMP_SECONDS)
    fault = {k: sc[k] for k in ("cpu_percent", "memory_percent", "memory_bytes",
                                "http_p99_ms", "error_rate", "gc_per_sec", "rps") if k in sc}
    return blend_values(BASELINE, fault, weight)


class CounterState:
    """单调递增计数器：value += rate * elapsed。rate() 查询才有意义。"""

    def __init__(self):
        self._state: Dict[str, Tuple[float, float]] = {}  # key -> (value, last_ts)

    def value(self, key: str, rate: float) -> float:
        now = time.time()
        prev, last_ts = self._state.get(key, (0.0, now))
        # 首次采样（或时间倒退）不累计
        if last_ts > 0:
            delta = max(0.0, now - last_ts)
            prev += rate * delta
        self._state[key] = (prev, now)
        return prev


_COUNTERS = CounterState()


def _metrics_text() -> str:
    lines: list[str] = []

    def gauge(name: str, help_: str, labels: str, value: float):
        lines.append(f"# HELP {name} {help_}")
        lines.append(f"# TYPE {name} gauge")
        lines.append(f"{name}{{{labels}}} {value:.4g}")

    def counter(name: str, help_: str, labels: str, rate: float, key: str):
        lines.append(f"# HELP {name} {help_}")
        lines.append(f"# TYPE {name} counter")
        lines.append(f"{name}{{{labels}}} {_COUNTERS.value(key, rate):.4g}")

    for svc in SERVICES:
        p = _profile(svc)
        app = f'app="{svc}"'

        # ---- gauge ----
        gauge("up", "Target up", app, 1)
        gauge("app_cpu_usage_percent", "CPU 使用率（%）", app, p["cpu_percent"])
        gauge("app_memory_usage_percent", "内存使用率（%）", app, p["memory_percent"])
        gauge("app_memory_usage_bytes", "内存使用量（字节）", app, p["memory_bytes"])
        gauge("process_resident_memory_bytes", "进程常驻内存（字节）", app, p["memory_bytes"])
        gauge("app_disk_usage_percent", "磁盘使用率（%），基线占位", app, 55.0)

        # ---- counter（按故障速率单调递增）----
        # CPU 累计时间：rate(container_cpu_usage_seconds_total[5m]) * 100 ≈ cpu_percent
        cpu_seconds_rate = p["cpu_percent"] / 100.0
        counter("container_cpu_usage_seconds_total", "容器累计 CPU 时间（秒）", app, cpu_seconds_rate, f"cpu_sec|{svc}")
        counter("process_cpu_seconds_total", "进程累计 CPU 时间（秒）", app, cpu_seconds_rate, f"proc_cpu|{svc}")
        counter("jvm_gc_pause_seconds_count", "GC 暂停次数", app, p["gc_per_sec"], f"gc|{svc}")
        counter("jvm_gc_collection_seconds_count", "Full GC 次数", f'{app},gc="Full GC"', p["gc_per_sec"] * 0.3, f"fullgc|{svc}")

        # HTTP 请求 + 错误（error_rate 决定 500 占比）
        ok_rps = p["rps"] * (1 - p["error_rate"])
        err_rps = p["rps"] * p["error_rate"]
        counter("http_requests_total", "HTTP 请求总数", f'{app},status="200"', ok_rps, f"req200|{svc}")
        counter("http_requests_total", "HTTP 请求总数", f'{app},status="500"', err_rps, f"req500|{svc}")

        # 延迟直方图：每桶累计请求占比，counter 以 rps * CDF 递增
        lines.append("# HELP http_request_duration_seconds_bucket 请求耗时直方图（秒）")
        lines.append("# TYPE http_request_duration_seconds_bucket counter")
        for le, cdf in zip(HIST_BUCKETS, CDF):
            lines.append(
                f'http_request_duration_seconds_bucket{{{app},le="{le}"}} '
                f"{_COUNTERS.value(f'hb|{svc}|{le}', p['rps'] * cdf):.4g}"
            )
        lines.append(f'http_request_duration_seconds_bucket{{{app},le="+Inf"}} {_COUNTERS.value(f"hb|{svc}|inf", p["rps"]):.4g}')

    return "\n".join(lines) + "\n"


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/metrics", "/"):
            body = _metrics_text().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, fmt, *args):
        pass  # 静默，避免刷屏


def main():
    print(f"mock metrics exporter listening on :{PORT}", flush=True)
    http.server.HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
