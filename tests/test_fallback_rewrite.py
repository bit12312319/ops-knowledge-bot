"""兜底链路软改写测试 —— Qwen 快模型 query 改写软兜底。

设计点（对应面试：规则硬判断 + 快模型软改写 两级兜底）：
- 关键词命中 → 规则先筛，不触发改写
- Round 0 关键词未命中 → 快模型改写后重判，命中则派默认 Worker
- 改写失败/未命中 → 保持原判断（summarize），不阻塞、不引入行为变化
- 软兜底只作用于 Round 0
"""

import asyncio

from backend.supervisor.nodes import (
    DEFAULT_ROUND0_WORKERS,
    _fallback_decision,
    _rewrite_query_for_fallback,
)

EXPECTED_WORKERS = [w.worker_type for w in DEFAULT_ROUND0_WORKERS]


def test_keyword_hit_skips_rewrite(monkeypatch):
    """关键词命中 → 直接派发默认 Worker，不触发改写（规则先筛）"""
    calls = []

    async def spy(query):
        calls.append(query)
        return "系统出现异常故障"

    monkeypatch.setattr("backend.supervisor.nodes._rewrite_query_for_fallback", spy)
    decision = asyncio.run(_fallback_decision("服务器 CPU 飙升到 90%", 0, "test"))
    assert decision.next_action == "call_workers"
    assert [w.worker_type for w in decision.workers] == EXPECTED_WORKERS
    assert calls == [], "关键词命中时不应触发改写"


def test_colloquial_hit_after_rewrite(monkeypatch):
    """纯口语运维问题（不含任何关键词）：改写后命中 → 派默认 Worker（软兜底救回）"""
    async def spy(query):
        return "系统出现异常故障，服务无法响应，需要排查"

    monkeypatch.setattr("backend.supervisor.nodes._rewrite_query_for_fallback", spy)
    decision = asyncio.run(_fallback_decision("页面转圈圈转半天了，啥都点不动", 0, "test"))
    assert decision.next_action == "call_workers"
    assert [w.worker_type for w in decision.workers] == EXPECTED_WORKERS


def test_colloquial_miss_after_rewrite(monkeypatch):
    """改写后仍未命中关键词 → 仍走 summarize（改写不引入噪声）"""
    async def spy(query):
        return "就是随便聊聊今天天气"

    monkeypatch.setattr("backend.supervisor.nodes._rewrite_query_for_fallback", spy)
    decision = asyncio.run(_fallback_decision("页面转圈圈转半天了，啥都点不动", 0, "test"))
    assert decision.next_action == "summarize"
    assert decision.workers == []


def test_chitchat_stays_summarize(monkeypatch):
    """闲聊 query：改写后仍是闲聊 → summarize"""
    async def spy(query):
        return "你好，很高兴认识你"

    monkeypatch.setattr("backend.supervisor.nodes._rewrite_query_for_fallback", spy)
    decision = asyncio.run(_fallback_decision("你好", 0, "test"))
    assert decision.next_action == "summarize"


def test_rewrite_exception_returns_original_query(monkeypatch):
    """改写 LLM 抛异常 → _rewrite_query_for_fallback 返回原 query（不崩溃）"""
    class BoomLLM:
        async def ainvoke(self, messages):
            raise RuntimeError("rewrite llm down")

    monkeypatch.setattr("backend.factory.rewrite_llm", BoomLLM())
    result = asyncio.run(_rewrite_query_for_fallback("页面转圈圈转半天了"))
    assert result == "页面转圈圈转半天了"


def test_rewrite_failure_fallback_stays_summarize(monkeypatch):
    """改写返回原 query（等价于失败）→ 关键词未命中 → summarize（不阻塞主链路）"""
    async def spy(query):
        return query  # 改写失败/原样返回

    monkeypatch.setattr("backend.supervisor.nodes._rewrite_query_for_fallback", spy)
    decision = asyncio.run(_fallback_decision("页面转圈圈转半天了", 0, "test"))
    assert decision.next_action == "summarize"


def test_soft_fallback_only_round0(monkeypatch):
    """Round > 0 关键词未命中 → 直接 summarize，不触发改写"""
    calls = []

    async def spy(query):
        calls.append(query)
        return "系统出现异常故障"

    monkeypatch.setattr("backend.supervisor.nodes._rewrite_query_for_fallback", spy)
    decision = asyncio.run(_fallback_decision("页面转圈圈转半天了", 1, "test"))
    assert decision.next_action == "summarize"
    assert calls == [], "Round > 0 不应触发改写"
