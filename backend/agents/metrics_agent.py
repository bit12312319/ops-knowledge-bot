"""Worker 1: 指标分析 Agent"""

from backend.agents.base import BaseAgent
from backend.tools.registry import METRICS_TOOLS
from backend.agents import WORKER_REGISTRY
from backend.prompts import METRICS_SYSTEM_PROMPT


class MetricsAgent(BaseAgent):
    name = "metrics_agent"
    system_prompt = METRICS_SYSTEM_PROMPT
    tools = METRICS_TOOLS


WORKER_REGISTRY["metrics"] = MetricsAgent()
