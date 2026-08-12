"""Worker 5: 历史案例检索 Agent —— Query Rewriting + 轮次限制"""

from backend.agents.base import BaseAgent
from backend.tools.registry import HISTORY_TOOLS
from backend.agents import WORKER_REGISTRY
from backend.config import settings
from backend.prompts import HISTORY_SYSTEM_PROMPT, HISTORY_REWRITE_PROMPT


class HistoryAgent(BaseAgent):
    name = "history_agent"
    system_prompt = HISTORY_SYSTEM_PROMPT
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
                SystemMessage(content=HISTORY_REWRITE_PROMPT),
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
