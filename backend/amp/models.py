"""AMP 消息模型 —— 多 Agent 上报统一结构化消息。

面试/简历点：State 是信封，协议是信纸格式。AgentMessage 规定消息必须有
哪些字段、字段类型、引用关系与校验规则，让证据可互证、可追溯。
"""

import logging
from enum import Enum
from typing import Optional, Callable, Set

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

# 协议版本：消息格式演进的兼容转换依据
PROTOCOL_VERSION = "1.0"


class MessageType(str, Enum):
    """消息类型：只定义有真实使用场景的三种。"""
    REPORT = "REPORT"    # 汇报观察结果（Worker 结果统一格式）
    ASK = "ASK"          # 拿不定主意，请求 Supervisor 裁决
    PROPOSE = "PROPOSE"  # 提出下一步建议，供 Supervisor 裁断


class AgentMessage(BaseModel):
    """单条 AMP 消息。

    references 引用两类 ID：
      - 工具调用 call_id（工具层，evidence_score 的来源）
      - 前置消息 msg_id（证据互证链）
    """
    msg_id: str = Field(description="消息唯一 ID（uuid）")
    type: MessageType = Field(description="REPORT / ASK / PROPOSE")
    source: str = Field(description="产生该消息的 Agent 名，必须在 WORKER_REGISTRY")
    round: int = Field(description="产生轮次")
    payload: dict = Field(
        description="类型相关载荷：REPORT→{summary,evidence}；ASK→{question}；PROPOSE→{suggestion}"
    )
    references: list[str] = Field(
        default_factory=list,
        description="引用的 call_id 或前置 msg_id（证据互证）",
    )
    # 目前还没有接通 留个接口到后面要扩展的时候再做
    evidence_score: Optional[float] = Field(
        default=None,
        description="工具返回的真实分数（检索相似度等），无则不填；绝不填 LLM 自评分",
    )
    version: str = Field(default=PROTOCOL_VERSION, description="协议版本")


def validate_message(
    msg: AgentMessage,
    known_sources: Set[str],
    reference_validator: Callable[[str], bool],
) -> bool:
    """双重校验（Schema + 规则），非法返回 False（调用方丢弃，不写回 State）。

    - Schema 校验：Pydantic 构造时已保证字段类型/必填（AgentMessage(**raw) 抛 ValidationError）
    - 规则校验：
        1. source 必须在已知 Worker 注册表（防幻觉 source）
        2. references 每个引用必须存在（msg_id 已注册 或 call_id 已记录）
        3. evidence_score 存在则 ∈ [0, 1]
    校验失败静默降级（记日志），不炸链路。
    """
    # 规则 1：source 合法性
    if msg.source not in known_sources:
        logger.info("AMP 校验: source %r 不在注册表，丢弃消息", msg.source)
        return False

    # 规则 2：references 引用一致性
    for ref in msg.references:
        if not reference_validator(ref):
            logger.info("AMP 校验: 悬空引用 %r（消息 %s），丢弃", ref, msg.msg_id)
            return False

    # 规则 3：evidence_score 范围
    if msg.evidence_score is not None and not (0.0 <= msg.evidence_score <= 1.0):
        logger.info("AMP 校验: evidence_score %r 越界（消息 %s），丢弃", msg.evidence_score, msg.msg_id)
        return False

    return True
