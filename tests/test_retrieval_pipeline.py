import pytest
from backend.rag.retrieval_pipeline import (
    RetrievalPipeline,
    reciprocal_rank_fusion,
    RetrievalConfig,
    RetrievalMode,
)


class TestReciprocalRankFusion:
    def test_rrf_merges_two_lists(self):
        sparse = [
            {"id": "a", "score": 3.0, "content": "doc a"},
            {"id": "b", "score": 2.0, "content": "doc b"},
        ]
        dense = [
            {"id": "b", "score": 0.95, "content": "doc b"},
            {"id": "c", "score": 0.90, "content": "doc c"},
        ]
        results = reciprocal_rank_fusion(sparse, dense, k=20, top_k=5)
        assert len(results) <= 3
        ids = [r["id"] for r in results]
        assert ids[0] == "b" or ids[1] == "b"

    def test_rrf_empty_inputs(self):
        results = reciprocal_rank_fusion([], [], k=20, top_k=5)
        assert results == []

    def test_rrf_single_list(self):
        sparse = [{"id": "a", "score": 3.0, "content": "doc a"}]
        results = reciprocal_rank_fusion(sparse, [], k=20, top_k=5)
        assert len(results) == 1
        assert results[0]["id"] == "a"

    def test_rrf_carries_dense_score(self):
        """RRF 融合结果携带稠密相似度（置信度闸门的数据来源）。"""
        sparse = [{"id": "a", "score": 3.0, "content": "doc a"}]
        dense = [{"id": "a", "score": 0.75, "content": "doc a"}]
        results = reciprocal_rank_fusion(sparse, dense, k=20, top_k=5)
        assert results[0]["dense_score"] == 0.75

    def test_rrf_sparse_only_has_no_dense_score(self):
        """纯稀疏命中的文档无稠密分数（dense_score=None），闸门对此保守放行。"""
        sparse = [{"id": "a", "score": 3.0, "content": "doc a"}]
        results = reciprocal_rank_fusion(sparse, [], k=20, top_k=5)
        assert results[0]["dense_score"] is None


class TestRetrievalConfig:
    def test_default_config(self):
        cfg = RetrievalConfig()
        assert cfg.mode == RetrievalMode.HYBRID
        assert cfg.top_k == 5
        assert cfg.oversampling_factor == 3
        assert cfg.rrf_k == 20

    def test_from_string(self):
        cfg = RetrievalConfig.from_mode("vector")
        assert cfg.mode == RetrievalMode.VECTOR
        cfg2 = RetrievalConfig.from_mode("hybrid_rerank")
        assert cfg2.mode == RetrievalMode.HYBRID_RERANK

    def test_invalid_mode(self):
        with pytest.raises(ValueError):
            RetrievalConfig.from_mode("invalid")


class TestRetrievalPipeline:
    @pytest.fixture
    def sample_docs(self):
        return [
            "inventory-service OOM 全量加载内存溢出",
            "CPU 飙升 k8s pod 资源限制",
            "磁盘满日志写入失败 IO 错误",
            "OOM Java heap space inventory 库存查询",
            "支付系统 p99 延迟飙升至 5 秒",
        ]

    @pytest.fixture
    def sample_ids(self):
        return [f"doc-{i}" for i in range(5)]

    def test_pipeline_vector_mode(self, sample_docs, sample_ids):
        from backend.rag.bm25_retriever import BM25Retriever
        config = RetrievalConfig(mode=RetrievalMode.VECTOR, top_k=3)
        sparse = BM25Retriever(sample_docs, sample_ids)
        pipeline = RetrievalPipeline(
            sparse_retriever=sparse,
            dense_retriever=sparse,
            config=config,
        )
        results = pipeline.search("OOM 内存")
        assert len(results) <= 3

    def test_pipeline_hybrid_mode(self, sample_docs, sample_ids):
        from backend.rag.bm25_retriever import BM25Retriever
        config = RetrievalConfig(mode=RetrievalMode.HYBRID, top_k=3)
        retriever = BM25Retriever(sample_docs, sample_ids)
        pipeline = RetrievalPipeline(
            sparse_retriever=retriever,
            dense_retriever=retriever,
            config=config,
        )
        results = pipeline.search("OOM 内存")
        assert len(results) <= 3
        assert len(results) > 0


