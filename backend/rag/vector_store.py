"""向量存储管理 —— ChromaDB + BGE-M3 嵌入"""

import logging
from backend.tools.chroma_tool import get_client, get_embedding_function
from backend.rag.document_loader import load_all_cases, case_to_document

logger = logging.getLogger(__name__)


def get_or_create_collection():
    """获取或创建 ops_history 集合（使用 BGE-M3 嵌入）"""
    client = get_client()
    ef = get_embedding_function()

    try:
        collection = client.get_collection("ops_history", embedding_function=ef)
        logger.info(f"集合已存在，当前文档数: {collection.count()}")
        return collection
    except Exception:
        collection = client.create_collection(
            "ops_history",
            embedding_function=ef,
            metadata={"description": "运维事故历史案例库", "embedding_model": "BAAI/bge-m3", "dimension": 1024},
        )
        logger.info("创建新集合 ops_history (BGE-M3, 1024维)")
        return collection


def import_knowledge_base(force: bool = False) -> dict:
    """将 knowledge_base 目录下的全部案例导入 ChromaDB

    Args:
        force: 是否强制重建（删除旧集合重新导入）

    Returns:
        {"imported": N, "skipped": N, "total": N}
    """
    cases = load_all_cases()
    if not cases:
        logger.warning("知识库目录为空，没有案例可导入")
        return {"imported": 0, "skipped": 0, "total": 0}

    # 强制重建
    if force:
        client = get_client()
        try:
            client.delete_collection("ops_history")
            logger.info("已删除旧集合")
        except Exception:
            pass

    collection = get_or_create_collection()

    # 检查已存在的文档 ID
    try:
        existing_ids = set(collection.get()["ids"])
    except Exception:
        existing_ids = set()

    imported = 0
    skipped = 0

    for case in cases:
        case_id = case["id"]
        if case_id in existing_ids and not force:
            skipped += 1
            continue

        document_text = case_to_document(case)

        if case_id in existing_ids:
            collection.update(
                ids=[case_id],
                documents=[document_text],
                metadatas=[{
                    "title": case["title"],
                    "severity": case["severity"],
                    "date": case.get("date", ""),
                    "tags": ",".join(case.get("tags", [])),
                }],
            )
        else:
            collection.add(
                ids=[case_id],
                documents=[document_text],
                metadatas=[{
                    "title": case["title"],
                    "severity": case["severity"],
                    "date": case.get("date", ""),
                    "tags": ",".join(case.get("tags", [])),
                }],
            )
        imported += 1

    logger.info(f"导入完成: {imported} 条新增, {skipped} 条跳过, 总计 {collection.count()}")
    return {"imported": imported, "skipped": skipped, "total": collection.count()}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    result = import_knowledge_base(force=True)
    print(f"知识库导入结果: {result}")
