"""上下文块确定性测试（无 LLM）：摘要 + 最近 N 轮 + 历史回忆注入。"""

from langchain_core.messages import HumanMessage, AIMessage

from backend.supervisor import build_context_block


def test_context_block_contains_summary_recent_and_recalled():
    state = {
        "conversation_summary": "正在排查 payment-service 延迟，已定位 inventory-service OOM",
        "messages": [
            HumanMessage(content="支付服务延迟飙升，排查一下"),
            AIMessage(content="根因是 inventory-service 内存溢出"),
            HumanMessage(content="那日志呢"),
            AIMessage(content="日志显示 02:03 起大量 OOM 堆栈"),
        ],
        "recalled_memories": ["【历史回忆】2026-08-05 会话: 上次 OOM 通过回滚解决"],
        "user_query": "那日志呢",
    }

    block = build_context_block(state)

    assert "正在排查 payment-service 延迟" in block
    assert "支付服务延迟飙升" in block
    assert "那日志呢" in block
    assert "02:03" in block
    assert "【历史回忆】" in block
    assert "上次 OOM" in block


def test_context_block_empty_without_content():
    state = {
        "conversation_summary": None,
        "messages": [],
        "recalled_memories": [],
    }
    assert build_context_block(state) == ""
