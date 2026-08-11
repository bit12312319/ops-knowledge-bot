"""降级测试：Chroma 不可达 / 抽取失败时不崩主流程。"""


def test_recall_degrades_on_chroma_failure(monkeypatch, temp_data_dirs):
    from backend.memory import recall

    # 按模块路径 patch：get_client 抛异常
    def boom_client(*a, **k):
        raise RuntimeError("chroma down")

    monkeypatch.setattr("backend.tools.chroma_tool.get_client", boom_client)
    assert recall.search_memories("query") == []
    assert recall.delete_memories("conv-x") is None  # 不抛


def test_extract_degrades_on_llm_failure(monkeypatch, temp_data_dirs):
    from backend.memory import extract

    class BoomLLM:
        async def ainvoke(self, *a, **k):
            raise RuntimeError("llm down")

    monkeypatch.setattr(extract, "classification_llm", BoomLLM())
    result = asyncio_run(extract.extract_memory("q", "a", ""))
    assert result is None


def test_extract_degrades_on_bad_json(monkeypatch, temp_data_dirs):
    from backend.memory import extract

    class Resp:
        content = "不是 JSON"

    class FakeLLM:
        async def ainvoke(self, *a, **k):
            return Resp()

    monkeypatch.setattr(extract, "classification_llm", FakeLLM())
    result = asyncio_run(extract.extract_memory("q", "a", ""))
    assert result is None


def asyncio_run(coro):
    import asyncio
    return asyncio.run(coro)
