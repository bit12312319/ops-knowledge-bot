"""跨会话记忆 —— ChromaDB conversation_memories collection。

写入/读取分离：每轮结束后 memory_extract 写入关键事实；
每次提问前 memory_recall 检索相关旧会话（排除当前会话）。
所有 Chroma/embedding 异常均降级返回空，不崩主流程。
"""

import logging
from typing import Optional

from backend.config import settings
from backend.tools.chroma_tool import get_client, get_embedding_function

logger = logging.getLogger(__name__)


def get_or_create_memory_collection():
    """获取或创建 conversation_memories collection（cosine 空间，复用 BGE-M3）。"""
    client = get_client()
    ef = get_embedding_function()
    if ef is None:
        logger.warning("Embedding 模型不可用，跨会话记忆集合无法创建")
        return None
    try:
        return client.get_collection(settings.MEMORY_COLLECTION, embedding_function=ef) #得到ChromaDB Collection 对象->表
    except Exception:
        return client.create_collection(
            settings.MEMORY_COLLECTION,
            embedding_function=ef,
            metadata={
                "description": "运维对话跨会话记忆",
                "embedding_model": "BAAI/bge-m3",
                "hnsw:space": "cosine",
            },
        )


def search_memories(
    query: str,
    top_k: Optional[int] = None,
    min_sim: Optional[float] = None,
    exclude_conversation_id: Optional[str] = None,
) -> list[dict]:
    """检索跨会话记忆。

    Args:
        query: 当前用户提问
        top_k: 返回条数上限（默认 settings.MEMORY_RECALL_TOP_K）
        min_sim: 相关度阈值，sim = 1 - distance，低于阈值的丢弃（默认 settings.MEMORY_RECALL_MIN_SIM）
        exclude_conversation_id: 排除当前会话（当前会话历史已由上下文块覆盖）

    Returns:
        [{conversation_id, created_at, fact, sim}]；异常/embedding 不可用时返回 []。
    """
    top_k = top_k or settings.MEMORY_RECALL_TOP_K
    min_sim = min_sim if min_sim is not None else settings.MEMORY_RECALL_MIN_SIM
    try:
        collection = get_or_create_memory_collection()
        if collection is None:
            return []

        where = None
        if exclude_conversation_id:
            where = {"conversation_id": {"$ne": exclude_conversation_id}}

        results = collection.query(
            query_texts=[query],
            n_results=top_k,
            where=where,
        )
        items = []
        ids = results.get("ids", [[]])[0]
        docs = results.get("documents", [[]])[0]
        metas = results.get("metadatas", [[]])[0]
        dists = results.get("distances", [[]])[0]
        for i in range(len(ids)):
            sim = 1.0 - dists[i] if dists else 0.0
            if sim < min_sim:
                continue
            meta = metas[i] if i < len(metas) else {}
            items.append({
                "conversation_id": meta.get("conversation_id", ""),
                "created_at": meta.get("created_at", ""),
                "fact": docs[i] if i < len(docs) else "",
                "sim": round(sim, 4),
            })
        return items
    except Exception as e:
        logger.warning("跨会话记忆检索失败（降级跳过）: %s", e)
        return []


def add_memory(conversation_id: str, fact: str, created_at: str) -> None:
    """写入一条关键事实记忆。异常只告警，不抛出。"""
    try:
        collection = get_or_create_memory_collection()
        if collection is None:
            return
        collection.add(
            ids=[f"{conversation_id}-{created_at}"],
            documents=[fact],
            metadatas=[{
                "conversation_id": conversation_id,
                "created_at": created_at,
                "type": "fact",
            }],
        )
    except Exception as e:
        logger.warning("跨会话记忆写入失败（降级跳过）: %s", e)


def delete_memories(conversation_id: str) -> None:
    """删除某会话的全部记忆；Chroma 不可达时告警但不抛。"""
    try:
        collection = get_or_create_memory_collection()
        if collection is None:
            return
        got = collection.get(where={"conversation_id": conversation_id})
        ids = got.get("ids", [])
        if ids:
            collection.delete(ids=ids)
    except Exception as e:
        logger.warning("跨会话记忆删除失败（降级跳过）: %s", e)
