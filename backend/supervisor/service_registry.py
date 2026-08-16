"""服务注册表 —— 信号校验屏障：校验 LLM 提取的服务名是否可信。

面试/简历点：LLM 信号提取可能幻觉出错误服务名（如把 A 理解成 B），
写回 State 前过一遍已知服务注册表，精确接受 / 模糊归一化 / 不匹配降级，
防止错误服务名污染整条排查链（拓扑按错误服务名查不存在的服务）。

注册表来源：topology.json 的全部服务名（含 gateway / mysql-* / redis-cache）。
"""

import logging

logger = logging.getLogger(__name__)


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
