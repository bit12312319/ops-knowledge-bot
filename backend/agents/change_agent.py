"""Worker 4: 变更审查 Agent"""

from backend.agents.base import BaseAgent
from backend.tools.registry import CHANGE_TOOLS
from backend.agents import WORKER_REGISTRY
from backend.prompts import CHANGE_SYSTEM_PROMPT


class ChangeAgent(BaseAgent):
    name = "change_agent"
    system_prompt = CHANGE_SYSTEM_PROMPT
    tools = CHANGE_TOOLS


WORKER_REGISTRY["change"] = ChangeAgent()
