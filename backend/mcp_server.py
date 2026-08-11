"""MCP Server -- 将 12 个运维工具暴露为标准 MCP 服务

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
    logger.info("MCP Server 启动: ops-knowledge-bot (%d 个工具)", len(registry))
    asyncio.run(_main())
