"""Jaeger 链路追踪工具 -- 封装 Jaeger HTTP API 查询"""

import httpx
from backend.config import settings


async def search_traces(service: str, limit: int = 20) -> dict:
    """查询指定服务的 trace（HTTP API 端口 16686）"""
    url = f"{settings.JAEGER_URL}/api/traces"
    # lookback 24h：mock trace 推入后不会 1 小时就过期
    params = {"service": service, "limit": limit, "lookback": "24h"}
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        return resp.json()


async def get_trace_detail(trace_id: str) -> dict:
    """获取指定 trace 的详细信息"""
    url = f"{settings.JAEGER_URL}/api/traces/{trace_id}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        return resp.json()
