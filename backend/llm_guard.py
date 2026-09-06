"""LLM 调用兜底防线 —— 组装后精确 token 计数 + 超限截断 + 异常降级。

对应面试点：压缩触发阈值用估算（省开销），这里是"调用前精确计数"的第二道绝对保底——
超限强制截断最早内容，400 一律捕获降级，绝不让排查链路因 prompt 超限而失败。
"""

import logging

import asyncio

from backend.config import settings

logger = logging.getLogger(__name__)

_encoding = None


def _get_encoding():
    """懒加载 tiktoken 编码；不可用（未装/离线/无词表）时返回 None，调用方降级。"""
    global _encoding
    if _encoding is None:
        try:
            import tiktoken
            _encoding = tiktoken.get_encoding("cl100k_base")
        except Exception:
            _encoding = False  # 哨兵：不再重试
    return _encoding if _encoding else None


def count_tokens(text: str) -> int:
    """精确（近似）token 计数：tiktoken（OpenAI 词表，作为实际模型 tokenizer 的近似）。

    tiktoken 不可用时降级 len//2 启发式 —— 兜底防线本身不能成为新的单点故障。
    """
    enc = _get_encoding()
    if enc is not None:
        try:
            return max(1, len(enc.encode(text or "")))
        except Exception:
            pass
    return max(1, len(text or "") // 2)


def serialize_messages(messages) -> str:
    """把 LangChain 消息列表序列化成文本（用于计数/截断判断）。"""
    return "\n".join(str(getattr(m, "content", "") or "") for m in messages)


def truncate_messages(messages, max_tokens: int) -> list:
    """超限时从最早的非 System 消息开始丢，保留 System 头 + 最近消息。

    对应"强制截断最早 N 轮对话"。不原地修改，返回新列表。
    至少保留 3 条（System 头 + 最近 2 条），避免把指令也丢光。
    """
    msgs = list(messages)
    while len(msgs) > 3 and count_tokens(serialize_messages(msgs)) > max_tokens:
        msgs.pop(1)  # 丢最早的非 System 消息
    return msgs


async def safe_ainvoke(llm, messages, *, max_tokens: int | None = None):
    """计数 → 截断最早消息 → 调用；LLM 异常捕获降级，不抛。

    429 限流做一次退避重试（组织级 RPM 很低时，并行 Worker 容易瞬时撞限）。

    Returns:
        (ok, result) — ok=False 时 result 为错误信息字符串（调用方返回降级结果）。
    """
    max_tokens = max_tokens or settings.MAX_CONTEXT_TOKENS
    msgs = truncate_messages(messages, max_tokens)
    last_err = None
    for attempt in range(3):
        try:
            result = await llm.ainvoke(msgs)
            return True, result
        except Exception as e:
            last_err = e
            if getattr(e, "status_code", None) == 429 and attempt < 2:
                wait = 2.0 * (attempt + 1)
                logger.warning("LLM 限流(429)，%.1fs 后重试(%d/3)", wait, attempt + 1)
                await asyncio.sleep(wait)
                continue
            break
    logger.warning("LLM 调用失败（降级，不炸链路）: %s", last_err)
    return False, f"LLM 调用失败: {last_err}"
