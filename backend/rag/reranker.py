"""Cross-Encoder 重排序器 —— 基于 BGE reranker"""

from abc import ABC, abstractmethod
from typing import List, Dict
import logging

logger = logging.getLogger(__name__)


class BaseReranker(ABC):
    """重排序器基类"""

    @abstractmethod
    def rerank(
        self, query: str, candidates: List[Dict], top_k: int = 5
    ) -> List[Dict]:
        """对候选文档进行重排序，返回排序后的结果"""
        ...


class BGEReranker(BaseReranker):
    """基于 BAAI/bge-reranker-v2-m3 的 Cross-Encoder 重排序器

    使用语义相似度模型对候选文档进行精排，提升最终检索质量
    """

    def __init__(self, model_name: str = "BAAI/bge-reranker-v2-m3"):
        self._model_name = model_name
        self._model = None

    @property
    def model(self):
        """延迟加载 Cross-Encoder 模型"""
        if self._model is None:
            from sentence_transformers import CrossEncoder
            self._model = CrossEncoder(self._model_name, device="cpu", local_files_only=True)
            logger.info(f"正在加载重排序模型: {self._model_name}")
        return self._model

    def rerank(
        self, query: str, candidates: List[Dict], top_k: int = 5
    ) -> List[Dict]:
        """使用 Cross-Encoder 对候选文档打分并排序"""
        if not candidates:
            return []
        pairs = [(query, c["content"]) for c in candidates]
        scores = self.model.predict(pairs, show_progress_bar=False)
        scored = []
        for candidate, score in zip(candidates, scores):
            item = dict(candidate)
            item["score"] = float(score)
            scored.append(item)
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]

    @staticmethod
    def rerank_disabled(
        query: str, candidates: List[Dict], top_k: int = 5
    ) -> List[Dict]:
        """禁用重排序，直接返回截断结果"""
        return candidates[:top_k]
