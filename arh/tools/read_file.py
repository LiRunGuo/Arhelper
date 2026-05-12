"""
read_file tool - read local file content

Reference Claude Code's Read tool:
- Default read from line 1 to line 2000
- Output with line numbers (cat -n style)
- Supports offset/limit for reading large files
- Long lines truncated to 2000 characters
"""

import os
from typing import Any, Dict

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_DESC = (
    "Read local file content (with line numbers, like cat -n).\n"
    "- Default read first 2000 lines\n"
    "- For large files, use offset (start line, from 1) + limit to read in chunks\n"
    "- Lines exceeding 2000 characters will be truncated\n"
    "- Supports any text file; binary files will display with replacement characters"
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
                    "description": "File path (relative to current workspace or absolute path)",
                },
                "offset": {
                    "type": "integer",
                    "description": "Starting line number (starts from 1, default 1)",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of lines to read (default 2000)",
                },
            },
            "required": ["path"],
        }

    def is_read_only(self) -> bool:
        return True

    def get_timeout(self) -> float:
        return 15.0

    def get_max_result_chars(self) -> int:
        return 30000  # fileread允许较大output

    def get_display_summary(self) -> str:
        return "read本地file"

    async def execute(self, **kwargs) -> ToolResult:
        path = self._require_str(kwargs, "path", "filepath")
        offset = self._optional_int(kwargs, "offset", default=1, min_val=1)
        limit = self._optional_int(kwargs, "limit", default=DEFAULT_LIMIT, min_val=1, max_val=10000)

        from arh.runtime.fs_policy import fs_policy
        try:
            abs_path = fs_policy.validate_path(path, operation="read")
        except Exception as e:
            return ToolResult.input_error(str(e), param="path")

        if not os.path.exists(abs_path):
            return ToolResult.not_found_error(f"filenot存in: {abs_path}")
        if os.path.isdir(abs_path):
            return ToolResult.input_error(f"pathisdirectory，notisfile: {abs_path}", param="path")

        try:
            size = os.path.getsize(abs_path)
            if size > fs_policy.max_read_bytes:
                return ToolResult.input_error(
                    f"fileed大 ({size} bytes > 限制 {fs_policy.max_read_bytes}). "
                    f"请用 offset + limit 分块read。",
                    param="path",
                )

            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                lines = []
                for i, line in enumerate(f, start=1):
                    if i < offset:
                        continue
                    if i >= offset + limit:
                        break
                    # 去掉末尾换row
                    line = line.rstrip("\n")
                    if len(line) > MAX_LINE_CHARS:
                        line = line[:MAX_LINE_CHARS] + "...[截断]"
                    lines.append(f"{i:6d}\t{line}")

                # checkisnot还有更多row
                has_more = False
                # 试ing再读一row
                try:
                    next_line = f.readline()
                    has_more = bool(next_line)
                except Exception:
                    pass

            if not lines:
                return ToolResult.ok(
                    f"file存in但 offset={offset} 超出范围（file可能少于 {offset} row）",
                    data={"path": abs_path, "lines_read": 0, "offset": offset},
                )

            output_text = "\n".join(lines)
            footer = ""
            if has_more:
                next_offset = offset + len(lines)
                footer = f"\n\n... 还有更多row未read。continue请用 offset={next_offset}"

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
            logger.error(f"[read_file] failed: {e}", exc_info=True)
            return ToolResult.internal_error(f"readfailed: {e}")
