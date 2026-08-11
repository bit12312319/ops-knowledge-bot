"""Worker 5: 历史案例检索 Agent —— Query Rewriting + 轮次限制"""

from backend.agents.base import BaseAgent
from backend.tools.registry import HISTORY_TOOLS
from backend.agents import WORKER_REGISTRY
from backend.config import settings

REWRITE_PROMPT = """你是一个运维查询改写器。用户输入的是简短的口语化运维问题。

你的任务：把用户的问题扩展成一段详细的故障描述，包含可能的症状、涉及的技术组件、典型原因。
用扩展后的描述去检索历史案例库，可以提高命中率。

示例：
输入："服务器 CPU 飙升到 90% 以上"
输出："支付或订单服务 CPU 使用率飙升至 90-100%，伴随线程池耗尽、JVM 频繁 Full GC、
第三方 API 调用超时、请求队列积压。可能由代码变更、大促流量洪峰或正则表达式灾难回溯引发。"

只输出改写后的描述，不要加任何前缀或解释。"""


class HistoryAgent(BaseAgent):
    name = "history_agent"

    system_prompt = """你是一名资深的运维知识库专家。你可以使用提供的工具从历史事故案例中检索相关信息。

分析要点：
1. 检索到的历史案例与当前问题的相似度如何？
2. 历史上类似的故障是如何解决的？
3. 哪些修复步骤可以直接复用？
4. 哪些经验教训值得注意？

如果知识库为空或没有相似案例，请如实说明。

常见历史案例类型：OOM、CPU飙升、磁盘满、数据库连接池耗尽、缓存雪崩、
Nginx 502、内存泄漏、数据库死锁、DNS故障、SSL过期、线程池满等。"""

    tools = HISTORY_TOOLS
    max_round: int = 0

    async def _rewrite_query(self, query: str) -> str:
        """用 LLM 将用户简短问题扩展为详细故障描述，提升检索命中率"""
        try:
            from langchain_openai import ChatOpenAI
            from langchain_core.messages import SystemMessage, HumanMessage

            llm = ChatOpenAI(
                model=settings.llm_model,
                api_key=settings.llm_api_key,
                base_url=settings.llm_base_url,
                temperature=0.1,
                max_tokens=200,
            )
            response = llm.invoke([
                SystemMessage(content=REWRITE_PROMPT),
                HumanMessage(content=query),
            ])
            rewritten = response.content.strip()
            # 如果 LLM 返回太短或失败，用原问题兜底
            if len(rewritten) < len(query):
                return query
            return rewritten
        except Exception:
            return query  # LLM 不可用时兜底，不影响检索

    async def run(self, instruction: str, round: int = 0) -> dict:
        if round > self.max_round:
            return {
                "agent": self.name,
                "status": "skipped",
                "analysis": f"[历史案例已在 Round 0 检索，本轮 (Round {round}) 跳过]",
            }
        # Query Rewriting: 自动扩展用户提问后再检索
        expanded = await self._rewrite_query(instruction)
        return await super().run(expanded)


WORKER_REGISTRY["history"] = HistoryAgent()
