"""Worker 7: 告警分析 Agent"""

from backend.agents.base import BaseAgent
from backend.tools.registry import ALERT_TOOLS
from backend.agents import WORKER_REGISTRY
from backend.prompts import ALERT_SYSTEM_PROMPT


class AlertAgent(BaseAgent):
    name = "alert_agent"
    system_prompt = ALERT_SYSTEM_PROMPT
    tools = ALERT_TOOLS


WORKER_REGISTRY["alert"] = AlertAgent()
