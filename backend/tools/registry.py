"""工具注册表 -- ToolRegistry 统一管理工具的注册、分组与导出"""

from __future__ import annotations

from langchain_core.tools import StructuredTool
from mcp.types import Tool as McpTool

from backend.tools.prometheus_tool import (
    query_prometheus, query_prometheus_range,
    get_cpu_usage, get_memory_usage,
)
from backend.tools.anomaly_tool import detect_metric_anomaly
from backend.tools.graph_store import analyze_impact
from backend.tools.loki_tool import query_loki, query_error_logs
from backend.tools.jaeger_tool import search_traces, get_trace_detail
from backend.tools.github_tool import get_recent_commits, get_recent_releases
from backend.tools.chroma_tool import search_history_cases
from backend.tools.topology_tool import load_topology
from backend.tools.alertmanager_tool import get_active_alerts, get_alerts_by_service
from backend.tools.deployment_tool import (
    _clear_cache, _scale_service, _restart_service, _rollback_service,
)
from backend.tools.base import BaseTool, tool_action


# ============================================================================
# 工具定义（@tool_action 装饰器）
# ============================================================================

@tool_action(name="get_cpu_usage", description="获取当前 CPU 使用率（所有核心）")
async def _get_cpu_usage() -> dict:
    return await get_cpu_usage()


@tool_action(name="get_memory_usage", description="获取当前内存使用率（百分比）")
async def _get_memory_usage() -> dict:
    return await get_memory_usage()


@tool_action(
    name="query_prometheus",
    description=(
        "使用自定义 PromQL 查询 Prometheus 指标。可用于查询磁盘、网络、IO 等。"
        "示例：node_disk_io_time_seconds_total, rate(http_requests_total[5m])"
    ),
)
async def _query_prometheus(promql: str) -> dict:
    return await query_prometheus(promql)


@tool_action(
    name="query_prometheus_range",
    description="使用 PromQL 查询时间范围内的指标数据，需要 start/end/step 参数",
)
async def _query_prometheus_range(promql: str, start: str, end: str, step: str = "1m") -> dict:
    return await query_prometheus_range(promql, start, end, step)


@tool_action(
    name="detect_metric_anomaly",
    description=(
        "确定性时序异常检测：对一段 PromQL 范围查询的时序跑 3-Sigma/EWMA/MAD 三算法投票，"
        "返回异常服务、异常时间窗（start_ts/end_ts + HH:MM-HH:MM）与严重度；"
        "同一异常 300s 内自动去重抑制。排查时先用它拿'算法判定的异常窗口'，再解释原因。"
    ),
)
async def _detect_metric_anomaly(promql: str, start: str = "now-2h", end: str = "now", step: str = "1m") -> dict:
    return await detect_metric_anomaly(promql, start, end, step)


# ---------------------------------------------------------------------------
# Loki
# ---------------------------------------------------------------------------

@tool_action(
    name="query_loki",
    description=(
        '使用 LogQL 查询 Loki 日志。示例：{app="api-gateway"} |= "timeout"。'
        '注意：不要用裸 {} 作为 selector（非法），匹配全部日志请用 {app=~".+"}'
    ),
)
async def _query_loki(logql: str, limit: int = 100) -> dict:
    return await query_loki(logql, limit)


@tool_action(
    name="query_error_logs",
    description="查询所有包含错误/异常/崩溃的日志，可指定服务名",
)
async def _query_error_logs(service: str = "") -> dict:
    return await query_error_logs(service)


# ---------------------------------------------------------------------------
# Jaeger
# ---------------------------------------------------------------------------

@tool_action(
    name="search_jaeger_traces",
    description=(
        "在 Jaeger 中搜索指定服务的 trace。"
        "模拟环境可用服务名（只有这些有数据）：payment-service, inventory-service, gateway"
    ),
)
async def _search_jaeger_traces(service: str, limit: int = 20) -> dict:
    return await search_traces(service, limit)


@tool_action(
    name="get_trace_detail",
    description="获取指定 trace 的详细信息，需要 trace_id",
)
async def _get_trace_detail(trace_id: str) -> dict:
    return await get_trace_detail(trace_id)


# ---------------------------------------------------------------------------
# GitHub
# ---------------------------------------------------------------------------

@tool_action(
    name="get_recent_commits",
    description=(
        '获取 GitHub 仓库最近 N 小时的提交记录。模拟环境可用仓库（owner 用占位 "demo"）：'
        'payment-service / inventory-service / order-service / gateway'
    ),
)
async def _get_recent_commits(owner: str, repo: str, hours: int = 1) -> dict:
    return await get_recent_commits(owner, repo, hours)


@tool_action(
    name="get_recent_releases",
    description=(
        '获取 GitHub 仓库最近的版本/发布记录。模拟环境可用仓库（owner 用占位 "demo"）：'
        'payment-service / inventory-service / order-service / gateway'
    ),
)
async def _get_recent_releases(owner: str, repo: str, count: int = 5) -> dict:
    return await get_recent_releases(owner, repo, count)


# ---------------------------------------------------------------------------
# 知识库
# ---------------------------------------------------------------------------

@tool_action(
    name="search_knowledge_base",
    tool_type="sdk",
    description="搜索运维知识库中的历史案例，用于故障排查参考",
)
async def _search_knowledge_base(query: str, n_results: int = 5) -> dict:
    return search_history_cases(query, n_results)


# ---------------------------------------------------------------------------
# 拓扑
# ---------------------------------------------------------------------------




@tool_action(
    name="get_service_topology",
    tool_type="local_file",
    description="获取微服务拓扑图，展示服务间的依赖关系和调用链路",
)
async def _get_service_topology() -> dict:
    return load_topology()


