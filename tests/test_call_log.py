"""call 日志注册表测试 —— call_id 记录 / 按 worker+round 查询 / clear / contextvars 注入。

对应面试/简历点：每次工具调用分配 call_id，signal_extract 按 (worker, round) 关联，
工具层到证据层全链路可追溯。
"""

import asyncio

import pytest

from backend.amp import call_log as cl


@pytest.fixture(autouse=True)
def _clean_call_log():
    """每个测试后清空 call_log，防串扰。"""
    yield
    cl.call_log.clear()


# ---------------------------------------------------------------------------
# ToolCallLog 基本操作
# ---------------------------------------------------------------------------

def test_record_and_contains():
    """record 后 call_id 可被 __contains__ 查到。"""
    cl.call_log.record("c1", "query_prometheus", "{}", "ok", 0.5, "success", "metrics", 0)
    assert "c1" in cl.call_log
    assert "nope" not in cl.call_log


def test_get_by_worker_round_filters():
    """按 (worker, round) 精确查询，其他组合不返回。"""
    cl.call_log.record("c1", "t1", "{}", "r", 0.1, "success", "metrics", 0)
    cl.call_log.record("c2", "t2", "{}", "r", 0.1, "success", "metrics", 0)
    cl.call_log.record("c3", "t3", "{}", "r", 0.1, "success", "logs", 0)
    cl.call_log.record("c4", "t4", "{}", "r", 0.1, "success", "metrics", 1)

    assert set(cl.call_log.get_by_worker_round("metrics", 0)) == {"c1", "c2"}
    assert cl.call_log.get_by_worker_round("logs", 0) == ["c3"]
    assert cl.call_log.get_by_worker_round("metrics", 1) == ["c4"]
    assert cl.call_log.get_by_worker_round("metrics", 2) == []


def test_clear():
    """clear 后所有记录消失。"""
    cl.call_log.record("c1", "t1", "{}", "r", 0.1, "success", "metrics", 0)
    cl.call_log.clear()
    assert "c1" not in cl.call_log
    assert len(cl.call_log) == 0


def test_record_keeps_metadata():
    """record 保存工具名/状态/耗时等元数据。"""
    cl.call_log.record("c1", "query_loki", "{'limit': 100}", "log-line", 0.25, "success", "logs", 1)
    entries = cl.call_log.get_by_worker_round("logs", 1)
    assert entries == ["c1"]
    # 直接查内部结构验证元数据
    store = cl.call_log._store
    assert store["c1"]["tool"] == "query_loki"
    assert store["c1"]["status"] == "success"
    assert store["c1"]["elapsed_ms"] == 250.0


# ---------------------------------------------------------------------------
# contextvars 注入
# ---------------------------------------------------------------------------

def test_set_and_get_context():
    """set_context 后 get_context 能读回 (worker, round)。"""
    cl.set_context("trace", 2)
    assert cl.get_context() == ("trace", 2)


def test_context_defaults_to_none():
    """未设置时上下文为 (None, None)（工具在 Worker 外被调用时）。"""
    # 重置上下文
    cl.set_context(None, None)
    assert cl.get_context() == (None, None)


def test_context_isolated_across_async_tasks():
    """contextvars 在并行任务间隔离（Send 扇出安全的关键）。"""
    results = {}

    async def worker(name: str):
        cl.set_context(name, 0)
        await asyncio.sleep(0.01)
        results[name] = cl.get_context()

    async def main():
        await asyncio.gather(worker("metrics"), worker("logs"), worker("trace"))

    asyncio.run(main())
    assert results["metrics"] == ("metrics", 0)
    assert results["logs"] == ("logs", 0)
    assert results["trace"] == ("trace", 0)
