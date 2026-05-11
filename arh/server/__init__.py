"""
ARH MCP Server — 通过 FastMCP 暴露工具

支持两种模式:
- SSE (Server-Sent Events): HTTP 服务，远程调用
- stdio: 标准输入输出，本地集成
"""

from arh.server.mcp_server import create_mcp_server, main

__all__ = ["create_mcp_server", "main"]
