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
    VECTOR = "vector"          # 仅向量（精排不可用时的降级兜底）
    HYBRID = "hybrid"          # BM25 + 向量（主路径，实测 200 条：Recall@10 88% / 188ms）
    HYBRID_RERANK = "hybrid_rerank"  # 混合 + Cross-Encoder 精排（可切换，知识库案例量增或换 GPU 时考虑）


@dataclass
class RetrievalConfig:
    """检索配置"""
    mode: RetrievalMode = RetrievalMode.HYBRID
    top_k: int = 5
    oversampling_factor: int = 3      # 过采样倍数：实际召回数 = top_k * oversampling_factor
    rrf_k: int = 20                   # RRF 公式中的 k
    # 检索置信度闸门：最高分低于阈值 → 判定无高置信匹配，返回空（不喂低质量文档给 Agent）。
    # 稠密分数(1-dist)与精排分数是两个分布，必须分别用各自阈值（面试回答的核心区分）。
    # 默认 None 表示闸门关闭；应用层（chroma_tool）从 settings 注入 0.5 / 0.2。
    dense_confidence_threshold: Optional[float] = None   # 纯向量兜底模式：稠密相似度阈值
    rerank_confidence_threshold: Optional[float] = None  # 精排模式：精排分数阈值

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
    dense_scores: Dict[str, float] = {}  # 稠密相似度，置信度闸门的数据来源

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
        dense_scores[doc_id] = item.get("score")  # 同文档出现在稀疏+稠密时取稠密分

    sorted_ids = sorted(rrf_scores.items(), key=lambda x: x[1], reverse=True)
    top_k = min(top_k, len(sorted_ids))

    return [
        {
            "id": doc_id,
            "score": score,
            "dense_score": dense_scores.get(doc_id),
            "content": doc_contents[doc_id],
        }
        for doc_id, score in sorted_ids[:top_k]
    ]


class RetrievalPipeline:
    """混合检索 Pipeline：融合 BM25 稀疏检索与向量密集检索"""

    def __init__(
        self,
        sparse_retriever, #稀疏检索
        dense_retriever,  #稠密检索
        reranker=None,
        config: Optional[RetrievalConfig] = None,
    ):
        self._sparse = sparse_retriever
        self._dense = dense_retriever
        self._reranker = reranker
        self.config = config or RetrievalConfig()

    def search(self, query: str, top_k: Optional[int] = None) -> List[Dict]:
        """执行检索（末尾过置信度闸门，低置信返回空）。

        主路径是混合（HYBRID）：BM25 + 向量召回 → RRF 融合 → 稠密分数闸门。
        精排（HYBRID_RERANK）是可选项：额外对 RRF 候选做 Cross-Encoder 重排。
        实测依据：200 条测试集上精排准确率未提升（Recall@10 持平 88%）、延迟暴增 30 倍（188ms → 6s），
        故默认 hybrid；精排保留供案例量增长或换 GPU 后切换。
        VECTOR 是精排不可用时的兜底（仅稠密检索）。
        """
        k = top_k if top_k is not None else self.config.top_k
        mode = self.config.mode

        if mode == RetrievalMode.VECTOR:
            results = self._dense_retrieve(query, k)
            for r in results:
                r.setdefault("dense_score", r.get("score"))
            return self._apply_confidence_gate(results, use_rerank_score=False)

        # 混合检索：稀疏 + 密集，分别过采样
        oversample = k * self.config.oversampling_factor
        sparse_results = self._sparse.search(query, top_k=oversample)
        dense_results = self._dense_retrieve(query, oversample)

        fused = reciprocal_rank_fusion(
            sparse_results, dense_results,
            k=self.config.rrf_k, top_k=k,
        )

        # 可选：Cross-Encoder 精排（配置为 HYBRID_RERANK 且 reranker 可用时）
        if mode == RetrievalMode.HYBRID_RERANK and self._reranker is not None:
            fused = self._reranker.rerank(query, fused, top_k=k)
            return self._apply_confidence_gate(fused, use_rerank_score=True)

        return self._apply_confidence_gate(fused, use_rerank_score=False)

    def _apply_confidence_gate(self, results: List[Dict], use_rerank_score: bool) -> List[Dict]:
        """置信度闸门：最高分低于阈值 → 返回空，不把低质量文档喂给下游。

        精排模式用精排分数（score），其余模式用稠密相似度（dense_score）。
        分数缺失（纯 BM25 命中）→ 无法判断，保守放行不误杀。
        """
        if not results:
            return results
        threshold = (
            self.config.rerank_confidence_threshold if use_rerank_score
            else self.config.dense_confidence_threshold
        )
        if threshold is None:
            return results

        top_score = (
            results[0].get("score") if use_rerank_score
            else results[0].get("dense_score", results[0].get("score"))
        )
        if top_score is None:
            return results
        if top_score < threshold:
            logger.info(
                "检索置信度闸门: 最高分 %.4f < 阈值 %.4f，判定无高置信匹配，返回空",
                top_score, threshold,
            )
            return []
        return results

    def _dense_retrieve(self, query: str, top_k: int) -> List[Dict]:
        """密集检索：支持 callable 或带 search() 的对象"""
        if callable(self._dense):
            return self._dense(query, top_k)
        elif hasattr(self._dense, "search"):
            return self._dense.search(query, top_k=top_k)
        else:
            raise TypeError("dense_retriever 必须是 callable 或有 search() 方法")
