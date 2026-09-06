"""告警工具测试 —— 本地模拟告警数据源（local_file 模式）。

覆盖：
1. get_active_alerts：无过滤返回全部活跃告警、按服务过滤、幻觉服务名返回空
2. get_alerts_by_service：活跃+历史合并、新→旧排序、幻觉服务名返回空
3. 数据文件缺失 → error 结构（不崩）
4. 相对时间换算：startsAt 是 ISO 且位于"现在"附近（模拟数据不过期）
"""

import asyncio

import backend.tools.alertmanager_tool as am


async def _active(service=""):
    return await am.get_active_alerts(service)


async def _by_service(service):
    return await am.get_alerts_by_service(service)


def test_active_alerts_returns_all_when_no_service():
    r = asyncio.run(_active())
    assert r["count"] >= 4
    assert all(a["status"] == "firing" for a in r["alerts"])


def test_active_alerts_filters_by_service():
    r = asyncio.run(_active("inventory-service"))
    assert r["count"] == 2
    assert all(a["service"] == "inventory-service" for a in r["alerts"])


def test_active_alerts_accepts_abbreviated_service():
    """缺 -service 后缀的服务名过 normalize 补全后命中（对齐校验屏障三档归一化）"""
    r = asyncio.run(_active("inventory"))
    assert r["count"] == 2


def test_active_alerts_hallucinated_service_returns_empty():
    """幻觉服务名归一化不中 → 返回空，绝不回退成返回全部（防污染排查链）"""
    r = asyncio.run(_active("不存在的服务XYZ"))
    assert r["count"] == 0 and r["alerts"] == []


def test_alerts_by_service_merges_active_and_history_sorted():
    r = asyncio.run(_by_service("inventory-service"))
    assert r["count"] == 4  # 2 active + 2 history
    # 新→旧排序：startsAt 倒序（首个是最近的活跃告警）
    starts = [a["startsAt"] for a in r["alerts"]]
    assert starts == sorted(starts, reverse=True)


def test_alerts_by_service_hallucinated_returns_empty():
    r = asyncio.run(_by_service("不存在服务XYZ"))
    assert r["count"] == 0 and r["alerts"] == []


def test_alerts_file_missing_returns_error(monkeypatch):
    monkeypatch.setattr(am, "_ALERTS_FILE", am.Path("nonexistent/alerts.json"))
    r = asyncio.run(_active())
    assert "error" in r


def test_starts_at_is_recent_iso(monkeypatch):
    """相对时间换算：startsAt 必须是 ISO 且距离 now 不超过 2 小时（模拟数据不过期）"""
    import datetime as dt
    r = asyncio.run(_active())
    now = dt.datetime.now(dt.timezone.utc)
    for a in r["alerts"]:
        starts = dt.datetime.fromisoformat(a["startsAt"])
        assert (now - starts).total_seconds() < 7200, f"告警数据过期: {a}"
