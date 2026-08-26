"""MCP Server -- 将 12 个只读运维工具暴露为标准 MCP 服务

4 个高危写工具（clear_cache/scale_service/restart_service/rollback_service）
是内部 HITL 审批闸门专用的，不通过 MCP 暴露；即使客户端直接调用也会被拒。

启动方式:
    python -m backend.mcp_server

Claude Desktop 配置 (claude_desktop_config.json):
    {
      "mcpServers": {
        "ops-knowledge-bot": {
          "command": "python",
          "args": ["-m", "backend.mcp_server"],
          "cwd": "/path/to/ops-knowledge-bot"
        }
      }
    }
"""

import logging
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent

from backend.tools.registry import registry

logger = logging.getLogger(__name__)

server = Server("ops-knowledge-bot")


@server.list_tools()
async def list_tools():
    """向 MCP 客户端返回所有可用工具列表"""
    return registry.all_mcp_tools


@server.call_tool()
async def call_tool(name: str, arguments: dict):
    """MCP 客户端调用工具时的入口"""
    try:
        tool = registry.get(name)
    except KeyError:
        raise ValueError(f"未知工具: {name}")

    # 防御纵深：写工具绝不通过 MCP 执行（list_tools 已不暴露，这里拦直接拼名调用）。
    # 高危动作只能由 HITL 审批闸门（action_execute）释放——LLM 有建议权、没有执行权。
    if tool.dangerous:
        logger.warning("[MCP] 拦截危险写工具 %s（仅限 HITL 审批执行）", name)
        return [TextContent(type="text", text="[MCP 拒绝] 危险操作仅限 HITL 审批执行。")]

    logger.info("[MCP] 调用工具 %s(%s)", name, arguments)
    result = await tool._run(**arguments)
    return [TextContent(type="text", text=result)]


async def _main():
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


if __name__ == "__main__":
    import asyncio
    logging.basicConfig(level=logging.INFO)
    logger.info(
        "MCP Server 启动: ops-knowledge-bot (%d 个只读工具暴露；%d 个危险写工具仅限 HITL，不暴露)",
        len(registry.all_mcp_tools),
        len([t for t in registry.values() if t.dangerous]),
    )
    asyncio.run(_main())
