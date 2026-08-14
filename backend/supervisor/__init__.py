"""Supervisor 包 —— 公共接口重新导出，外部 import 保持兼容。

拆分：models（数据）/ nodes（行为）/ graph（装配）。
"""

from backend.supervisor.models import (
    SupervisorState, WorkerAssignment, SupervisorDecision, SignalExtraction,
    ProposedAction, ActionProposal,
)
from backend.supervisor.nodes import (
    build_context_block, route_after_decision, worker_executor_node,
    signal_extract_node, supervisor_router_node, memory_recall_node,
    memory_extract_node, summary_node, action_propose_node,
    action_execute_node, route_after_action_propose,
)
from backend.supervisor.graph import build_graph, compile_graph, get_graph

__all__ = [
    "SupervisorState", "WorkerAssignment", "SupervisorDecision", "SignalExtraction",
    "ProposedAction", "ActionProposal",
    "build_context_block", "route_after_decision", "worker_executor_node",
    "signal_extract_node", "supervisor_router_node", "memory_recall_node",
    "memory_extract_node", "summary_node", "action_propose_node",
    "action_execute_node", "route_after_action_propose",
    "build_graph", "compile_graph", "get_graph",
]
