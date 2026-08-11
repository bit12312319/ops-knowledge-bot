import pytest
from backend.rag.bm25_retriever import BM25Retriever, tokenize_chinese


class TestTokenizeChinese:
    def test_basic_tokenization(self):
        tokens = tokenize_chinese("支付系统 p99 延迟飙升至 5 秒")
        assert "支付" in tokens or "系统" in tokens
        assert "p99" in tokens
        assert len(tokens) > 3

    def test_empty_string(self):
        assert tokenize_chinese("") == []

    def test_english_only(self):
        tokens = tokenize_chinese("OOM heap space error")
        assert "oom" in tokens
        assert "heap" in tokens
        assert "space" in tokens

    def test_stopwords_filtered(self):
        tokens = tokenize_chinese("这是一个关于内存的的问题")
        assert "的" not in tokens


class TestBM25Retriever:
    @pytest.fixture
    def sample_docs(self):
        return [
            "inventory-service OOM 全量加载内存溢出",
            "CPU 飙升 k8s pod 资源限制",
            "磁盘满日志写入失败 IO 错误",
            "OOM Java heap space inventory 库存查询",
        ]

    @pytest.fixture
    def retriever(self, sample_docs):
        ids = [f"doc-{i}" for i in range(len(sample_docs))]
        return BM25Retriever(documents=sample_docs, ids=ids)

    def test_index_build(self, retriever):
        assert retriever.doc_count == 4
        assert len(retriever.ids) == 4

    def test_search_returns_results(self, retriever):
        results = retriever.search("OOM 内存", top_k=2)
        assert len(results) >= 1
        for r in results:
            assert "id" in r
            assert "score" in r
            assert "content" in r
            assert r["score"] > 0

    def test_search_oom_relevance(self, retriever):
        results = retriever.search("OOM 内存", top_k=3)
        top_ids = [r["id"] for r in results]
        assert "doc-0" in top_ids or "doc-3" in top_ids

    def test_search_top_k_respected(self, retriever):
        results = retriever.search("内存", top_k=1)
        assert len(results) == 1

    def test_empty_query(self, retriever):
        results = retriever.search("", top_k=3)
        assert results == []

    def test_no_documents(self):
        retriever = BM25Retriever(documents=[], ids=[])
        assert retriever.doc_count == 0
        assert retriever.search("query", top_k=3) == []
