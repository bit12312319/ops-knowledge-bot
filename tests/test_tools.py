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


def test_all_mcp_tools_excludes_dangerous_tools():
    """MCP 面绝不能暴露 dangerous 写工具（LLM 有建议权、没有执行权，执行权归 HITL 审批闸门）。"""
    from backend.tools.registry import registry

    mcp_names = {t.name for t in registry.all_mcp_tools}
    dangerous = {name for name, t in registry.items() if t.dangerous}
    assert dangerous, "应存在 dangerous 工具（否则本测试失去意义）"
    assert not (dangerous & mcp_names), f"MCP 泄漏危险写工具: {dangerous & mcp_names}"
    # 只读工具仍应完整暴露
    for read_name in ["get_cpu_usage", "query_prometheus", "query_loki",
                      "search_knowledge_base", "get_service_topology"]:
        assert read_name in mcp_names


def test_dangerous_tool_bypasses_short_cache():
    """写工具必须旁路短缓存：窗口内重复调用不会命中第一次的陈旧结果。"""
    import asyncio
    from backend.tools.base import tool_action

    calls = {"n": 0}

    @tool_action(name="test_dangerous_write", dangerous=True, description="测试写工具")
    async def _dangerous(service: str):
        calls["n"] += 1
        return f"[执行] {service} 第 {calls['n']} 次"

    r1 = asyncio.run(_dangerous(service="svc"))
    r2 = asyncio.run(_dangerous(service="svc"))
    assert calls["n"] == 2, f"写工具不应命中缓存，实际执行次数 {calls['n']}"


def test_read_tool_still_caches_within_ttl():
    """对照：只读工具窗口内重复调用命中缓存（防把缓存逻辑改坏）。"""
    import asyncio
    from backend.tools.base import tool_action

    calls = {"n": 0}

    @tool_action(name="test_read_cached", dangerous=False, description="测试只读工具")
    async def _read(service: str):
        calls["n"] += 1
        return f"[查询] {service} 第 {calls['n']} 次"

    r1 = asyncio.run(_read(service="svc"))
    r2 = asyncio.run(_read(service="svc"))
    assert calls["n"] == 1, f"只读工具应命中缓存，实际执行次数 {calls['n']}"
