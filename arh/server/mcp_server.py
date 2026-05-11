"""
ARH MCP Server — 通过 FastMCP 暴露所有工具

用法:
    # SSE 模式（HTTP 远程调用）
    python -m arh.server --mode sse --port 8901

    # stdio 模式（本地集成）
    python -m arh.server --mode stdio
"""

import argparse
import asyncio
import json
import sys
from typing import Any, Dict, List

from arh.core.logger import get_logger

logger = get_logger(__name__)


def create_mcp_server():
    """创建 FastMCP 服务器并注册所有工具"""
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError:
        logger.error("fastmcp 未安装，请运行: pip install mcp")
        return None

    mcp = FastMCP("ARH - AI Research Helper")

    # 自动发现并注册所有工具
    from arh.tools.registry import ToolRegistry
    registry = ToolRegistry()
    registry.auto_discover()

    tool_names = registry.list_tools()
    logger.info(f"MCP Server 注册 {len(tool_names)} 个工具")

    for tool_name in tool_names:
        tool = registry.get_tool(tool_name)
        if not tool:
            continue

        # 为每个工具创建 MCP 工具函数
        schema = tool.input_schema
        desc = tool.get_description()

        async def _make_handler(t_name: str):
            async def handler(**kwargs) -> str:
                try:
                    result = await registry.execute_tool(t_name, **kwargs)
                    if result.data:
                        return json.dumps({
                            "output": result.output,
                            "data": result.data,
                        }, ensure_ascii=False, default=str)
                    return result.output or ""
                except Exception as e:
                    logger.error(f"工具 {t_name} 执行失败: {e}", exc_info=True)
                    return json.dumps({"error": str(e)})
            return handler

        # 使用闭包注册工具
        handler = asyncio.get_event_loop().run_until_complete(_make_handler(tool_name)) if asyncio.get_event_loop().is_running() else None

        if handler is None:
            # 异步环境尚未运行，用同步方式创建
            async def _create_handler(t_name: str):
                async def h(**kwargs) -> str:
                    try:
                        result = await registry.execute_tool(t_name, **kwargs)
                        if result.data:
                            return json.dumps({"output": result.output, "data": result.data}, ensure_ascii=False, default=str)
                        return result.output or ""
                    except Exception as e:
                        return json.dumps({"error": str(e)})
                return h

            # 直接注册为 MCP tool
            try:
                _register_tool(mcp, tool_name, desc, schema, registry)
            except Exception as e:
                logger.warning(f"注册工具 {tool_name} 失败: {e}")

    return mcp


def _register_tool(mcp, tool_name: str, desc: str, schema: Dict, registry):
    """注册单个工具到 MCP 服务器"""

    # 构建 Python 函数签名
    properties = schema.get("properties", {})
    required = schema.get("required", [])

    # 使用 mcp.tool() 装饰器动态注册
    param_descs = []
    for pname, pinfo in properties.items():
        ptype = pinfo.get("type", "string")
        pdesc = pinfo.get("description", "")
        req = pname in required
        param_descs.append({"name": pname, "type": ptype, "description": pdesc, "required": req})

    @mcp.tool(name=tool_name, description=desc)
    async def _dynamic_tool(**kwargs) -> str:
        try:
            result = await registry.execute_tool(tool_name, **kwargs)
            if result.data:
                return json.dumps({"output": result.output, "data": result.data}, ensure_ascii=False, default=str)
            return result.output or ""
        except Exception as e:
            logger.error(f"工具 {tool_name} 执行失败: {e}", exc_info=True)
            return json.dumps({"error": str(e)})


def main():
    """CLI 入口"""
    parser = argparse.ArgumentParser(description="ARH MCP Server")
    parser.add_argument("--mode", choices=["sse", "stdio"], default="sse", help="服务模式")
    parser.add_argument("--host", default="127.0.0.1", help="SSE 模式监听地址")
    parser.add_argument("--port", type=int, default=8901, help="SSE 模式监听端口")
    args = parser.parse_args()

    mcp = create_mcp_server()
    if not mcp:
        print("错误: FastMCP 不可用", file=sys.stderr)
        sys.exit(1)

    if args.mode == "sse":
        logger.info(f"启动 ARH MCP Server (SSE) → {args.host}:{args.port}")
        mcp.run(transport="sse", host=args.host, port=args.port)
    else:
        logger.info("启动 ARH MCP Server (stdio)")
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
