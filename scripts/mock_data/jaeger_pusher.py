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
    """Push a trace to Jaeger via OTLP/HTTP.

    Args:
        service_name: Service name
        spans: List of span dicts with keys:
            - span_name (str): operation name
            - start_ns (int): start time in nanoseconds
            - duration_ns (int): duration in nanoseconds
            - parent_span_id (str | None): parent span hex ID
            - status_code (int): 0=unset, 1=ok, 2=error
            - attributes (dict | None): span attributes
        trace_id: Optional trace ID, auto-generated if omitted

    Returns:
        True if push succeeded (HTTP 200), False otherwise.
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
