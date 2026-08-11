"""Loki 日志查询工具 —— 执行 LogQL 查询日志"""

import time
import httpx
from backend.config import settings


async def query_loki(logql: str, limit: int = 100) -> dict:
    """查询 Loki 日志"""
    url = f"{settings.LOKI_URL}/loki/api/v1/query_range"
    now_ns = int(time.time() * 1e9)
    params = {
        "query": logql,
        "limit": limit,
        "start": str(now_ns - int(24 * 3600 * 1e9)),  # 24h ago（mock 日志推入后不过早过期）
        "end": str(now_ns),
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        return resp.json()


async def query_error_logs(service: str = "", limit: int = 50) -> dict:
    """查询错误日志（LogQL 正则行过滤；Loki 的 RE2 不支持 (?i)，故枚举常见大小写）"""
    # 注意：不能用 `|= "error" or |= "ERROR"` —— LogQL 的 or 两侧必须是完整 selector，
    # 且裸 {} 是非法 selector。用 `|~` 正则做大小写不敏感匹配。
    selector = f'{{app="{service}"}}' if service else '{app=~".+"}'
    logql = f'{selector} |~ "error|Error|ERROR|exception|Exception|panic|Panic"'
    return await query_loki(logql, limit)
