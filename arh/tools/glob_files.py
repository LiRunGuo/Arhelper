"""
glob tool - file path pattern matching

Reference Claude Code's Glob tool:
- Supports ** recursive / * wildcard
- Returns results sorted by modification time (newest first)
- Restricted by fs_policy
"""

import glob as glob_mod
import os
from typing import Any, Dict

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_DESC = (
    "Find file paths by glob pattern, return sorted by modification time.\n"
    "Example patternss:\n"
    "  - '**/*.py'        matches all Python files\n"
    "  - 'src/**/*.tsx'   matches all tsx under src\n"
    "  - 'tests/test_*.py' matches test_ prefixed files under tests\n"
    "Default search in workspace root directory; use path parameter to specify subdirectory."
)


class GlobTool(BaseTool):
    concurrency_class = "read_only"

    @property
    def name(self) -> str:
        return "glob"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Glob pattern (e.g. '**/*.py')",
                },
                "path": {
                    "type": "string",
                    "description": "Search starting directory (optional, default workspace root)",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of results to return (default 200)",
                },
            },
            "required": ["pattern"],
        }

    def is_read_only(self) -> bool:
        return True

    def get_timeout(self) -> float:
        return 30.0

    def get_display_summary(self) -> str:
        return "按modefindfile"

    async def execute(self, **kwargs) -> ToolResult:
        pattern = self._require_str(kwargs, "pattern", "pattern")
        path = self._optional_str(kwargs, "path")
        limit = self._optional_int(kwargs, "limit", default=200, min_val=1, max_val=2000)

        from arh.runtime.fs_policy import fs_policy
        try:
            search_root = fs_policy.validate_path(path or ".", operation="read")
        except Exception as e:
            return ToolResult.input_error(str(e), param="path")

        if not os.path.isdir(search_root):
            return ToolResult.input_error(f"path is not a directory: {search_root}", param="path")

        # 拼接 pattern
        full_pattern = os.path.join(search_root, pattern)
        try:
            matches = glob_mod.glob(full_pattern, recursive=True)
        except Exception as e:
            return ToolResult.internal_error(f"glob failed: {e}")

        # filter掉directory
        files = [m for m in matches if os.path.isfile(m)]

        # 按 mtime 倒序
        try:
            files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        except OSError:
            pass

        truncated = len(files) > limit
        files = files[:limit]

        if not files:
            return ToolResult.ok(
                f"未找to匹配 '{pattern}' 'sfile (in {search_root})",
                data={"pattern": pattern, "count": 0, "files": []},
            )

        # display用相对path
        rel_files = []
        for f in files:
            try:
                rel_files.append(os.path.relpath(f, fs_policy.workspace_root))
            except ValueError:
                rel_files.append(f)

        output_lines = [f"找to {len(files)} 个匹配file:"]
        output_lines.extend(f"  {p}" for p in rel_files)
        if truncated:
            output_lines.append(f"... (ed截断to {limit}，更多结果未display)")

        return ToolResult.ok(
            output="\n".join(output_lines),
            data={
                "pattern": pattern,
                "count": len(files),
                "files": files,
                "truncated": truncated,
            },
        )
