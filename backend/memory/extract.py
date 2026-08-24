"""LLM 抽取 —— 每轮提取关键事实；对话超阈值时才做全量压缩摘要。"""

import json
import logging
from typing import Optional

from backend.factory import classification_llm
from backend.prompts import EXTRACT_FACTS_PROMPT, EXTRACT_SUMMARY_PROMPT

logger = logging.getLogger(__name__)


def estimate_tokens(text: str) -> int:
    """token 估算：优先 tiktoken 精确计数（压缩触发阈值），不可用时降级 len//2。

    与 LLM 调用兜底防线（backend.llm_guard.count_tokens）共用同一计数，前后一致。
    """
    from backend.llm_guard import count_tokens
    return count_tokens(text)


async def extract_memory(
    user_query: str,
    final_answer: str,
    old_summary: str,
    need_summary: bool = False,
    history_text: str = "",
) -> Optional[dict]:
    """提取关键事实；need_summary=True 时额外对全量历史做压缩摘要。

    Args:
        user_query: 本轮用户提问
        final_answer: 助手最终回答（可能含动作执行结果）
        old_summary: 已有累计摘要（压缩模式下仅作参考，压缩依据是 history_text 全量历史）
        need_summary: 是否触发压缩（由调用方按 token 估算决定，短对话为 False）
        history_text: 全量历史对话文本（need_summary=True 时传入）

    Returns:
        {"key_facts": [str], "updated_summary": str | None}
        updated_summary 仅在 need_summary=True 时非 None。
        解析失败/异常时返回 None（调用方跳过本轮、保留旧摘要）。
    """
    try:
        if need_summary:
            prompt = EXTRACT_SUMMARY_PROMPT.format(
                history_text=history_text or "（无）",
                user_query=user_query,
                final_answer=final_answer,
            )
        else:
            prompt = EXTRACT_FACTS_PROMPT.format(
                user_query=user_query,
                final_answer=final_answer,
            )
        response = await classification_llm.ainvoke(prompt)
        text = response.content.strip()
        # 兼容 ```json ... ``` 包裹
        if text.startswith("```"):
            text = text.strip("`")
            if text.startswith("json"):
                text = text[4:].strip()
        data = json.loads(text)
        key_facts = data.get("key_facts") or []
        if not isinstance(key_facts, list):
            raise ValueError("抽取结果缺少 key_facts")
        if need_summary:
            updated_summary = data.get("updated_summary") or ""
            if not updated_summary:
                raise ValueError("压缩模式缺少 updated_summary")
        else:
            updated_summary = None
        return {"key_facts": key_facts, "updated_summary": updated_summary}
    except Exception as e:
        logger.warning("记忆抽取失败（跳过本轮）: %s", e)
        return None
