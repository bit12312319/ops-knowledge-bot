"""动态 token 触发压缩 —— 测试：estimate_tokens / 上下文块两分支 / memory_extract 条件压缩。"""

import asyncio
import json

from langchain_core.messages import HumanMessage, AIMessage

from backend.config import settings
from backend.memory.extract import estimate_tokens
from backend.supervisor import build_context_block
from backend.supervisor.nodes import memory_extract_node


# ============================================================================
# estimate_tokens
# ============================================================================

def test_estimate_tokens_basic():
    assert estimate_tokens("") == 1
    assert estimate_tokens("long" * 1000) > estimate_tokens("short")


# ============================================================================
# build_context_block 两个分支
# ============================================================================

def test_context_block_under_threshold_shows_all(monkeypatch):
    """未超阈值：展示全部对话原文，不截断、不进入压缩模式。"""
    monkeypatch.setattr(settings, "CONTEXT_TOKEN_THRESHOLD", 100000)
    state = {
        "messages": [
            HumanMessage(content="q1"), AIMessage(content="a1"),
            HumanMessage(content="q2"), AIMessage(content="a2"),
        ],
        "conversation_summary": None,
        "recalled_memories": ["【历史回忆】x"],
    }
    block = build_context_block(state)
    assert "## 对话原文" in block
    assert "user: q1" in block and "user: q2" in block
    assert "## 最近对话" not in block
    assert "历史回忆" in block


def test_context_block_over_threshold_compresses(monkeypatch):
    """超阈值：进入压缩模式，只保留摘要 + 最近 CONTEXT_RAW_TURNS 轮。"""
    monkeypatch.setattr(settings, "CONTEXT_TOKEN_THRESHOLD", 1)
    monkeypatch.setattr(settings, "CONTEXT_RAW_TURNS", 1)
    state = {
        "messages": [
            HumanMessage(content="q1"), AIMessage(content="a1"),
            HumanMessage(content="q2"), AIMessage(content="a2"),
        ],
        "conversation_summary": "旧摘要",
        "recalled_memories": [],
    }
    block = build_context_block(state)
    assert "## 本会话累计摘要" in block and "旧摘要" in block
    assert "## 最近对话" in block
    assert "user: q2" in block
    assert "user: q1" not in block


# ============================================================================
# memory_extract_node 条件压缩
# ============================================================================

def _canned_response(payload: dict):
    class _Resp:
        content = json.dumps(payload, ensure_ascii=False)
    return _Resp()


def _patch_llm(monkeypatch):
    """替换 classification_llm：压缩 prompt 含【历史对话】，事实 prompt 不含。"""
    from backend.memory import extract as extract_mod

    async def fake_ainvoke(prompt):
        if "【历史对话】" in prompt:
            return _canned_response({
                "key_facts": ["inventory-service OOM"],
                "updated_summary": "正在排查 inventory-service OOM",
            })
        return _canned_response({"key_facts": ["inventory-service OOM"]})

    fake = type("FakeLLM", (), {})()
    fake.ainvoke = fake_ainvoke  # 实例属性而非类方法，避免绑定自动传 self
    monkeypatch.setattr(extract_mod, "classification_llm", fake)


def _patch_store(monkeypatch, upserted: dict):
    from backend.memory import store, recall

    async def fake_add_message(*a, **k):
        pass

    async def fake_upsert(conversation_id, title=None, summary=None):
        upserted["title"] = title
        upserted["summary"] = summary

    monkeypatch.setattr(store, "async_add_message", fake_add_message)
    monkeypatch.setattr(store, "async_upsert_conversation", fake_upsert)
    monkeypatch.setattr(recall, "add_memory", lambda *a, **k: None)


def test_extract_node_under_threshold_no_summary(monkeypatch):
    """短对话（未超阈值）：只提事实，不更新 conversation_summary；首轮仍设标题。"""
    _patch_llm(monkeypatch)
    upserted = {}
    _patch_store(monkeypatch, upserted)
    monkeypatch.setattr(settings, "CONTEXT_TOKEN_THRESHOLD", 100000)

    state = {
        "messages": [HumanMessage("你好"), AIMessage("我是运维助手")],
        "user_query": "你好",
        "final_answer": "我是运维助手",
        "conversation_id": "c1",
        "conversation_summary": None,
        "round_results": [],
    }
    result = asyncio.run(memory_extract_node(state))
    assert result == {}, "短对话不应更新 conversation_summary"
    assert upserted["summary"] is None, "未压缩时 summary 保持原值"
    assert upserted["title"] == "你好", "首轮应设置标题"


def test_extract_node_over_threshold_updates_summary(monkeypatch):
    """长对话（超阈值）：压缩模式，更新 conversation_summary 并写回。"""
    _patch_llm(monkeypatch)
    upserted = {}
    _patch_store(monkeypatch, upserted)
    monkeypatch.setattr(settings, "CONTEXT_TOKEN_THRESHOLD", 1)

    state = {
        "messages": [
            HumanMessage("q1"), AIMessage("a1"),
            HumanMessage("q2"), AIMessage("a2"),
        ],
        "user_query": "q2",
        "final_answer": "a2",
        "conversation_id": "c1",
        "conversation_summary": None,
        "round_results": [],
    }
    result = asyncio.run(memory_extract_node(state))
    assert result["conversation_summary"] == "正在排查 inventory-service OOM"
    assert upserted["summary"] == "正在排查 inventory-service OOM"
