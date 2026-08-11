"""混合检索 Pipeline

流程:
  0. 查询预处理：jieba 分词
  1. 稀疏检索：BM25
  2. 密集检索：BGE-M3 + ChromaDB
  3. RRF 融合
  4. Cross-Encoder 可选精排
"""

from enum import Enum
from dataclasses import dataclass
from typing import List, Dict, Optional
import logging

logger = logging.getLogger(__name__)


class RetrievalMode(str, Enum):
    """检索模式"""
    VECTOR = "vector"          # 仅向量
    HYBRID = "hybrid"          # BM25 + 向量
    HYBRID_RERANK = "hybrid_rerank"  # 混合 + Cross-Encoder 精排


@dataclass
class RetrievalConfig:
    """检索配置"""
    mode: RetrievalMode = RetrievalMode.HYBRID
    top_k: int = 5
    oversampling_factor: int = 3      # 过采样倍数：实际召回数 = top_k * oversampling_factor
    rrf_k: int = 60                   # RRF 公式中的 k

    @classmethod
    def from_mode(cls, mode_str: str) -> "RetrievalConfig":
        """从字符串创建配置"""
        try:
            mode = RetrievalMode(mode_str)
        except ValueError:
            raise ValueError(
                f"未知检索模式: {mode_str}，"
                f"可选: {[m.value for m in RetrievalMode]}"
            )
        return cls(mode=mode)


def reciprocal_rank_fusion(
    sparse_results: List[Dict],
    dense_results: List[Dict],
    k: int = 60,
    top_k: int = 5,
) -> List[Dict]:
    """使用 Reciprocal Rank Fusion 融合两路检索结果

    公式 d 的 RRF 分数:
        score(d) = sum_{r in rankings} 1 / (k + rank_d_in_r)
    """
    rrf_scores: Dict[str, float] = {}
    doc_contents: Dict[str, str] = {}

    for rank, item in enumerate(sparse_results, start=1):
        doc_id = item["id"]
        rrf_scores[doc_id] = rrf_scores.get(doc_id, 0.0) + 1.0 / (k + rank)
        if doc_id not in doc_contents:
            doc_contents[doc_id] = item.get("content", "")

    for rank, item in enumerate(dense_results, start=1):
        doc_id = item["id"]
        rrf_scores[doc_id] = rrf_scores.get(doc_id, 0.0) + 1.0 / (k + rank)
        if doc_id not in doc_contents:
            doc_contents[doc_id] = item.get("content", "")

    sorted_ids = sorted(rrf_scores.items(), key=lambda x: x[1], reverse=True)
    top_k = min(top_k, len(sorted_ids))

    return [
        {"id": doc_id, "score": score, "content": doc_contents[doc_id]}
        for doc_id, score in sorted_ids[:top_k]
    ]


class RetrievalPipeline:
    """混合检索 Pipeline：融合 BM25 稀疏检索与向量密集检索"""

    def __init__(
        self,
        sparse_retriever,
        dense_retriever,
        reranker=None,
        config: Optional[RetrievalConfig] = None,
    ):
        self._sparse = sparse_retriever
        self._dense = dense_retriever
        self._reranker = reranker
        self.config = config or RetrievalConfig()

    def search(self, query: str, top_k: Optional[int] = None) -> List[Dict]:
        """执行检索"""
        k = top_k if top_k is not None else self.config.top_k
        mode = self.config.mode

        if mode == RetrievalMode.VECTOR:
            return self._dense_retrieve(query, k)

        # 混合检索：稀疏 + 密集，分别过采样
        oversample = k * self.config.oversampling_factor
        sparse_results = self._sparse.search(query, top_k=oversample)
        dense_results = self._dense_retrieve(query, oversample)

        fused = reciprocal_rank_fusion(
            sparse_results, dense_results,
            k=self.config.rrf_k, top_k=k,
        )

        # 可选：Cross-Encoder 精排
        if mode == RetrievalMode.HYBRID_RERANK and self._reranker is not None:
            fused = self._reranker.rerank(query, fused, top_k=k)

        return fused

    def _dense_retrieve(self, query: str, top_k: int) -> List[Dict]:
        """密集检索：支持 callable 或带 search() 的对象"""
        if callable(self._dense):
            return self._dense(query, top_k)
        elif hasattr(self._dense, "search"):
            return self._dense.search(query, top_k=top_k)
        else:
            raise TypeError("dense_retriever 必须是 callable 或有 search() 方法")
