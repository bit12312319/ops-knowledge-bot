"""ChromaDB 向量检索工具 —— 历史案例 RAG 核心，使用 BGE-M3 嵌入模型"""

import os
import logging
import chromadb
from chromadb.config import Settings as ChromaSettings
from backend.config import settings

logger = logging.getLogger(__name__)

_client = None
_embedding_function = None
_pipeline = None
_bm25_retriever = None

#懒加载
def get_embedding_function():
    """懒加载 BGE-M3 嵌入模型（避免未安装 sentence-transformers 时启动失败）"""
    global _embedding_function
    if _embedding_function is False:
        return None
    if _embedding_function is None:
        import os as _os
        _os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "30")
        try:
            from chromadb.utils import embedding_functions
            _embedding_function = embedding_functions.SentenceTransformerEmbeddingFunction(
                model_name="BAAI/bge-m3",
                device="cpu",
                normalize_embeddings=True,
                local_files_only=True,  # 只从本地缓存加载，避免联网检查版本超时
            )
        except ImportError:
            raise
        except Exception as _e:
            import logging as _logging
            _logging.getLogger(__name__).error("Failed to load BGE-M3 embedding model: %s", _e)
            _embedding_function = False  # Sentinel: don't retry
            return None
    return _embedding_function


def get_client() -> chromadb.PersistentClient:
    global _client
    if _client is None:
        os.makedirs(settings.CHROMA_PERSIST_DIR, exist_ok=True)
        _client = chromadb.PersistentClient(
            path=settings.CHROMA_PERSIST_DIR,
            settings=ChromaSettings(anonymized_telemetry=False),
        )
    return _client


def _get_retrieval_pipeline(collection):
    """Build or return cached RetrievalPipeline.

    Returns None if knowledge base is empty or BM25 deps unavailable.
    """
    global _pipeline, _bm25_retriever
    if _pipeline is not None:
        return _pipeline

    try:
        from backend.rag.retrieval_pipeline import RetrievalPipeline, RetrievalConfig, RetrievalMode
        from backend.rag.bm25_retriever import BM25Retriever

        all_data = collection.get()
        if not all_data["documents"]:
            return None

        _bm25_retriever = BM25Retriever(
            documents=all_data["documents"],
            ids=all_data["ids"],
        )

        def dense_search(q: str, k: int) -> list[dict]:
            results = collection.query(query_texts=[q], n_results=k)
            items = []
            for i in range(len(results["ids"][0])):
                dist = results.get("distances", [[0]])[0][i]
                items.append({
                    "id": results["ids"][0][i],
                    "score": 1.0 - dist,
                    "content": results["documents"][0][i],
                })
            return items

        config = RetrievalConfig.from_mode(settings.RETRIEVAL_MODE)
        # 检索置信度闸门：从 settings 注入阈值（稠密/精排两个分布分开标定）
        config.dense_confidence_threshold = settings.RETRIEVAL_DENSE_CONFIDENCE
        config.rerank_confidence_threshold = settings.RETRIEVAL_RERANK_CONFIDENCE

        reranker = None
        if config.mode == RetrievalMode.HYBRID_RERANK:
            try:
                from backend.rag.reranker import BGEReranker
                reranker = BGEReranker()
                logger.info("Reranker enabled: BGE-reranker-v2-m3")
            except ImportError:
                logger.warning("Reranker not available, falling back to hybrid")
                config.mode = RetrievalMode.HYBRID

        _pipeline = RetrievalPipeline(
            sparse_retriever=_bm25_retriever,
            dense_retriever=dense_search,
            reranker=reranker,
            config=config,
        )
        return _pipeline

    except ImportError:
        return None


def _get_title_for_id(collection, doc_id: str) -> str:
    try:
        result = collection.get(ids=[doc_id])
        if result["metadatas"]:
            return result["metadatas"][0].get("title", "")
    except Exception:
        pass
    return ""


def _get_meta_for_id(collection, doc_id: str, key: str) -> str:
    try:
        result = collection.get(ids=[doc_id])
        if result["metadatas"]:
            return result["metadatas"][0].get(key, "")
    except Exception:
        pass
    return ""


def search_history_cases(query: str, n_results: int = 5) -> list[dict]:
    """从历史案例库中检索相似案例（混合检索管线）"""
    client = get_client()
    ef = get_embedding_function()
    if ef is None:
        return [{"error": "Embedding model not available. Check HF_ENDPOINT or install BGE-M3 locally.", "hint": "Set HF_ENDPOINT=https://hf-mirror.com in .env"}]
    try:
        collection = client.get_collection(
            "ops_history",
            embedding_function=ef,
        )

        pipeline = _get_retrieval_pipeline(collection)
        if pipeline is not None:
            results = pipeline.search(query, top_k=n_results)
            if not results:
                # 检索置信度闸门：无高置信匹配 → 返回显式信号，不把低分文档喂给 Agent
                # 汇总时历史 Worker 明确报告无匹配，结论完全落在实时观测数据上
                return [{"no_high_confidence": True, "hint": "历史库无高置信匹配，诊断结论完全落在实时观测数据上"}]
            cases = []
            for r in results:
                cases.append({
                    "id": r["id"],
                    "title": _get_title_for_id(collection, r["id"]),
                    "severity": _get_meta_for_id(collection, r["id"], "severity"),
                    "date": _get_meta_for_id(collection, r["id"], "date"),
                    "content": r["content"],
                    "score": r.get("score"),
                })
            return cases

        # Fallback: pure vector search
        results = collection.query(
            query_texts=[query],
            n_results=n_results,
        )
        cases = []
        for i in range(len(results["ids"][0])):
            cases.append({
                "id": results["ids"][0][i],
                "title": results["metadatas"][0][i].get("title", ""),
                "severity": results["metadatas"][0][i].get("severity", ""),
                "date": results["metadatas"][0][i].get("date", ""),
                "content": results["documents"][0][i],
                "distance": results.get("distances", [[]])[0][i] if results.get("distances") else None,
            })
        return cases
    except Exception as e:
        return [{"error": str(e), "hint": "知识库尚未初始化，请先运行数据导入脚本"}]


def get_collection_stats() -> dict:
    """获取知识库统计信息"""
    try:
        client = get_client()
        collection = client.get_collection(
            "ops_history",
            embedding_function=get_embedding_function() or None,
        )
        return {"count": collection.count(), "name": collection.name}
    except Exception as e:
        return {"error": str(e), "count": 0}
