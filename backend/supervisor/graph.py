"""Supervisor 装配层 —— 构建 / 编译 LangGraph 图 + 单例。"""

import asyncio
import logging
from langgraph.graph import StateGraph, END, START
from langgraph.checkpoint.memory import MemorySaver

from backend.config import settings
from backend.supervisor.models import SupervisorState
from backend.supervisor.nodes import (
    memory_recall_node, supervisor_router_node, worker_executor_node,
    signal_extract_node, summary_node, memory_extract_node, route_after_decision,
    action_propose_node, action_execute_node, route_after_action_propose,
)

logger = logging.getLogger(__name__)


# ============================================================================
# 构建 LangGraph 图
# ============================================================================

def build_graph() -> StateGraph:
    """构建带 ReAct 循环、条件路由、双层记忆和 HITL（人在回路）的 Supervisor 图。

    流程：START → memory_recall → supervisor_router → route_after_decision
          → "summary" → summary → action_propose → route_after_action_propose
              → 有动作 → action_execute（interrupt 冻结等审批，续跑后）→ memory_extract → END
              → 无动作 → memory_extract → END
          → list[Send] → worker_executor（并行）→ 回到 supervisor_router（下一轮）
    """

    builder = StateGraph(SupervisorState)

    # 添加节点
    builder.add_node("memory_recall", memory_recall_node)
    builder.add_node("supervisor_router", supervisor_router_node)
    builder.add_node("worker_executor", worker_executor_node)
    builder.add_node("signal_extract", signal_extract_node)
    builder.add_node("summary", summary_node)
    builder.add_node("action_propose", action_propose_node)
    builder.add_node("action_execute", action_execute_node)
    builder.add_node("memory_extract", memory_extract_node)

    # 入口 → 记忆召回 → Supervisor 决策
    builder.add_edge(START, "memory_recall")
    builder.add_edge("memory_recall", "supervisor_router")

    # Supervisor 决策 → 条件路由（汇总或扇出 Worker）
    builder.add_conditional_edges("supervisor_router", route_after_decision)

    # Worker 完成后先经过信号提取（把发现写回 State），再回到 Supervisor 决策（下一轮循环）
    builder.add_edge("worker_executor", "signal_extract")
    builder.add_edge("signal_extract", "supervisor_router")

    # Summary → 动作提案（HITL）→ 有动作冻结等审批 / 无动作直接记忆抽取
    builder.add_edge("summary", "action_propose")
    builder.add_conditional_edges("action_propose", route_after_action_propose)
    builder.add_edge("action_execute", "memory_extract")
    builder.add_edge("memory_extract", END)

    return builder


async def compile_graph(checkpointer=None):
    """编译图，返回可执行的图对象（async：需要建立常驻 aiosqlite 连接）。"""
    builder = build_graph()
    if checkpointer is None:
        try:
            import aiosqlite
            from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
            # from_conn_string 是 async 上下文管理器，不能直接当 saver 用。
            # 改为常驻连接 + 直接构造 AsyncSqliteSaver(conn)，并开 WAL / busy_timeout（D17）。
            conn = await aiosqlite.connect(settings.CHECKPOINT_DB)
            await conn.execute("PRAGMA journal_mode=WAL")
            await conn.execute("PRAGMA busy_timeout=5000")
            checkpointer = AsyncSqliteSaver(conn)
            # 启动期配置：改 checkpointer 后必须重启进程
            logger.info("使用 SqliteSaver checkpointer: %s", settings.CHECKPOINT_DB)
        except Exception as e:
            logger.warning("SqliteSaver 初始化失败（降级内存版）: %s", e)
            checkpointer = MemorySaver()
    graph = builder.compile(checkpointer=checkpointer)
    return graph


# 模块级单例
_graph = None
_graph_lock = asyncio.Lock()


async def get_graph():
    """获取编译好的图单例（首次调用时 async 编译并缓存）。"""
    global _graph
    if _graph is None:
        async with _graph_lock:
            if _graph is None:
                _graph = await compile_graph()
    return _graph
