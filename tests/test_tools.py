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
