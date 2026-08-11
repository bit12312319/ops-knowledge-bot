import pytest
from backend.rag.reranker import BaseReranker, BGEReranker


class TestBaseReranker:
    def test_cannot_instantiate_abstract(self):
        with pytest.raises(TypeError):
            BaseReranker()

    def test_subclass_must_implement_rerank(self):
        class Incomplete(BaseReranker):
            pass
        with pytest.raises(TypeError):
            Incomplete()


def _model_available():
    try:
        from sentence_transformers import CrossEncoder
        m = CrossEncoder("BAAI/bge-reranker-v2-m3", device="cpu", local_files_only=True)
        return True
    except Exception:
        return False

needs_model = pytest.mark.skipif(
    not _model_available(),
    reason="BGE reranker model not available locally"
)

class TestBGEReranker:
    @pytest.fixture
    def candidates(self):
        return [
            {"id": "doc-0", "score": 3.0, "content": "inventory-service OOM 全量加载内存溢出"},
            {"id": "doc-1", "score": 2.5, "content": "CPU 飙升 k8s pod 资源限制"},
            {"id": "doc-2", "score": 2.0, "content": "磁盘满日志写入失败 IO 错误"},
        ]

    @pytest.fixture
    def reranker(self):
        return BGEReranker(model_name="BAAI/bge-reranker-v2-m3")

    @needs_model
    def test_rerank_returns_same_count(self, reranker, candidates):
        results = reranker.rerank("OOM 内存溢出", candidates, top_k=2)
        assert len(results) <= 2
        assert len(results) > 0

    @needs_model
    def test_rerank_preserves_keys(self, reranker, candidates):
        results = reranker.rerank("OOM 内存", candidates, top_k=3)
        for r in results:
            assert "id" in r
            assert "score" in r
            assert "content" in r

    @needs_model
    def test_rerank_reorders_by_relevance(self, reranker, candidates):
        results = reranker.rerank("OOM 内存溢出", candidates, top_k=3)
        top_ids = [r["id"] for r in results]
        assert top_ids[0] == "doc-0"

    @needs_model
    def test_rerank_empty_candidates(self, reranker):
        results = reranker.rerank("query", [], top_k=3)
        assert results == []

    def test_reranker_disabled_mode(self, candidates):
        results = BGEReranker.rerank_disabled("query", candidates, top_k=2)
        assert len(results) == 2
        assert results[0]["id"] == candidates[0]["id"]
