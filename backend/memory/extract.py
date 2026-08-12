"""LLM 抽取 —— 每轮回答结束后抽取关键事实 + 更新会话累计摘要。"""

import json
import logging
from typing import Optional

from backend.factory import classification_llm
from backend.prompts import EXTRACT_PROMPT

logger = logging.getLogger(__name__)


async def extract_memory(
    user_query: str,
    final_answer: str,
    old_summary: str,
) -> Optional[dict]:
    """抽取关键事实与更新摘要。

    Returns:
        {"key_facts": [str], "updated_summary": str}
        解析失败/异常时返回 None（调用方跳过本轮、保留旧摘要）。
    """
    try:
        prompt = EXTRACT_PROMPT.format(
            old_summary=old_summary or "（无）",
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
        updated_summary = data.get("updated_summary") or ""
        if not isinstance(key_facts, list) or not updated_summary:
            raise ValueError("抽取结果缺少 key_facts 或 updated_summary")
        return {"key_facts": key_facts, "updated_summary": updated_summary}
    except Exception as e:
        logger.warning("记忆抽取失败（跳过本轮）: %s", e)
        return None
