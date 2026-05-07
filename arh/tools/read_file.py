"""
read_file 工具 — 读取本地文件内容

参考 Claude Code 的 Read 工具：
- 默认从第 1 行读到第 2000 行
- 输出带行号（cat -n 风格）
- 支持 offset/limit 用于读大文件
- 长行截断到 2000 字符
"""

import os
from typing import Any, Dict

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_DESC = (
    "读取本地文件内容（带行号显示，类似 cat -n）。\n"
    "- 默认读取前 2000 行\n"
    "- 大文件请用 offset（起始行号，从 1 开始）+ limit 分块读取\n"
    "- 超过 2000 字符的行会被截断\n"
    "- 支持任何文本文件；二进制文件会以替代字符显示"
)

DEFAULT_LIMIT = 2000
MAX_LINE_CHARS = 2000


class ReadFileTool(BaseTool):
    concurrency_class = "read_only"

    @property
    def name(self) -> str:
        return "read_file"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "文件路径（相对当前 workspace 或绝对路径）",
                },
                "offset": {
                    "type": "integer",
                    "description": "起始行号（从 1 开始，默认 1）",
                },
                "limit": {
                    "type": "integer",
                    "description": "最多读取行数（默认 2000）",
                },
            },
            "required": ["path"],
        }

    def is_read_only(self) -> bool:
        return True

    def get_timeout(self) -> float:
        return 15.0

    def get_max_result_chars(self) -> int:
        return 30000  # 文件读取允许较大输出

    def get_display_summary(self) -> str:
        return "读取本地文件"

    async def execute(self, **kwargs) -> ToolResult:
        path = self._require_str(kwargs, "path", "文件路径")
        offset = self._optional_int(kwargs, "offset", default=1, min_val=1)
        limit = self._optional_int(kwargs, "limit", default=DEFAULT_LIMIT, min_val=1, max_val=10000)

        from arh.runtime.fs_policy import fs_policy
        try:
            abs_path = fs_policy.validate_path(path, operation="read")
        except Exception as e:
            return ToolResult.input_error(str(e), param="path")

        if not os.path.exists(abs_path):
            return ToolResult.not_found_error(f"文件不存在: {abs_path}")
        if os.path.isdir(abs_path):
            return ToolResult.input_error(f"路径是目录，不是文件: {abs_path}", param="path")

        try:
            size = os.path.getsize(abs_path)
            if size > fs_policy.max_read_bytes:
                return ToolResult.input_error(
                    f"文件过大 ({size} bytes > 限制 {fs_policy.max_read_bytes}). "
                    f"请用 offset + limit 分块读取。",
                    param="path",
                )

            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                lines = []
                for i, line in enumerate(f, start=1):
                    if i < offset:
                        continue
                    if i >= offset + limit:
                        break
                    # 去掉末尾换行
                    line = line.rstrip("\n")
                    if len(line) > MAX_LINE_CHARS:
                        line = line[:MAX_LINE_CHARS] + "...[截断]"
                    lines.append(f"{i:6d}\t{line}")

                # 检查是否还有更多行
                has_more = False
                # 试着再读一行
                try:
                    next_line = f.readline()
                    has_more = bool(next_line)
                except Exception:
                    pass

            if not lines:
                return ToolResult.ok(
                    f"文件存在但 offset={offset} 超出范围（文件可能少于 {offset} 行）",
                    data={"path": abs_path, "lines_read": 0, "offset": offset},
                )

            output_text = "\n".join(lines)
            footer = ""
            if has_more:
                next_offset = offset + len(lines)
                footer = f"\n\n... 还有更多行未读取。继续请用 offset={next_offset}"

            return ToolResult.ok(
                output=output_text + footer,
                data={
                    "path": abs_path,
                    "lines_read": len(lines),
                    "offset": offset,
                    "has_more": has_more,
                    "total_size_bytes": size,
                },
            )
        except Exception as e:
            logger.error(f"[read_file] 失败: {e}", exc_info=True)
            return ToolResult.internal_error(f"读取失败: {e}")
