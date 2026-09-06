"""告警工具 -- 加载模拟告警中心数据（Alertmanager v2 alerts 简化结构，本地 JSON）。

面试/简历点：第 7 个 Worker（告警分析）的数据源。仿 topology_tool 的 local_file 模式，
服务名对齐 topology.json。时间用相对分钟数 minutes_ago 存储，读取时换算 ISO——
保证模拟告警永远落在查询窗口内不过期（仿 github_tool 的 hours_ago 模式）。
不加 mock 开关：数据本身就是模拟（与 topology 同类），不像 github_tool 有真实 API 路径。
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.supervisor.service_registry import normalize_service_name

_ALERTS_FILE = Path(__file__).parent.parent / "data" / "alerts.json"


def _iso_from_minutes_ago(minutes: int) -> str:
    """相对分钟数 → UTC ISO 时间（读取时换算，保证模拟数据不过期）。"""
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


def _resolve_times(alert: dict) -> dict:
    """把 minutes_ago / ended_minutes_ago 换算成 ISO 时间（startsAt / endsAt）。"""
    out = dict(alert)
    if "minutes_ago" in out:
        out["startsAt"] = _iso_from_minutes_ago(out.pop("minutes_ago"))
    if "ended_minutes_ago" in out:
        out["endsAt"] = _iso_from_minutes_ago(out.pop("ended_minutes_ago"))
    return out


def _load_alerts() -> dict:
    """读取告警数据，返回 {active_alerts: [...], alert_history: [...]}；文件缺失返回 error。"""
    try:
        with open(_ALERTS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"error": "告警数据文件不存在"}


def _filter_by_service(items: list[dict], service: str) -> list[dict]:
    """按服务名过滤（已 normalize 的规范名）；service 为空返回全部。"""
    if not service:
        return items
    return [a for a in items if a.get("service", "").lower() == service]


def _resolve_service(service: str) -> str:
    """服务名归一化；调用方传了 service 但未命中注册表 → 返回空（工具上层据此返回空结果）。

    关键：幻觉服务名（"不存在XYZ"）归一化不中 → 返回空，绝不回退成"不过滤返回全部"——
    否则 LLM 幻觉的服务名会把整库告警都拉回来污染排查链（对齐信号校验屏障的防幻觉哲学）。
    """
    if not service:
        return ""
    return normalize_service_name(service) or ""


async def get_active_alerts(service: str = "") -> dict:
    """获取当前活跃告警（firing）列表，可按服务名过滤。

    service 留空 → 返回全部活跃告警；service 非空先 normalize 归一化，
    匹配不上返回空（不硬猜，防幻觉服务名污染）。
    """
    data = _load_alerts()
    if "error" in data:
        return data
    normalized = normalize_service_name(service) if service else ""
    if service and not normalized:
        return {"count": 0, "alerts": [], "note": "服务名未命中注册表"}
    alerts = _filter_by_service(data.get("active_alerts", []), normalized)
    return {"count": len(alerts), "alerts": [_resolve_times(a) for a in alerts]}


async def get_alerts_by_service(service: str) -> dict:
    """查询指定服务的全部告警记录（活跃 + 历史，新→旧）。

    用于区分"当前正在触发" vs "历史反复出现"：同一服务反复告警是重要信号。
    服务名未命中注册表 → 返回空（防幻觉污染）。
    """
    data = _load_alerts()
    if "error" in data:
        return data
    service = _resolve_service(service)
    if not service:
        return {"count": 0, "service": service, "alerts": [], "note": "服务名未命中注册表"}
    active = _filter_by_service(data.get("active_alerts", []), service)
    history = _filter_by_service(data.get("alert_history", []), service)
    all_alerts = [_resolve_times(a) for a in active + history]
    # 新→旧排序：startsAt 晚的在前（历史里 minutes_ago 大的 = 更早，已换算 ISO 可直接字符串倒序）
    all_alerts.sort(key=lambda a: a.get("startsAt", ""), reverse=True)
    return {"count": len(all_alerts), "service": service, "alerts": all_alerts}
