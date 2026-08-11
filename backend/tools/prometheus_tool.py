"""Prometheus 查询工具 -- 执行 PromQL 查询时序指标"""

import re
import time
import httpx
from backend.config import settings


async def query_prometheus(promql: str) -> dict:
    """执行 PromQL 即时查询，返回当前值"""
    url = f"{settings.PROMETHEUS_URL}/api/v1/query"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, params={"query": promql})
        resp.raise_for_status()
        return resp.json()


async def query_prometheus_range(promql: str, start: str, end: str, step: str = "1m") -> dict:
    """执行 PromQL 范围查询，返回时间序列数据"""
    start = _resolve_time(start)
    end = _resolve_time(end)
    url = f"{settings.PROMETHEUS_URL}/api/v1/query_range"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, params={
            "query": promql,
            "start": start,
            "end": end,
            "step": step,
        })
        resp.raise_for_status()
        return resp.json()


def _resolve_time(ts: str) -> str:
    """Convert PromQL relative times like now-5m to Unix timestamps."""
    if ts in ("now", "now()"):
        return str(int(time.time()))
    m = re.match(r"now[()-]*(\d+)([smhd])", ts)
    if m:
        val, unit = int(m.group(1)), m.group(2)
        now = int(time.time())
        if unit == "s":
            return str(now - val)
        elif unit == "m":
            return str(now - val * 60)
        elif unit == "h":
            return str(now - val * 3600)
        elif unit == "d":
            return str(now - val * 86400)
    return ts


async def get_cpu_usage() -> dict:
    """获取 CPU 使用率 -- 错误由 BaseTool 统一处理"""
    return await query_prometheus(
        "100 - (avg by (instance) (rate(node_cpu_seconds_total{mode='idle'}[5m])) * 100)"
    )


async def get_memory_usage() -> dict:
    """获取内存使用率 -- 错误由 BaseTool 统一处理"""
    return await query_prometheus(
        "(1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)) * 100"
    )
