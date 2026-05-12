"""
toolsystem — LLM Function Calling 框架

参考 Claude Code 's buildTool() 工厂 + ToolRegistry、
AstrBot 's FunctionTool + ToolSet、
OpenHarness 's BaseTool ABC + Pydantic input_model + ToolResult，

实现统一'stool定义、注册and API schema generate。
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
