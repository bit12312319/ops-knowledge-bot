"""结论纠错 —— 人类纠正写回跨会话记忆（带【人工纠正】高可信标记）。"""

import logging
import uuid
from datetime import datetime, timezone

from backend.memory.recall import get_or_create_memory_collection

logger = logging.getLogger(__name__)

CORRECTION_MARK = "【人工纠正】"


def add_correction(conversation_id: str, corrected_text: str, original_text: str = "") -> None:
    """写入一条人工纠正记忆。fact 带标记；ID 加 uuid 后缀防碰撞；异常降级。"""
    fact = f"{CORRECTION_MARK}{corrected_text}"
    if original_text:
        fact += f"（纠正前：{original_text[:200]}）"
    _add_with_unique_id(conversation_id, fact, datetime.now(timezone.utc).isoformat())


def _add_with_unique_id(conversation_id: str, fact: str, created_at: str) -> None:
    """带唯一 ID 的写入。

    不复用 add_memory 的 {conversation_id}-{created_at} ID 逻辑——运维快速连点两次
    "纠正"或与 memory_extract 写入落在同一微秒时，Chroma 会覆盖旧记录（Codex 评审修复）。
    """
    try:
        collection = get_or_create_memory_collection()
        if collection is None:
            return
        collection.add(
            ids=[f"{conversation_id}-{created_at}-{uuid.uuid4().hex[:8]}"],
            documents=[fact],
            metadatas=[{
                "conversation_id": conversation_id,
                "created_at": created_at,
                "type": "fact",  # 现有 add_memory 硬编码 fact，本设计沿用，靠文本前缀区分
            }],
        )
    except Exception as e:
        logger.warning("跨会话记忆写入失败（降级跳过）: %s", e)
