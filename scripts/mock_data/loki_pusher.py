"""通过 HTTP Push API 向 Loki 推送模拟日志行。

Loki Push API: POST /loki/api/v1/push
Payload 格式: {"streams": [{"stream": {标签...}, "values": [[时间戳纳秒, 日志行], ...]}]}
时间戳为纳秒级 epoch 整数。
"""

import time
import httpx

LOKI_PUSH_URL = "http://localhost:3100/loki/api/v1/push"


def push_logs(
    app: str,
    log_lines: list[tuple[int, str]],
    extra_labels: dict[str, str] | None = None,
) -> bool:
    """向 Loki 推送一批日志行。

    Args:
        app: 服务名称（对应 label `app`）
        log_lines: (timestamp_ns, log_message) 元组列表
        extra_labels: 额外的 label 键值对，例如 {"level": "error"}

    Returns:
        推送成功返回 True（HTTP 204），否则返回 False。
    """
    labels = {"app": app}
    if extra_labels:
        labels.update(extra_labels)

    payload = {
        "streams": [
            {
                "stream": labels,
                "values": [[str(ts), line] for ts, line in log_lines],
            }
        ]
    }

    resp = httpx.post(LOKI_PUSH_URL, json=payload, timeout=10.0)
    return resp.status_code == 204


def ns_now() -> int:
    """当前时间的纳秒级 epoch 时间戳。"""
    return int(time.time() * 1_000_000_000)


def ns_from_now(offset_seconds: int) -> int:
    """基于当前时间的偏移纳秒时间戳。

    使用负值生成过去的时间戳，确保日志落在
    Loki 默认查询窗口内。
    """
    return ns_now() + offset_seconds * 1_000_000_000
