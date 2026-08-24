"""LLM 调用兜底防线 —— 测试：tiktoken 计数 / 截断最早消息 / 异常降级。"""

from langchain_core.messages import SystemMessage, HumanMessage, AIMessage

from backend.llm_guard import count_tokens, truncate_messages, safe_ainvoke
from backend.memory.extract import estimate_tokens


def test_count_tokens_uses_tiktoken():
    assert count_tokens("") == 1
    assert count_tokens("hello world") >= 1
    # 比 len//2 更接近真实：纯中文（约 1 token/字符）下 tiktoken 计数应明显高于 len//2 估算
    chinese = "内存溢出 Java heap space 连接池耗尽" * 20
    assert count_tokens(chinese) > (len(chinese) // 2)


def test_estimate_tokens_delegates_to_guard():
    """压缩触发阈值与兜底防线共用同一 tiktoken 计数，前后一致。"""
    assert estimate_tokens("测试 text mixed") == count_tokens("测试 text mixed")


def test_truncate_messages_drops_oldest_keeps_system():
    msgs = [
        SystemMessage("sys"),
        HumanMessage("q1"), AIMessage("a1" * 1000),
        HumanMessage("q2"), AIMessage("a2" * 1000),
        HumanMessage("q3"), AIMessage("a3" * 1000),
    ]
    result = truncate_messages(msgs, max_tokens=100)
    assert result[0].content == "sys", "System 头必须保留"
    assert len(result) >= 3, "至少保留 System + 最近 2 条"
    assert len(result) < len(msgs), "应丢弃最早的消息（对应'截断最早 N 轮'）"


def test_truncate_messages_under_limit_no_change():
    msgs = [SystemMessage("sys"), HumanMessage("hi")]
    result = truncate_messages(msgs, max_tokens=100000)
    assert len(result) == len(msgs), "未超限不应截断"


def test_safe_ainvoke_ok():
    class FakeLLM:
        async def ainvoke(self, msgs):
            return "ok-response"

    ok, result = safe_ainvoke_result(FakeLLM(), [HumanMessage("x")])
    assert ok is True and result == "ok-response"


def test_safe_ainvoke_degrades_on_llm_error():
    """LLM 抛异常（如 400 上下文超限）→ 返回 (False, 错误信息)，不抛、不炸链路。"""
    class FakeLLM:
        async def ainvoke(self, msgs):
            raise Exception("400 context length exceeded")

    ok, result = safe_ainvoke_result(FakeLLM(), [HumanMessage("x")])
    assert ok is False
    assert "LLM 调用失败" in result


def safe_ainvoke_result(llm, messages):
    import asyncio
    return asyncio.run(safe_ainvoke(llm, messages, max_tokens=100))
