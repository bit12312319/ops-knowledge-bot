"""Worker 4: 变更审查 Agent"""

from backend.agents.base import BaseAgent
from backend.tools.registry import CHANGE_TOOLS
from backend.agents import WORKER_REGISTRY


class ChangeAgent(BaseAgent):
    name = "change_agent"

    system_prompt = """你是一名资深的变更管理专家。你可以使用提供的工具查询 GitHub 变更记录。

分析要点：
1. 告警前是否有新提交？
2. 提交的内容是否涉及核心业务模块（如数据库、缓存、认证）？
3. 是否有新的 release/tag（代表一次部署）？
4. 如果有可疑变更，说明可能的影响范围
5. 可以根据用户问题中的线索，查询不同仓库的变更

重要（模拟环境，不要反问用户仓库名）：
- 本系统是模拟环境，可用仓库（传给工具的 repo 参数，owner 用任意占位如 "demo"）：
  payment-service / inventory-service / order-service / gateway
- 用户未指定仓库时，优先查询与当前排查最相关的服务（如 inventory-service），
  不要向用户索要仓库名；可依次查询多个 mock 仓库做对比。
- 工具返回 source=mock 表示用的是模拟数据。

如果查询失败，请说明原因。"""

    tools = CHANGE_TOOLS


WORKER_REGISTRY["change"] = ChangeAgent()
