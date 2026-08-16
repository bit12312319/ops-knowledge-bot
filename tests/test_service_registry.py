"""服务注册表归一化测试 —— 信号校验屏障的核心逻辑。

对应面试/简历点：LLM 提取的服务名在写回 State 前过已知服务注册表校验，
精确接受 / 模糊归一化 / 不匹配降级为 None，防止幻觉服务名污染排查链。
"""

from backend.supervisor.service_registry import get_known_services, normalize_service_name


def test_registry_contains_all_topology_services():
    """注册表应覆盖 topology.json 的全部服务名（含基础设施 mysql-*/redis-cache）。"""
    known = get_known_services()
    for svc in (
        "gateway",
        "payment-service",
        "inventory-service",
        "order-service",
        "user-service",
        "warehouse-service",
        "notification-service",
        "mysql-payments",
        "mysql-inventory",
        "mysql-orders",
        "mysql-users",
        "mysql-warehouse",
        "redis-cache",
    ):
        assert svc in known, f"注册表缺少 {svc}"


def test_exact_match_accepted():
    """精确匹配的服务名原样接受。"""
    assert normalize_service_name("inventory-service") == "inventory-service"


def test_exact_match_case_insensitive():
    """大小写不同的同服务名归一化为注册表小写形式。"""
    assert normalize_service_name("Inventory-Service") == "inventory-service"


def test_short_name_appended_with_service_suffix():
    """缺 -service 后缀的短名补全后接受（日志写 inventory、拓扑叫 inventory-service）。"""
    assert normalize_service_name("inventory") == "inventory-service"


def test_space_normalized_to_dash():
    """空格分隔的服务名转横线后接受（mysql payments → mysql-payments）。"""
    assert normalize_service_name("mysql payments") == "mysql-payments"


def test_unknown_service_degraded_to_none():
    """注册表外服务名（LLM 幻觉）→ 返回 None，信号降级不写 State。"""
    assert normalize_service_name("foo-service") is None
    assert normalize_service_name("nonexistent-service") is None


def test_empty_or_none_degraded_to_none():
    """空字符串 / None → 返回 None，不尝试匹配。"""
    assert normalize_service_name(None) is None
    assert normalize_service_name("") is None
