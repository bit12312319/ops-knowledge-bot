"""工具层熔断器：CLOSED/OPEN/HALF_OPEN 状态机 + _run 短路集成 + 危险工具旁路。"""

import asyncio
import json

from backend.tools.base import (
    CircuitBreaker, breaker_for, reset_breakers, tool_action,
    ToolConfig,
)


# ---- 状态机单测（now 可注入，避免依赖真实时间）----

def test_breaker_closed_allows_then_opens_after_threshold():
    cb = CircuitBreaker(failure_threshold=3, open_window=30.0)
    now = 1_000.0
    assert cb.allow(now) is True
    cb.on_failure(now); cb.on_failure(now + 1); cb.on_failure(now + 2)
    assert cb.state == "open"
    assert cb.allow(now + 10) is False          # 冷却期内：短路


def test_breaker_half_open_probe_success_closes():
    cb = CircuitBreaker(failure_threshold=3, open_window=30.0)
    now = 1_000.0
    for _ in range(3):
        cb.on_failure(now)
    assert cb.allow(now + 31) is True           # 冷却过 → HALF_OPEN 放探测
    assert cb.state == "half_open"
    cb.on_success()
    assert cb.state == "closed"
    assert cb.allow(now + 32) is True


def test_breaker_half_open_probe_failure_reopens():
    cb = CircuitBreaker(failure_threshold=3, open_window=30.0)
    now = 1_000.0
    for _ in range(3):
        cb.on_failure(now)
    assert cb.allow(now + 31) is True           # 探测
    cb.on_failure(now + 31)
    assert cb.state == "open"
    assert cb.allow(now + 40) is False          # 又进入冷却


# ---- _run 集成：持续失败 → OPEN 短路，不再调 execute ----

@tool_action(name="circuit_fail_tool", description="熔断器测试用（持续失败）",
             config=ToolConfig(max_retries=0, timeout=0.5))
async def _circuit_fail_tool() -> dict:
    raise RuntimeError("downstream down")


def test_run_short_circuits_after_threshold():
    reset_breakers()
    tool = _circuit_fail_tool
    # 前 3 次整次调用失败 → OPEN
    for _ in range(3):
        out = asyncio.run(tool())
        assert "熔断保护" not in out
    # 第 4 次：短路，直接返回 CIRCUIT_OPEN，不再执行 execute
    out = asyncio.run(tool())
    data = json.loads(out)
    assert data["error_type"] == "circuit_open"
    assert "熔断保护" in data["error"]


def test_dangerous_tool_bypasses_breaker():
    # 危险写工具绝不挂熔断器：已批准的动作不能被短路悄悄跳过
    assert breaker_for("rollback_service", dangerous=True) is None
    assert breaker_for("read_only_x", dangerous=False) is not None
