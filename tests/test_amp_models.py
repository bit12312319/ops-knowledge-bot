"""AMP 消息模型测试 —— AgentMessage 字段约束 + 双重校验函数。

对应面试/简历点：AMP 消息写回 State 前过 Schema + 规则双重校验，
防 LLM 幻觉消息污染排查链（source 合法、references 引用一致、evidence_score 在界内）。
"""

import pytest

from backend.amp.models import AgentMessage, MessageType, validate_message


# ---------------------------------------------------------------------------
# AgentMessage 字段约束（Schema 校验）
# ---------------------------------------------------------------------------

def test_report_message_builds():
    """REPORT 消息字段完整构造成功。"""
    msg = AgentMessage(
        msg_id="abc123",
        type=MessageType.REPORT,
        source="logs_agent",
        round=1,
        payload={"summary": "发现 OOM 堆栈"},
        references=["call_1", "call_2"],
    )
    assert msg.type == MessageType.REPORT
    assert msg.version == "1.0"
    assert msg.evidence_score is None
    assert msg.references == ["call_1", "call_2"]


def test_message_requires_required_fields():
    """必填字段缺失 → Pydantic 构造失败（Schema 校验的第一道防线）。"""
    with pytest.raises(Exception):
        AgentMessage(type=MessageType.REPORT, source="logs_agent", round=1)  # 缺 msg_id/payload


def test_ask_and_propose_types():
    """ASK / PROPOSE 消息类型存在且可构造。"""
    ask = AgentMessage(
        msg_id="ask1", type=MessageType.ASK, source="logs_agent", round=1,
        payload={"question": "OOM 是根因吗？"},
    )
    prop = AgentMessage(
        msg_id="p1", type=MessageType.PROPOSE, source="change_agent", round=2,
        payload={"suggestion": "建议回滚 abc1234"},
    )
    assert ask.type == MessageType.ASK
    assert prop.type == MessageType.PROPOSE


# ---------------------------------------------------------------------------
# 双重校验（规则校验）
# ---------------------------------------------------------------------------

def _validator_true(_ref: str) -> bool:
    return True


def test_validate_valid_message():
    """合法消息（source 已知、引用有效）→ 通过。"""
    msg = AgentMessage(
        msg_id="m1", type=MessageType.REPORT, source="logs", round=0,
        payload={"summary": "x"}, references=["c1"],
    )
    assert validate_message(msg, {"logs", "metrics"}, _validator_true) is True


def test_validate_unknown_source_rejected():
    """source 不在注册表 → 丢弃（防 LLM 幻觉出未知 Agent 名）。"""
    msg = AgentMessage(
        msg_id="m1", type=MessageType.REPORT, source="ghost_agent", round=0,
        payload={"summary": "x"},
    )
    assert validate_message(msg, {"logs", "metrics"}, _validator_true) is False


def test_validate_dangling_reference_rejected():
    """references 引用不存在的 ID → 丢弃（悬空引用 = 幻觉证据）。"""
    msg = AgentMessage(
        msg_id="m1", type=MessageType.REPORT, source="logs", round=0,
        payload={"summary": "x"}, references=["ghost_call"],
    )
    assert validate_message(msg, {"logs", "metrics"}, lambda ref: ref != "ghost_call") is False


def test_validate_evidence_score_out_of_range_rejected():
    """evidence_score 越界 → 丢弃。"""
    msg = AgentMessage(
        msg_id="m1", type=MessageType.REPORT, source="logs", round=0,
        payload={"summary": "x"}, evidence_score=1.5,
    )
    assert validate_message(msg, {"logs", "metrics"}, _validator_true) is False


def test_validate_evidence_score_none_passes():
    """evidence_score 为 None（无真实分数）→ 通过，不强制填。"""
    msg = AgentMessage(
        msg_id="m1", type=MessageType.REPORT, source="logs", round=0,
        payload={"summary": "x"},
    )
    assert validate_message(msg, {"logs", "metrics"}, _validator_true) is True
