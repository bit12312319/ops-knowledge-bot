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
        results = reciprocal_rank_fusion(sparse, dense, k=60, top_k=5)
        assert len(results) <= 3
        ids = [r["id"] for r in results]
        assert ids[0] == "b" or ids[1] == "b"

    def test_rrf_empty_inputs(self):
        results = reciprocal_rank_fusion([], [], k=60, top_k=5)
        assert results == []

    def test_rrf_single_list(self):
        sparse = [{"id": "a", "score": 3.0, "content": "doc a"}]
        results = reciprocal_rank_fusion(sparse, [], k=60, top_k=5)
        assert len(results) == 1
        assert results[0]["id"] == "a"


class TestRetrievalConfig:
    def test_default_config(self):
        cfg = RetrievalConfig()
        assert cfg.mode == RetrievalMode.HYBRID
        assert cfg.top_k == 5
        assert cfg.oversampling_factor == 3
        assert cfg.rrf_k == 60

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
