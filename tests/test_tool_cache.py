"""工具层哈希缓存测试 —— 短时间窗口内相同查询直接回缓存，防重试风暴打爆下游。

对应面试/简历点：工具调用入口（_run 汇聚点）加请求哈希短缓存（窗口 1-5s），
Agent 超时重试 + 前端刷新重发 + 多轮重复查询叠加时，一次查询不再被放大成 3-5 次。
"""

import asyncio

import pytest

from backend.tools.base import BaseTool, ToolConfig
from backend.tools.short_ttl_cache import ShortTTLCache


# ---------------------------------------------------------------------------
# ShortTTLCache 单元测试
# ---------------------------------------------------------------------------

class TestShortTTLCache:
    def test_set_and_get(self):
        cache = ShortTTLCache(ttl=10.0)
        cache.set("k", "v")
        assert cache.get("k") == "v"

    def test_missing_returns_none(self):
        cache = ShortTTLCache(ttl=10.0)
        assert cache.get("nope") is None

    def test_expired_entry_returns_none(self, monkeypatch):
        cache = ShortTTLCache(ttl=2.0)
        cache.set("k", "v")
        import backend.tools.short_ttl_cache as mod
        orig = mod.time.monotonic
        monkeypatch.setattr(mod.time, "monotonic", lambda: orig() + 3)
        assert cache.get("k") is None

    def test_clear(self):
        cache = ShortTTLCache(ttl=10.0)
        cache.set("k", "v")
        cache.clear()
        assert cache.get("k") is None


# ---------------------------------------------------------------------------
# BaseTool._run 缓存测试（真实调用路径：__call__ → _run）
# ---------------------------------------------------------------------------

class _CountingTool(BaseTool):
    """execute 每次调用计数，用于验证缓存确实挡住了重复执行。"""
    name = "counting_tool"
    description = "counting"

    def __init__(self, name: str = "counting_tool"):
        self.name = name  # 实例级覆盖，便于构造不同名的工具
        super().__init__(config=ToolConfig(timeout=5.0, max_retries=0))
        self.calls = 0

    async def execute(self, query: str, limit: int = 100):
        self.calls += 1
        return {"query": query, "limit": limit, "calls": self.calls}


class _FailingTool(BaseTool):
    """execute 总是失败，用于验证失败结果不缓存。"""
    name = "failing_tool"
    description = "fails"

    def __init__(self):
        super().__init__(config=ToolConfig(timeout=5.0, max_retries=0))
        self.calls = 0

    async def execute(self, query: str):
        self.calls += 1
        raise RuntimeError("down")


def test_same_args_execute_once():
    """同工具同参数连续调用 → execute 只执行 1 次（防重试风暴的核心断言）。"""
    tool = _CountingTool()
    r1 = asyncio.run(tool(query="oom 排查"))
    r2 = asyncio.run(tool(query="oom 排查"))
    assert tool.calls == 1, "相同参数第二次应命中缓存"
    assert "oom 排查" in r1 and r1 == r2


def test_different_args_execute_separately():
    """不同参数 → 各自执行，缓存不误伤。"""
    tool = _CountingTool()
    asyncio.run(tool(query="a"))
    asyncio.run(tool(query="b"))
    assert tool.calls == 2


def test_same_args_different_tools_not_shared():
    """工具名进缓存 key → 不同工具同参数不串缓存。"""
    tool_a = _CountingTool(name="tool_a")
    tool_b = _CountingTool(name="tool_b")
    asyncio.run(tool_a(query="x"))
    asyncio.run(tool_b(query="x"))
    assert tool_a.calls == 1
    assert tool_b.calls == 1, "不同工具名相同参数不应共享缓存"


def test_failure_result_not_cached():
    """工具失败 → 不缓存错误结果，重试真正重新执行。"""
    tool = _FailingTool()
    r1 = asyncio.run(tool(query="x"))
    r2 = asyncio.run(tool(query="x"))
    assert tool.calls == 2, "失败结果不应被缓存"
    assert "error" in r1
