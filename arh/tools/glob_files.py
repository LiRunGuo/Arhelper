"""
glob 工具 — 文件路径模式匹配

参考 Claude Code 的 Glob 工具：
- 支持 ** 递归 / * 通配
- 按修改时间倒序返回
- 受 fs_policy 限制
"""

import glob as glob_mod
import os
from typing import Any, Dict

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_DESC = (
    "按 glob 模式查找文件路径，按修改时间倒序返回。\n"
    "示例 pattern：\n"
    "  - '**/*.py'        匹配所有 Python 文件\n"
    "  - 'src/**/*.tsx'   匹配 src 下所有 tsx\n"
    "  - 'tests/test_*.py' 匹配 tests 下 test_ 开头\n"
    "默认在 workspace 根目录搜索；用 path 参数指定子目录。"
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
                    "description": "glob 模式（如 '**/*.py'）",
                },
                "path": {
                    "type": "string",
                    "description": "搜索起始目录（可选，默认 workspace 根）",
                },
                "limit": {
                    "type": "integer",
                    "description": "返回结果数量上限（默认 200）",
                },
            },
            "required": ["pattern"],
        }

    def is_read_only(self) -> bool:
        return True

    def get_timeout(self) -> float:
        return 30.0

    def get_display_summary(self) -> str:
        return "按模式查找文件"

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
            return ToolResult.input_error(f"path 不是目录: {search_root}", param="path")

        # 拼接 pattern
        full_pattern = os.path.join(search_root, pattern)
        try:
            matches = glob_mod.glob(full_pattern, recursive=True)
        except Exception as e:
            return ToolResult.internal_error(f"glob 失败: {e}")

        # 过滤掉目录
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
                f"未找到匹配 '{pattern}' 的文件 (在 {search_root})",
                data={"pattern": pattern, "count": 0, "files": []},
            )

        # 显示用相对路径
        rel_files = []
        for f in files:
            try:
                rel_files.append(os.path.relpath(f, fs_policy.workspace_root))
            except ValueError:
                rel_files.append(f)

        output_lines = [f"找到 {len(files)} 个匹配文件:"]
        output_lines.extend(f"  {p}" for p in rel_files)
        if truncated:
            output_lines.append(f"... (已截断到 {limit}，更多结果未显示)")

        return ToolResult.ok(
            output="\n".join(output_lines),
            data={
                "pattern": pattern,
                "count": len(files),
                "files": files,
                "truncated": truncated,
            },
        )
