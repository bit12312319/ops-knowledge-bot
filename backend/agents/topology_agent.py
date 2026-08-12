"""Worker 6: 资源拓扑 Agent"""

from backend.agents.base import BaseAgent
from backend.tools.registry import TOPOLOGY_TOOLS
from backend.agents import WORKER_REGISTRY
from backend.prompts import TOPOLOGY_SYSTEM_PROMPT


class TopologyAgent(BaseAgent):
    name = "topology_agent"
    system_prompt = TOPOLOGY_SYSTEM_PROMPT
    tools = TOPOLOGY_TOOLS


WORKER_REGISTRY["topology"] = TopologyAgent()
