"""Worker 2: 日志分析 Agent"""

from backend.agents.base import BaseAgent
from backend.tools.registry import LOGS_TOOLS
from backend.agents import WORKER_REGISTRY
from backend.prompts import LOGS_SYSTEM_PROMPT


class LogsAgent(BaseAgent):
    name = "logs_agent"
    system_prompt = LOGS_SYSTEM_PROMPT
    tools = LOGS_TOOLS


WORKER_REGISTRY["logs"] = LogsAgent()