@tool_action(
    name="analyze_service_impact",
    tool_type="local_file",
    description=(
        "确定性影响面分析：给定故障服务，BFS 返回其上游可疑候选、下游受影响服务、传播链与 blast（受影响数）。"
        "影响/传播由算法按依赖图算出，供排查引用与高危动作爆炸半径评估；不下根因判断。"
    ),
)
async def _analyze_service_impact(service: str) -> dict:
    return analyze_impact(service)


# ---------------------------------------------------------------------------
# 告警中心（Alertmanager）
# ---------------------------------------------------------------------------

@tool_action(
    name="get_active_alerts",
    tool_type="local_file",
    description=(
        "获取当前活跃告警列表，可按服务名过滤（service 留空返回全部）。"
        "用于判断故障服务当前是否有告警在触发、告警级别如何"
    ),
)
async def _get_active_alerts(service: str = "") -> dict:
    return await get_active_alerts(service)


@tool_action(
    name="get_alerts_by_service",
    tool_type="local_file",
    description=(
        "查询指定服务的全部告警记录（活跃 + 历史）。"
        "用于区分'当前正在触发'vs'历史反复出现'——同一服务反复告警是重要信号"
    ),
)
async def _get_alerts_by_service(service: str) -> dict:
    return await get_alerts_by_service(service)


# ============================================================================
# ToolRegistry — 统一管理
# ============================================================================

class ToolRegistry:
    """工具注册表

    一次注册，自动派生 LangChain StructuredTool 和 MCP Tool。
    按名称分组，Worker 无需关心底层导出格式。

    用法::

        registry = ToolRegistry()
        registry.register(_get_cpu_usage)
        registry.register(_get_memory_usage)
        # ...
        registry.langchain_tools("get_cpu_usage", "get_memory_usage")
        registry.all_mcp_tools
    """

    def __init__(self) -> None:
        self._tools: dict[str, BaseTool] = {}

    # ------------------------------------------------------------------
    # 注册
    # ------------------------------------------------------------------

    def register(self, tool: BaseTool) -> None:
        """注册一个 BaseTool 实例"""
        if tool.name in self._tools:
            raise ValueError(f"工具 '{tool.name}' 已注册")
        self._tools[tool.name] = tool

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)

    def __iter__(self):
        return iter(self._tools.keys())

    def get(self, name: str) -> BaseTool:
        """按名称获取 BaseTool 实例，未找到抛出 KeyError"""
        return self._tools[name]

    def items(self):
        return self._tools.items()

    def values(self):
        return self._tools.values()

    # ------------------------------------------------------------------
    # 导出
    # ------------------------------------------------------------------

    def langchain_tools(self, *names: str) -> list[StructuredTool]:
        """按名称列表返回 LangChain StructuredTool 列表"""
        return [self._tools[n].to_langchain_tool() for n in names]

    @property
    def all_mcp_tools(self) -> list[McpTool]:
        """返回所有只读工具的 MCP Tool 定义。

        dangerous 写工具（clear_cache/scale_service/restart_service/rollback_service）
        是内部 HITL 审批闸门专用的，绝不通过 MCP 暴露给客户端 LLM——
        "LLM 有建议权、没有执行权"。执行权只由 action_execute 节点释放。
        """
        return [t.to_mcp_tool() for t in self._tools.values() if not t.dangerous]

# ============================================================================
# 全局单例 & 注册所有工具
# ============================================================================

registry = ToolRegistry()

# Prometheus
registry.register(_get_cpu_usage)
registry.register(_get_memory_usage)
registry.register(_query_prometheus)
registry.register(_query_prometheus_range)
registry.register(_detect_metric_anomaly)

# Loki
registry.register(_query_loki)
registry.register(_query_error_logs)

# Jaeger
registry.register(_search_jaeger_traces)
registry.register(_get_trace_detail)

# GitHub
registry.register(_get_recent_commits)
registry.register(_get_recent_releases)

# Knowledge & Topology
registry.register(_search_knowledge_base)
registry.register(_get_service_topology)
registry.register(_analyze_service_impact)

# 告警中心（只读，local_file）
registry.register(_get_active_alerts)
registry.register(_get_alerts_by_service)

# 高危写工具（dangerous=True，只进注册表，不绑定任何 Worker）
registry.register(_clear_cache)
registry.register(_scale_service)
registry.register(_restart_service)
registry.register(_rollback_service)


# ============================================================================
# 按 Worker Agent 分组（LangChain 用）
# ============================================================================

METRICS_TOOLS  = registry.langchain_tools(
    "get_cpu_usage", "get_memory_usage", "query_prometheus", "query_prometheus_range",
    "detect_metric_anomaly",
)
LOGS_TOOLS     = registry.langchain_tools("query_loki", "query_error_logs")
TRACE_TOOLS    = registry.langchain_tools("search_jaeger_traces", "get_trace_detail")
CHANGE_TOOLS   = registry.langchain_tools("get_recent_commits", "get_recent_releases")
HISTORY_TOOLS  = registry.langchain_tools("search_knowledge_base")
TOPOLOGY_TOOLS = registry.langchain_tools(
    "get_service_topology", "search_knowledge_base", "analyze_service_impact",
)
ALERT_TOOLS    = registry.langchain_tools("get_active_alerts", "get_alerts_by_service")

# 高危写工具分组（供安全断言 + 未来权限层使用）
DANGEROUS_TOOLS = registry.langchain_tools(
    "clear_cache", "scale_service", "restart_service", "rollback_service",
)

