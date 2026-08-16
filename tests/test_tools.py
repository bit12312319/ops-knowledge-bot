"""工具层测试 —— LangChain args_schema 必须匹配 execute 真实签名，不能暴露 **kwargs"""

import inspect


def test_tool_schema_matches_real_signature():
    """query_prometheus(promql) 的 schema 应只有 promql，不能是 {kwargs: object}"""
    from backend.tools.registry import registry

    tool = registry.get("query_prometheus")
    schema = tool.to_langchain_tool().args_schema.model_json_schema()
    props = schema["properties"]

    assert "promql" in props, f"schema 缺真实参数 promql，实际 properties={props}"
    assert "kwargs" not in props, f"schema 暴露了 **kwargs，LLM 会被误导，实际 properties={props}"
    assert schema["required"] == ["promql"]


def test_tool_schema_optional_defaults():
    """带默认值的参数应是可选，必填参数应列入 required"""
    from backend.tools.registry import registry

    tool = registry.get("query_prometheus_range")  # (promql, start, end, step="1m")
    schema = tool.to_langchain_tool().args_schema.model_json_schema()
    props = schema["properties"]

    assert set(props) == {"promql", "start", "end", "step"}, f"实际 properties={props}"
    assert "step" not in schema["required"], "step 有默认值不应必填"
    assert set(schema["required"]) == {"promql", "start", "end"}


def test_execute_signature_used_for_schema():
    """to_langchain_tool 应从 execute 的 __signature__ 推断，而不是 _run 的 **kwargs"""
    from backend.tools.registry import registry

    tool = registry.get("get_cpu_usage")  # 无参数
    sig = inspect.signature(type(tool).execute)
    schema = tool.to_langchain_tool().args_schema.model_json_schema()
    assert sig.parameters == {}, f"get_cpu_usage 不应有参数，实际 {sig.parameters}"
    assert schema["properties"] == {}, f"无参工具 schema 应为空，实际 {schema['properties']}"


def test_search_history_cases_returns_no_high_confidence_signal(monkeypatch):
    """置信度闸门判定无高置信匹配（管线返回空）→ 工具返回显式信号，不返回空列表。

    对应面试/简历点：低置信文档不喂给 Agent 强行推理，历史 Worker 明确报告无匹配，
    汇总时不会把历史案例当依据，结论完全落在实时观测数据上。
    """
    import backend.tools.chroma_tool as ct

    class FakePipeline:
        def search(self, query, top_k=None):
            return []

    class FakeCollection:
        pass

    class FakeClient:
        def get_collection(self, name, embedding_function=None):
            return FakeCollection()

    monkeypatch.setattr(ct, "_get_retrieval_pipeline", lambda collection: FakePipeline())
    monkeypatch.setattr(ct, "get_client", lambda: FakeClient())
    monkeypatch.setattr(ct, "get_embedding_function", lambda: object())

    result = ct.search_history_cases("某个与知识库无关的问题")
    assert len(result) == 1
    assert result[0].get("no_high_confidence") is True
