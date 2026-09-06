"""服务注册表 —— 信号校验屏障：校验 LLM 提取的服务名是否可信。

写回 State 前过一遍已知服务注册表，精确接受 / 模糊归一化 / 不匹配降级，
防止错误服务名污染整条排查链（拓扑按错误服务名查不存在的服务）。

注册表来源：topology.json 的全部服务名（含 gateway / mysql-* / redis-cache）。

"防幻觉屏障"：
    LLM 说的服务名必须在拓扑图里真实存在，
    LLM 引用的证据必须在记录里真实存在，
    否则一律降级处理，不让虚假信息污染整条排查链。
"""

import logging
import re

logger = logging.getLogger(__name__)

# 时间窗口格式：HH:MM-HH:MM（如 02:03-02:08），允许 dash 两侧有空格
_TIME_RANGE_RE = re.compile(r"^\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}$")


def get_known_services() -> set[str]:
    """已知服务注册表：topology.json 全部服务名（小写）。"""
    from backend.tools.topology_tool import load_topology

    topo = load_topology()
    services: set[str] = set()
    if isinstance(topo, dict):
        for svc in topo.get("services", []):
            name = svc.get("name")
            if name:
                services.add(str(name).lower())
    return services


def normalize_service_name(raw: str | None) -> str | None:
    """归一化 LLM 提取的服务名，返回注册表内的小写规范名；匹配不上返回 None。

    三档处理（对齐面试回答）：
    1. 精确匹配（大小写不敏感）→ 接受
    2. 空格转横线后匹配（mysql payments → mysql-payments）→ 接受
    3. 缺 -service 后缀补全后匹配（inventory → inventory-service）→ 接受
    4. 均不匹配 → None（信号降级为空字段，原始线索仍在 Worker 结果里不丢）
    """
    if not raw:
        return None

    known = get_known_services()
    candidate = str(raw).strip().lower()

    # 1. 精确匹配
    if candidate in known:
        return candidate

    # 2. 空格转横线
    dashed = candidate.replace(" ", "-")
    if dashed in known:
        return dashed

    # 3. 补 -service 后缀（已带后缀的不重复补）
    if not candidate.endswith("-service"):
        appended = candidate + "-service"
        if appended in known:
            return appended
        appended_dashed = dashed + "-service"
        if appended_dashed in known:
            return appended_dashed

    logger.info("服务名归一化未命中（降级为空字段）: %r", raw)
    return None


def is_valid_time_range(raw: str | None) -> bool:
    """校验 LLM 提取的时间窗口是否为 HH:MM-HH:MM；不合法返回 False（信号降级为空字段）。

    与 normalize_service_name 同理：防 LLM 幻觉出格式错误的时间窗口污染排查链。
    仅校验格式，不校验时间合理性（如 25:99 这类不做深度判断，保守放行避免误杀）。
    """
    if not raw:
        return False
    return bool(_TIME_RANGE_RE.match(str(raw).strip()))


# ============================================================================
# AMP msg 注册表 —— 记录已产生的消息 ID，供 references 引用一致性校验
# ============================================================================

_registered_msg_ids: set[str] = set()


def register_message(msg_id: str) -> None:
    """注册一条已写回 State 的 AMP 消息 ID（供后续消息引用）。"""
    if msg_id:
        _registered_msg_ids.add(msg_id)


def is_reference_valid(ref: str) -> bool:
    """校验 AMP 消息的 references 引用是否有效。

    ref 可以是：
      - 已注册的 msg_id（证据互证：消息引用前置消息）
      - 工具调用 call_id（工具层证据，存在则已记录）
    任一命中即合法；否则视为悬空引用（幻觉），拒绝。
    """
    if ref in _registered_msg_ids:
        return True
    from backend.amp.call_log import call_log  # 函数内 import，避免循环导入

    return ref in call_log


def clear_msg_registry() -> None:
    """查询开始重置 msg 注册表（与 call_log 同步清空）。"""
    _registered_msg_ids.clear()
