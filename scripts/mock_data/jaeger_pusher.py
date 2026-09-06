"""向 Jaeger 推送 trace span 数据，使用 OTLP/HTTP 协议

Jaeger 在 4318 端口监听 OTLP/HTTP，接口为 POST /v1/traces
"""

import uuid
import httpx

JAEGER_OTLP_URL = "http://localhost:4318/v1/traces"


def _rand_hex(n_bytes: int) -> str:
    """Generate random hex string of given byte length."""
    return uuid.uuid4().hex[: n_bytes * 2]


def push_trace(
    service_name: str,
    spans: list[dict],
    trace_id: str | None = None,
) -> bool:
    """通过 OTLP/HTTP 协议向 Jaeger 推送一条链路追踪（Trace）。

    Args:
        service_name: 服务名称
        spans: Span 字典列表，每个字典包含以下键：
            - span_name (str): 操作名称
            - start_ns (int): 开始时间（纳秒）
            - duration_ns (int): 持续时间（纳秒）
            - parent_span_id (str | None): 父 Span 的十六进制 ID
            - status_code (int): 状态码，0=未设置，1=正常，2=错误
            - attributes (dict | None): Span 属性（键值对）
        trace_id: 可选，Trace ID，若不提供则自动生成

    Returns:
        推送成功（HTTP 200）返回 True，否则返回 False。
    """
    trace_id = trace_id or _rand_hex(16)

    otlp_spans = []
    for s in spans:
        span_id = _rand_hex(8)
        otlp_span = {
            "traceId": trace_id,
            "spanId": span_id,
            "name": s["span_name"],
            "kind": 2,
            "startTimeUnixNano": str(s["start_ns"]),
            "endTimeUnixNano": str(s["start_ns"] + s["duration_ns"]),
        }
        if s.get("parent_span_id"):
            otlp_span["parentSpanId"] = s["parent_span_id"]
        if s.get("status_code"):
            otlp_span["status"] = {"code": s["status_code"]}
        if s.get("attributes"):
            otlp_span["attributes"] = [
                {"key": k, "value": {"stringValue": str(v)}}
                for k, v in s["attributes"].items()
            ]
        otlp_spans.append(otlp_span)

    payload = {
        "resourceSpans": [{
            "resource": {
                "attributes": [
                    {"key": "service.name", "value": {"stringValue": service_name}}
                ]
            },
            "scopeSpans": [{
                "scope": {"name": "mock-generator"},
                "spans": otlp_spans,
            }],
        }]
    }

    try:
        resp = httpx.post(
            JAEGER_OTLP_URL,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=10.0,
        )
        return resp.status_code == 200
    except Exception:
        return False
