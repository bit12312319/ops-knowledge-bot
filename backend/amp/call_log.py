"""会话级工具调用日志 —— call_id 全链路追踪的基础设施。

面试/简历点：每次工具调用分配唯一 call_id，记录工具名/参数/结果摘要/耗时/状态，
供 signal_extract 生成 AMP 消息时把 call_id 写入 references，
实现"AMP 消息 → 引用的工具调用 → 工具原始返回"三级可追溯。

worker/round 上下文通过 contextvars 注入：worker_executor_node 调 agent.run 前 set，
BaseTool._run 里读 —— 工具层不知道自己在哪个 Worker/哪一轮，contextvars 在并行扇出下
每任务隔离，天然安全。
"""

import contextvars
import time
import logging
from typing import Optional

logger = logging.getLogger(__name__)

# 当前 Worker 上下文（contextvars 在 Send 并行扇出的每个任务里独立）
_current_worker: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "amp_worker", default=None
)
_current_round: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar(
    "amp_round", default=None
)


def set_context(worker: str, round: int) -> None:
    """注入当前 Worker 上下文（worker_executor_node 调 agent.run 前调用）。"""
    _current_worker.set(worker)
    _current_round.set(round)


def get_context() -> tuple[Optional[str], Optional[int]]:
    """读取当前 Worker 上下文，返回 (worker, round)。"""
    return _current_worker.get(), _current_round.get()


class ToolCallLog:
    """会话级工具调用日志：call_id → 调用元数据。

    复用 _tool_cache 的模块级单例模式。查询开始 clear()，signal_extract 按 (worker, round)
    查询关联 call_id。
    """

    def __init__(self):
        self._store: dict[str, dict] = {}

    def record(
        self,
        call_id: str,
        tool: str,
        args: str,
        result: str,
        elapsed: float,
        status: str,
        worker: Optional[str] = None,
        round_no: Optional[int] = None,
    ) -> None:
        """记录一次工具调用。args/result 已截断，防日志膨胀。"""
        self._store[call_id] = {
            "call_id": call_id,
            "tool": tool,
            "args": args,
            "result": result,
            "elapsed_ms": round(elapsed * 1000, 1),
            "status": status,
            "worker": worker,
            "round": round_no,
        }

    def get_by_worker_round(self, worker: str, round_no: int) -> list[str]:
        """返回指定 (worker, round) 的所有 call_id（signal_extract 关联 references 用）。"""
        return [
            cid for cid, entry in self._store.items()
            if entry.get("worker") == worker and entry.get("round") == round_no
        ]

    def clear(self) -> None:
        """查询开始重置会话日志。"""
        self._store.clear()

    def __contains__(self, call_id: str) -> bool:
        """references 校验：call_id 是否已记录。"""
        return call_id in self._store

    def __len__(self) -> int:
        return len(self._store)


# 模块级单例（对齐 _tool_cache 模式）
call_log = ToolCallLog()
