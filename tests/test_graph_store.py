"""WS-B 服务依赖图（内存）影响面/传播链 + analyze_service_impact 工具注册 测试。"""

from backend.tools.graph_store import TopologyGraph, analyze_impact
from backend.tools.registry import registry, TOPOLOGY_TOOLS


def test_graph_loads_real_topology():
    g = TopologyGraph()
    assert len(g.nodes) == 13
    assert "gateway" in g.nodes and "mysql-inventory" in g.nodes


def test_upstream_candidates_of_gateway():
    g = TopologyGraph()
    up = g.upstream_candidates("gateway")
    for svc in ("payment-service", "order-service", "inventory-service", "user-service"):
        assert svc in up  # gateway 依赖的（其可疑候选）


def test_inventory_upstream_includes_its_mysql():
    g = TopologyGraph()
    assert "mysql-inventory" in g.upstream_candidates("inventory-service")


def test_inventory_downstream_includes_gateway():
    g = TopologyGraph()
    down = g.downstream_impact("inventory-service")
    assert "gateway" in down  # gateway 调用 inventory → inventory 故障波及 gateway


def test_analyze_impact_shape():
    r = analyze_impact("inventory-service")
    assert r["known"] is True
    assert r["backend"] == "memory"
    assert r["service"] == "inventory-service"
    assert isinstance(r["upstream"], list) and isinstance(r["downstream"], list)
    assert r["blast"] == len(r["downstream"]) > 0
    assert isinstance(r["path"], list) and r["path"][0] == "inventory-service"


def test_analyze_impact_unknown_service_degrades_cleanly():
    r = analyze_impact("not-a-service")
    assert r["known"] is False
    assert r["upstream"] == [] and r["downstream"] == []
    assert r["blast"] == 0
    assert r["path"] == ["not-a-service"]


def test_tool_registered_readonly_and_in_topology_tools():
    assert "analyze_service_impact" in registry
    assert registry.get("analyze_service_impact").dangerous is False
    names = [t.name for t in TOPOLOGY_TOOLS]
    assert "analyze_service_impact" in names
