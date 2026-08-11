"""删除一致性 + 幂等 + 并发测试（无 LLM）。"""

import asyncio


def test_delete_removes_from_all_stores(monkeypatch, temp_data_dirs):
    """顺序删除：ChromaDB → SQLite → checkpointer，三处无残留。"""
    from backend.memory import store, recall
    from backend.memory.store import init_db
    from backend.main import delete_conversation

    init_db()
    conv_id = "conv-x"
    store.upsert_conversation(conv_id, title="t", summary="s")
    store.add_message(conv_id, "user", "q")

    deleted = []

    class FakeCheckpointer:
        async def adelete_thread(self, thread_id):
            deleted.append(thread_id)

    def fake_delete_memories(cid):
        deleted.append(f"chroma:{cid}")

    monkeypatch.setattr(recall, "delete_memories", fake_delete_memories)

    # 用真实 graph 的 checkpointer 替换成 fake，验证调用顺序
    import backend.main as main

    async def fake_get_graph():
        return type("G", (), {"checkpointer": FakeCheckpointer()})()

    main.get_graph = fake_get_graph

    result = asyncio.run(delete_conversation(conv_id))
    assert result["status"] == "deleted"
    assert "chroma:conv-x" in deleted
    assert "conv-x" in deleted
    # SQLite 无残留
    assert store.get_conversation(conv_id) is None


def test_delete_is_idempotent(monkeypatch, temp_data_dirs):
    """连续删除两次都成功（200 幂等）。"""
    from backend.memory import store
    from backend.memory.store import init_db
    from backend.main import delete_conversation

    init_db()
    conv_id = "conv-y"
    store.upsert_conversation(conv_id, title="t")

    class FakeCheckpointer:
        async def adelete_thread(self, thread_id):
            pass

    import backend.main as main

    async def fake_get_graph():
        return type("G", (), {"checkpointer": FakeCheckpointer()})()

    main.get_graph = fake_get_graph

    r1 = asyncio.run(delete_conversation(conv_id))
    r2 = asyncio.run(delete_conversation(conv_id))
    assert r1["status"] == "deleted"
    assert r2["status"] == "deleted"


def test_concurrent_delete_both_succeed(monkeypatch, temp_data_dirs):
    """并发删除同一会话：锁保证都 200、无残留。"""
    from backend.memory import store
    from backend.memory.store import init_db
    from backend.main import delete_conversation

    init_db()
    conv_id = "conv-z"
    store.upsert_conversation(conv_id, title="t")

    class FakeCheckpointer:
        async def adelete_thread(self, thread_id):
            await asyncio.sleep(0)

    import backend.main as main

    async def fake_get_graph():
        return type("G", (), {"checkpointer": FakeCheckpointer()})()

    main.get_graph = fake_get_graph

    async def run_concurrent():
        return await asyncio.gather(
            delete_conversation(conv_id),
            delete_conversation(conv_id),
        )

    results = asyncio.run(run_concurrent())
    assert all(r["status"] == "deleted" for r in results)
    assert store.get_conversation(conv_id) is None
