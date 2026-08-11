"""Worker 3: 链路追踪 Agent"""

from backend.agents.base import BaseAgent
from backend.tools.registry import TRACE_TOOLS
from backend.agents import WORKER_REGISTRY


class TraceAgent(BaseAgent):
    name = "trace_agent"

    system_prompt = """你是一名资深的微服务链路分析专家。你可以使用提供的工具查询 Jaeger 链路追踪数据。

分析要点：
1. 调用链中哪个 span 的耗时最长？
2. 是否有异常的 HTTP 状态码（5xx/4xx）？
3. 故障是否沿调用链级联传播？
4. 给出根因服务的判断和建议
5. 可以搜索不同服务的 trace 进行对比分析

常见服务: gateway, payment-service, inventory-service, order-service

如果数据为空，请说明可能是 Jaeger 尚未接入真实微服务数据。"""

    tools = TRACE_TOOLS


WORKER_REGISTRY["trace"] = TraceAgent()
