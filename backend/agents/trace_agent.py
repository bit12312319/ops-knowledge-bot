"""Worker 3: 链路追踪 Agent"""

from backend.agents.base import BaseAgent
from backend.tools.registry import TRACE_TOOLS
from backend.agents import WORKER_REGISTRY
from backend.prompts import TRACE_SYSTEM_PROMPT


class TraceAgent(BaseAgent):
    name = "trace_agent"
    system_prompt = TRACE_SYSTEM_PROMPT
    tools = TRACE_TOOLS


WORKER_REGISTRY["trace"] = TraceAgent()
