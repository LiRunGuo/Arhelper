"""
工具系统 — LLM Function Calling 框架

参考 Claude Code 的 buildTool() 工厂 + ToolRegistry、
AstrBot 的 FunctionTool + ToolSet、
OpenHarness 的 BaseTool ABC + Pydantic input_model + ToolResult，

实现统一的工具定义、注册和 API schema 生成。
"""

from arh.tools.base import (
    BaseTool,
    ToolErrorCategory,
    ToolInputError,
    ToolResult,
    normalize_tool_schema,
)
from arh.tools.registry import ToolRegistry, tool_registry

__all__ = [
    "BaseTool",
    "ToolErrorCategory",
    "ToolInputError",
    "ToolResult",
    "ToolRegistry",
    "normalize_tool_schema",
    "tool_registry",
]
