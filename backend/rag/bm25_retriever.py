"""BM25 检索器 —— 基于 jieba 分词"""

import jieba
from rank_bm25 import BM25Okapi
from typing import List, Dict

# 停用词表
STOPWORDS = set([
    "的", "了", "在", "是", "我", "有", "和", "就", "不", "人", "都", "一",
    "一个", "上", "也", "很", "到", "说", "要", "去", "你", "会", "着",
    "没有", "看", "好", "自己", "这", "他", "她", "它", "们", "那", "些",
    "什么", "怎么", "为什么", "如何", "可以", "已经", "还是", "或者",
    "但是", "因为", "所以", "如果", "虽然", "然而", "不过", "而且",
])


def tokenize_chinese(text: str) -> List[str]:
    """使用 jieba 进行中文分词并过滤停用词"""
    if not text or not text.strip():
        return []
    tokens = jieba.lcut(text)
    return [
        t.strip().lower()
        for t in tokens
        if t.strip() and t.strip() not in STOPWORDS
    ]


class BM25Retriever:
    """轻量级 BM25 检索器"""

    def __init__(self, documents: List[str], ids: List[str]):
        if len(documents) != len(ids):
            raise ValueError(
                f"documents 和 ids 长度不匹配: "
                f"{len(documents)} vs {len(ids)}"
            )
        self.ids = list(ids)
        self._raw_docs = list(documents)
        self._tokenized_docs = [tokenize_chinese(doc) for doc in documents]
        self._index = BM25Okapi(self._tokenized_docs) if documents else None

    @property
    def doc_count(self) -> int:
        """返回文档数量"""
        return len(self._raw_docs)

    def search(self, query: str, top_k: int = 15) -> List[Dict]:
        """执行 BM25 检索"""
        if not query or not query.strip() or self._index is None:
            return []
        query_tokens = tokenize_chinese(query)
        if not query_tokens:
            return []
        scores = self._index.get_scores(query_tokens)
        indexed = list(enumerate(scores))
        indexed.sort(key=lambda x: x[1], reverse=True)
        top_k = min(top_k, self.doc_count)
        results = []
        for idx, score in indexed[:top_k]:
            if score > 0:
                results.append({
                    "id": self.ids[idx],
                    "score": float(score),
                    "content": self._raw_docs[idx],
                })
        return results
