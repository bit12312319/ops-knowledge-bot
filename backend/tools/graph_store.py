"""服务依赖图 —— 确定性影响面/传播链/候选分析（内存实现，可切换 Neo4j 真库）。

分工红线（防"两个大脑"）：图只输出确定性事实——
- upstream_candidates：某服务依赖谁（可疑候选，谁可能拖垮它）
- downstream_impact   ：谁（传递地）依赖它（受影响面 / 爆炸半径）
- propagation_path    ：一条受影响的传播链
根因与结论裁决始终在 LLM；本模块不下"根因"判断。

数据来源：backend/data/topology.json（13 服务 / 约 18 条 depends_on 边）。
语义约定：边 a.depends_on → b 表示 a 调用 b；b 故障会沿反向（调用方）传播。
"""
import json
import pathlib

_TOPOLOGY_PATH = pathlib.Path(__file__).resolve().parents[1] / "data" / "topology.json"


def _load_topology() -> tuple[dict, list]:
    """返回 (forward 邻接表 name→set(depends_on), 全部节点名列表)。"""
    with open(_TOPOLOGY_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    forward: dict[str, set] = {}
    nodes: list[str] = []
    for svc in data.get("services", []):
        name = svc["name"]
        nodes.append(name)
        forward[name] = set(svc.get("depends_on") or [])
    return forward, nodes


class TopologyGraph:
    """内存依赖图。接口与 Neo4j 分支对齐，上层无感。"""

    def __init__(self) -> None:
        forward, nodes = _load_topology()
        self._forward = forward
        self.nodes = nodes
        self._reverse: dict[str, set] = {n: set() for n in nodes}
        for a, deps in forward.items():
            for b in deps:
                if b in self._reverse:
                    self._reverse[b].add(a)
        self.backend = "memory"

    # -- BFS 工具 ---------------------------------------------------------
    @staticmethod
    def _bfs(start: str, adj: dict, hops: int = 6) -> list:
        seen = {start}
        frontier = [start]
        order: list[str] = []
        for _ in range(hops):
            nxt: list[str] = []
            for node in frontier:
                for nbr in adj.get(node, ()):  # depends_on 通常指向库里服务，容忍未注册名
                    if nbr in seen:
                        continue
                    seen.add(nbr)
                    order.append(nbr)
                    nxt.append(nbr)
            if not nxt:
                break
            frontier = nxt
        return order

    def upstream_candidates(self, service: str, hops: int = 6) -> list:
        """service 依赖谁（含多跳）→ 可疑候选（谁可能拖垮它）。"""
        return self._bfs(service, self._forward, hops)

    def downstream_impact(self, service: str, hops: int = 6) -> list:
        """谁传递地调用 service → 受影响面（爆炸半径）。"""
        return self._bfs(service, self._reverse, hops)

    def propagation_path(self, service: str) -> list:
        """从 service 出发沿受影响方向挑一条最远链（BFS 双亲回溯）。"""
        if service not in self._forward:
            return [service]
        parent = {service: None}
        frontier = [service]
        last = service
        for _ in range(6):
            nxt = []
            for node in frontier:
                for nbr in self._reverse.get(node, ()):
                    if nbr in parent:
                        continue
                    parent[nbr] = node
                    nxt.append(nbr)
                    last = nbr
            if not nxt:
                break
            frontier = nxt
        chain = [last]
        while parent.get(chain[-1]) is not None:
            chain.append(parent[chain[-1]])
        return chain[::-1]


# 模块级单例（懒加载）
_GRAPH: TopologyGraph | None = None


def get_graph() -> TopologyGraph:
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = TopologyGraph()
    return _GRAPH


def analyze_impact(service: str) -> dict:
    """统一出口：给定故障服务 → 上游候选 / 下游影响面 / 传播链 / blast。

    供 analyze_service_impact 工具与 HITL 爆炸半径复用。
    """
    g = get_graph()
    upstream = g.upstream_candidates(service)
    downstream = g.downstream_impact(service)
    return {
        "service": service,
        "known": service in g.nodes,
        "upstream": upstream,
        "downstream": downstream,
        "blast": len(downstream),
        "path": g.propagation_path(service),
        "backend": g.backend,
    }
