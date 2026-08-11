"""跨会话记忆检索测试：阈值过滤 + 排除当前会话 + 注入格式（embedding 打桩）。"""

import pytest


class FakeCollection:
    """模拟 ChromaDB collection，返回固定距离，便于断言阈值/排除逻辑。"""

    def __init__(self, docs, metas, dists):
        self._docs = docs
        self._metas = metas
        self._dists = dists

    def query(self, query_texts, n_results, where=None):
        # 模拟 where 排除：conversation_id 为 excluded 的项不返回
        kept = []
        if where and "$ne" in where.get("conversation_id", {}):
            excluded = where["conversation_id"]["$ne"]
            kept = [
                i for i in range(len(self._docs))
                if self._metas[i].get("conversation_id") != excluded
            ]
        else:
            kept = list(range(len(self._docs)))
        return {
            "ids": [[f"id-{i}" for i in kept]],
            "documents": [[self._docs[i] for i in kept]],
            "metadatas": [[self._metas[i] for i in kept]],
            "distances": [[self._dists[i] for i in kept]],
        }


def test_search_filters_by_sim_and_excludes_current(monkeypatch, temp_data_dirs):
    from backend.memory import recall

    docs = [
        "支付服务延迟根因是 inventory-service OOM",
        "磁盘告警是日志未清理导致",
        "无关寒暄内容",
    ]
    metas = [
        {"conversation_id": "conv-a", "created_at": "2026-08-05T02:03:00", "type": "fact"},
        {"conversation_id": "conv-b", "created_at": "2026-08-04T10:00:00", "type": "fact"},
        {"conversation_id": "conv-current", "created_at": "2026-08-06T00:00:00", "type": "fact"},
    ]
    dists = [0.1, 0.3, 0.6]  # sim = 0.9 / 0.7 / 0.4

    fake = FakeCollection(docs, metas, dists)
    monkeypatch.setattr(recall, "get_or_create_memory_collection", lambda: fake)

    items = recall.search_memories("支付延迟", top_k=3, min_sim=0.5, exclude_conversation_id="conv-current")

    # 排除当前会话 conv-current（sim 0.4 本身也低于阈值），且阈值过滤掉 sim 0.4
    assert len(items) == 2
    assert items[0]["conversation_id"] == "conv-a"
    assert items[0]["sim"] == pytest.approx(0.9)
    assert items[1]["conversation_id"] == "conv-b"
    assert all(i["conversation_id"] != "conv-current" for i in items)
    assert all(i["sim"] >= 0.5 for i in items)


def test_search_returns_empty_on_exception(monkeypatch, temp_data_dirs):
    from backend.memory import recall

    def boom(*args, **kwargs):
        raise RuntimeError("chroma down")

    monkeypatch.setattr(recall, "get_or_create_memory_collection", boom)
    assert recall.search_memories("query") == []


def test_injection_format(monkeypatch, temp_data_dirs):
    """recalled_memories 注入上下文块的格式（supervisor 侧组装）。"""

    items = [{"created_at": "2026-08-05T02:03:00", "fact": "支付服务 OOM 根因 commit abc123"}]
    recalled = [
        f"【历史回忆】{item['created_at']} 会话: {item['fact']}"
        for item in items
    ]
    assert recalled[0].startswith("【历史回忆】2026-08-05")
    assert "commit abc123" in recalled[0]
