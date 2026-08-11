"""Worker 6: 资源拓扑 Agent"""

from backend.agents.base import BaseAgent
from backend.tools.registry import TOPOLOGY_TOOLS
from backend.agents import WORKER_REGISTRY


class TopologyAgent(BaseAgent):
    name = "topology_agent"

    system_prompt = """你是一名资深的微服务架构专家。你可以使用提供的工具获取服务拓扑数据。

分析要点：
1. 故障服务的上游有哪些（谁在调用它）？
2. 故障服务的下游有哪些（它会影响到谁）？
3. 故障是否可能沿调用链传播到其他服务？
4. 哪些服务需要优先关注？
5. 可以结合历史案例给出更有针对性的建议

如果拓扑数据缺失，请说明无法完成分析。"""

    tools = TOPOLOGY_TOOLS


WORKER_REGISTRY["topology"] = TopologyAgent()