class TestConfidenceGate:
    """检索置信度闸门：最高分低于阈值 → 返回空，不把低质量文档喂给下游 Agent。

    对应面试/简历点：检索出口加置信度闸门，低分案例不强行推理；
    稠密分数与精排分数是两个分布，分别用各自阈值（面试回答的核心区分）。
    """

    @staticmethod
    def _sparse(items: list):
        """构造符合管线约定（有 .search 方法）的假稀疏检索器。"""
        class _FakeSparse:
            def __init__(self, items):
                self._items = items

            def search(self, query, top_k=None):
                return self._items[:top_k or len(self._items)]
        return _FakeSparse(items)

    @staticmethod
    def _dense(scores: list[float]):
        """构造返回指定稠密分数的假 dense 检索器。"""
        def dense_search(q: str, k: int):
            return [
                {"id": f"doc-{i}", "score": s, "content": f"doc {i}"}
                for i, s in enumerate(scores[:k])
            ]
        return dense_search

    def test_gate_blocks_low_confidence_hybrid(self):
        """hybrid 模式：最高稠密分数低于阈值 → 返回空。"""
        config = RetrievalConfig(
            mode=RetrievalMode.HYBRID, top_k=3, dense_confidence_threshold=0.6,
        )
        pipeline = RetrievalPipeline(
            sparse_retriever=self._sparse([]),
            dense_retriever=self._dense([0.4, 0.3, 0.2]),
            config=config,
        )
        assert pipeline.search("query") == []

    def test_gate_passes_high_confidence_hybrid(self):
        """hybrid 模式：最高稠密分数高于阈值 → 正常返回。"""
        config = RetrievalConfig(
            mode=RetrievalMode.HYBRID, top_k=3, dense_confidence_threshold=0.6,
        )
        pipeline = RetrievalPipeline(
            sparse_retriever=self._sparse([]),
            dense_retriever=self._dense([0.8, 0.5, 0.2]),
            config=config,
        )
        results = pipeline.search("query")
        assert len(results) == 3
        assert results[0]["id"] == "doc-0"

    def test_gate_threshold_none_disabled(self):
        """阈值 None → 闸门关闭，低分也返回。"""
        config = RetrievalConfig(
            mode=RetrievalMode.HYBRID, top_k=3, dense_confidence_threshold=None,
        )
        pipeline = RetrievalPipeline(
            sparse_retriever=self._sparse([]),
            dense_retriever=self._dense([0.1, 0.05]),
            config=config,
        )
        assert len(pipeline.search("query")) == 2

    def test_gate_rerank_mode_uses_rerank_score(self):
        """精排模式：用精排分数做闸门，精排分数低 → 空（尽管稠密分数高）。"""
        class FakeReranker:
            def rerank(self, query, candidates, top_k=5):
                scored = [dict(c, score=0.1) for c in candidates]
                scored.sort(key=lambda x: x["score"], reverse=True)
                return scored[:top_k]

        config = RetrievalConfig(
            mode=RetrievalMode.HYBRID_RERANK, top_k=3,
            dense_confidence_threshold=0.6, rerank_confidence_threshold=0.5,
        )
        pipeline = RetrievalPipeline(
            sparse_retriever=self._sparse([]),
            dense_retriever=self._dense([0.8, 0.7, 0.6]),
            reranker=FakeReranker(),
            config=config,
        )
        assert pipeline.search("query") == []

    def test_gate_dense_score_missing_passes(self):
        """hybrid 模式：稠密分数缺失（纯 BM25 命中）→ 保守放行，不误杀。"""
        config = RetrievalConfig(
            mode=RetrievalMode.HYBRID, top_k=3, dense_confidence_threshold=0.9,
        )
        pipeline = RetrievalPipeline(
            sparse_retriever=self._sparse([{"id": "sparse-only", "score": 3.0, "content": "x"}]),
            dense_retriever=self._dense([]),
            config=config,
        )
        results = pipeline.search("query")
        assert len(results) == 1
        assert results[0]["id"] == "sparse-only"
