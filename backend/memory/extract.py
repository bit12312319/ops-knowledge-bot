"""LLM 抽取 —— 每轮回答结束后抽取关键事实 + 更新会话累计摘要。"""

import json
import logging
from typing import Optional

from backend.factory import classification_llm

logger = logging.getLogger(__name__)

EXTRACT_PROMPT = """你是运维对话记忆提取器。根据用户提问、助手最终回答和已有的会话摘要，
提取本轮的关键事实，并增量更新会话累计摘要。

要求：
1. key_facts：只提取可复用的运维结论（故障服务、根因、commit、时间窗口、修复建议等），
   忽略寒暄和无关内容；最多 3 条；每条一句话，中文。
2. updated_summary：在 old_summary 基础上增量追加本轮重要信息，覆盖式更新；
   保留对后续排查仍有用的旧信息（服务名、时间窗口、结论），去掉已无用的过程细节；
   不超过 200 字，中文。
3. 只输出 JSON，格式：{{"key_facts": ["..."], "updated_summary": "..."}}

old_summary:
{old_summary}

用户提问:
{user_query}

助手最终回答:
{final_answer}
"""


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
