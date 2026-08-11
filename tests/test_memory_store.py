"""SQLite 对话库 CRUD 测试（真实临时 SQLite，无 LLM）。"""

from backend.memory.store import (
    init_db,
    upsert_conversation,
    add_message,
    list_conversations,
    get_conversation,
    delete_conversation_rows,
)


def test_full_crud_flow(temp_data_dirs):
    init_db()
    conv_id = "conv-1"

    # 插入会话
    upsert_conversation(conv_id, title="支付延迟排查", summary="正在排查 payment-service")
    conv = get_conversation(conv_id)
    assert conv["title"] == "支付延迟排查"
    assert conv["messages"] == []

    # 追加消息（含 round_data）
    add_message(conv_id, "user", "支付服务延迟飙升", [{"round": 0, "worker": "metrics", "summary": "p99=5.2s"}])
    add_message(conv_id, "assistant", "根因是 inventory-service OOM", [{"round": 0, "worker": "metrics", "summary": "p99=5.2s"}])

    conv = get_conversation(conv_id)
    assert len(conv["messages"]) == 2
    assert conv["messages"][0]["role"] == "user"
    assert conv["messages"][0]["round_data"][0]["worker"] == "metrics"
    assert conv["messages"][1]["role"] == "assistant"

    # 更新摘要（None 保留原值）
    upsert_conversation(conv_id, summary="已定位 inventory OOM")
    assert get_conversation(conv_id)["summary"] == "已定位 inventory OOM"
    upsert_conversation(conv_id)  # title/summary 都 None
    assert get_conversation(conv_id)["title"] == "支付延迟排查"

    # 列表倒序
    upsert_conversation("conv-2", title="磁盘告警")
    lst = list_conversations()
    assert lst[0]["id"] == "conv-2"

    # 删除：不存在也算成功
    delete_conversation_rows("conv-1")
    assert get_conversation("conv-1") is None
    delete_conversation_rows("conv-1")  # 幂等


def test_get_missing_returns_none(temp_data_dirs):
    init_db()
    assert get_conversation("nope") is None
