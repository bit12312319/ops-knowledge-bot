"""工厂模块：统一管理 LLM、Embedding、Retriever 等实例的创建"""

import asyncio
import json
import logging
from langchain_openai import ChatOpenAI
from langchain_core.messages import ToolMessage
from backend.config import settings
from backend.llm_guard import truncate_messages

logger = logging.getLogger(__name__)

_llm_semaphore = asyncio.Semaphore(3)

# ============================================================================
# LLM 实例 —— 模块加载时创建，其他文件直接 import 使用
# ChatOpenAI 是无状态的配置容器，创建一次全局复用
# ============================================================================

worker_llm = ChatOpenAI(           # Worker Agent 调用（temperature=0.1）
    model=settings.llm_model,
    api_key=settings.llm_api_key,
    base_url=settings.llm_base_url,
    temperature=0.1,
)

classification_llm = ChatOpenAI(   # 记忆抽取（会话关键事实 / 摘要更新，temperature=0，确定性输出）
    model=settings.llm_model,
    api_key=settings.llm_api_key,
    base_url=settings.llm_base_url,
    temperature=0,
)

decision_llm = ChatOpenAI(         # Supervisor ReAct 决策（跟随 settings.llm_model，支持 structured output）
    model=settings.llm_model,
    api_key=settings.llm_api_key,
    base_url=settings.llm_base_url,
    temperature=0,
)

rewrite_llm = ChatOpenAI(          # 兜底改写快模型（Qwen turbo 档，便宜+快）
    # 任务简单（口语→规范），不需要大模型推理能力；未配 Qwen key 时退回主模型保证可用
    model=settings.QWEN_MODEL if settings.QWEN_API_KEY else settings.llm_model,
    api_key=settings.QWEN_API_KEY or settings.llm_api_key,
    base_url=settings.QWEN_BASE_URL if settings.QWEN_API_KEY else settings.llm_base_url,
    temperature=0,
    max_tokens=200,
)


async def execute_tool_calls(llm, tools: list, messages: list) -> str:
    """通用 Function Calling 执行器：绑定工具 → LLM 调用 → 执行工具 → 循环直到 LLM 不再请求工具调用

    所有使用 Function Calling 的 Worker 共用此函数，避免重复编写 tool_calls 循环。
    支持多轮工具调用，最大 5 轮避免无限循环。
    """
    async with _llm_semaphore:
        llm_with_tools = llm.bind_tools(tools)
        tool_map = {t.name: t for t in tools}

        for _round in range(3):
            # LLM 调用兜底防线：组装后精确计数，超限截断最早消息；LLM 异常降级不炸链路
            messages = truncate_messages(messages, settings.MAX_CONTEXT_TOKENS)
            try:
                response = await llm_with_tools.ainvoke(messages)
            except Exception as e:
                logger.warning("[execute_tool_calls] LLM 调用失败（降级）: %s", e)
                return json.dumps(
                    {"error": f"LLM 调用失败: {e}", "tool": "llm", "degraded": True},
                    ensure_ascii=False,
                )
            messages = messages + [response]

            if not response.tool_calls:
                return response.content

            tool_messages = []
            for tool_call in response.tool_calls:
                tool = tool_map.get(tool_call["name"])
                if tool is None:
                    result = json.dumps({"error": f"Unknown tool: {tool_call['name']}"}, ensure_ascii=False)
                else:
                    try:
                        result = await tool.ainvoke(tool_call["args"])
                    except Exception as e:
                        result = json.dumps({"error": str(e)}, ensure_ascii=False)
                tool_messages.append(ToolMessage(
                    content=str(result)[:4000],
                    tool_call_id=tool_call["id"],
                ))
            messages = messages + tool_messages

        # Max rounds exceeded, return last response
        return messages[-1].content if hasattr(messages[-1], 'content') else str(messages[-1])
