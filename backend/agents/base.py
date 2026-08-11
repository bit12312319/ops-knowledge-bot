"""BaseAgent —— Worker Agent 基类，统一 LLM 调用 + 工具执行 + 错误处理"""

import logging
from langchain_core.messages import HumanMessage, SystemMessage
from backend.factory import worker_llm, execute_tool_calls

logger = logging.getLogger(__name__)


class BaseAgent:
    """Worker Agent 基类

    子类只需定义三个字段，不重写 run()：

        class MetricsAgent(BaseAgent):
            name = "metrics_agent"
            system_prompt = "你是一名资深的运维指标分析专家..."
            tools = METRICS_TOOLS

    run() 统一处理 LLM 创建、消息构建、工具调用循环、异常兜底。
    """

    name: str = ""
    system_prompt: str = ""
    tools: list = []

    async def run(self, instruction: str) -> dict:
        """接收指令，执行工具调用循环，返回结构化结果。

        Args:
            instruction: Supervisor 构建的查询指令（可含时间窗口、服务名等上下文）。

        Returns:
            {"agent": self.name, "status": "success"|"error", "analysis": str}
        """
        llm = worker_llm
        messages = [
            SystemMessage(content=self.system_prompt),
            HumanMessage(content=instruction),
        ]
        try:
            analysis = await execute_tool_calls(llm, self.tools, messages)
            logger.info("[%s] 完成, %d 字符", self.name, len(analysis))
            return {"agent": self.name, "status": "success", "analysis": analysis}
        except Exception as e:
            logger.error("[%s] 执行失败: %s", self.name, e)
            return {"agent": self.name, "status": "error",
                    "analysis": f"[{self.name} 执行失败: {str(e)}]"}
