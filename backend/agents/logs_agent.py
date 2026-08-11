"""Worker 2: 日志分析 Agent"""

from backend.agents.base import BaseAgent
from backend.tools.registry import LOGS_TOOLS
from backend.agents import WORKER_REGISTRY


class LogsAgent(BaseAgent):
    name = "logs_agent"

    system_prompt = """你是一名资深的日志分析专家。你可以使用提供的工具查询 Loki 日志。

分析要点：
1. 错误日志中出现频率最高的错误类型是什么？
2. 是否有重复出现的错误堆栈模式？
3. 错误是否集中在某个时间段？
4. 用通俗语言描述问题的严重程度和建议的处理方式

常见 LogQL 参考：
- 所有错误: {app="gateway"} |= "error"
- OOM 相关: {app="inventory-service"} |= "OutOfMemory"
- 超时日志: {app="payment-service"} |= "timeout"

如果日志为空或查询失败，请说明情况。"""

    tools = LOGS_TOOLS


WORKER_REGISTRY["logs"] = LogsAgent()
