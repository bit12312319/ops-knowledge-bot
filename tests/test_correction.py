"""结论纠错单元测试 —— 标记、唯一 ID、降级、召回。"""
import pytest

import backend.memory.correction as correction
from backend.memory.recall import search_memories


class _FakeCollection:
    """最小 fake：记录 add，get 返回已存数据（模拟 Chroma collection）。"""
    def __init__(self):
        self.docs = []
    def add(self, ids, documents, metadatas):
        for i, d, m in zip(ids, documents, metadatas):
            self.docs.append({"id": i, "document": d, "metadata": m})
    def get(self):
        return {
            "ids": [x["id"] for x in self.docs],
            "documents": [x["document"] for x in self.docs],
            "metadatas": [x["metadata"] for x in self.docs],
        }


def test_add_correction_writes_marked_fact(monkeypatch):
    coll = _FakeCollection()
    monkeypatch.setattr(correction, "get_or_create_memory_collection", lambda: coll)
    correction.add_correction("c1", "根因是 payment-service 超时配置错误", "根因是 OOM")
    assert len(coll.docs) == 1
    d = coll.docs[0]
    assert d["document"].startswith("【人工纠正】")
    assert "纠正前" in d["document"]
    assert d["metadata"]["conversation_id"] == "c1"
    assert d["metadata"]["type"] == "fact"


def test_two_corrections_distinct_ids(monkeypatch):
    """同一会话连写两条，ID 必须不同（Codex 评审：防同微秒覆盖）。"""
    coll = _FakeCollection()
    monkeypatch.setattr(correction, "get_or_create_memory_collection", lambda: coll)
    correction.add_correction("c1", "结论一")
    correction.add_correction("c1", "结论二")
    assert len(coll.docs) == 2
    assert coll.docs[0]["id"] != coll.docs[1]["id"]


def test_degraded_when_collection_unavailable(monkeypatch):
    """Chroma 不可用 → 不抛异常。"""
    monkeypatch.setattr(correction, "get_or_create_memory_collection", lambda: None)
    correction.add_correction("c1", "x")  # 不抛


def test_search_recalls_correction(monkeypatch, temp_data_dirs):
    """真实 Chroma 路径：写入后可被 search_memories 召回（与 test_memory_recall 同条件）。"""
    correction.add_correction("c-seed", "payment-service 超时配置错误导致延迟飙升")
    items = search_memories("支付延迟原因", top_k=5, min_sim=0.0)
    assert any("【人工纠正】" in it["fact"] for it in items)


def test_recall_bubbles_corrections_first(monkeypatch):
    """人工纠正记忆必须排在普通记忆前面（Codex 评审：高可信信号不被相似度排序淹没）。"""
    import asyncio
    from backend.supervisor import memory_recall_node

    items = [
        {"conversation_id": "a", "created_at": "t1", "fact": "普通记忆：磁盘 IO 高", "sim": 0.9},
        {"conversation_id": "b", "created_at": "t2", "fact": "【人工纠正】根因是超时配置", "sim": 0.8},
        {"conversation_id": "c", "created_at": "t3", "fact": "普通记忆：连接池耗尽", "sim": 0.7},
    ]
    def fake_search(query, exclude_conversation_id=None):
        return items
    monkeypatch.setattr("backend.memory.recall.search_memories", fake_search)

    out = asyncio.run(memory_recall_node({"user_query": "q", "conversation_id": "x"}))
    recalled = out["recalled_memories"]
    assert "【人工纠正】" in recalled[0], "人工纠正记忆必须排最前"


def test_recall_without_correction_keeps_order(monkeypatch):
    """无人工纠正时，普通记忆保持检索返回的相对顺序（3 条才能暴露打乱顺序的 bug）。"""
    import asyncio
    from backend.supervisor import memory_recall_node

    items = [
        {"conversation_id": "a", "created_at": "t1", "fact": "普通记忆一", "sim": 0.9},
        {"conversation_id": "b", "created_at": "t2", "fact": "普通记忆二", "sim": 0.8},
        {"conversation_id": "c", "created_at": "t3", "fact": "普通记忆三", "sim": 0.7},
    ]
    def fake_search(query, exclude_conversation_id=None):
        return items
    monkeypatch.setattr("backend.memory.recall.search_memories", fake_search)

    out = asyncio.run(memory_recall_node({"user_query": "q", "conversation_id": "x"}))
    recalled = out["recalled_memories"]
    assert len(recalled) == 3
    # sort(key=含【人工纠正】) 对全 False 键是稳定排序：相对顺序必须保持
    assert "普通记忆一" in recalled[0]
    assert "普通记忆二" in recalled[1]
    assert "普通记忆三" in recalled[2]
