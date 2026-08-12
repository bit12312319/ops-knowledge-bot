"""Supervisor 拆包契约测试 —— 新包结构可用 + 外部公共接口兼容。"""


def test_new_package_structure_importable():
    from backend.supervisor.models import (
        SupervisorState, WorkerAssignment, SupervisorDecision, SignalExtraction,
    )
    from backend.supervisor.nodes import (
        build_context_block, route_after_decision, worker_executor_node,
        signal_extract_node, supervisor_router_node, memory_recall_node,
        memory_extract_node, summary_node,
    )
    from backend.supervisor.graph import build_graph, compile_graph, get_graph

    assert all(isinstance(c, type) for c in (SupervisorState, WorkerAssignment, SupervisorDecision, SignalExtraction))
    assert all(callable(f) for f in (
        build_context_block, route_after_decision, worker_executor_node,
        signal_extract_node, supervisor_router_node, memory_recall_node,
        memory_extract_node, summary_node, build_graph, compile_graph, get_graph,
    ))


def test_legacy_public_api_still_works():
    from backend.supervisor import (
        get_graph, compile_graph, build_graph,
        SupervisorState, WorkerAssignment, SupervisorDecision, SignalExtraction,
        route_after_decision, worker_executor_node, signal_extract_node,
        build_context_block,
    )

    assert callable(get_graph) and callable(compile_graph) and callable(build_graph)
    assert all(isinstance(c, type) for c in (SupervisorState, WorkerAssignment, SupervisorDecision, SignalExtraction))
    assert all(callable(f) for f in (
        route_after_decision, worker_executor_node, signal_extract_node, build_context_block,
    ))
