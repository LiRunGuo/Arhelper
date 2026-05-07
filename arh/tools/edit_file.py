"""
edit_file 工具 — 文件内精确字符串替换

参考 Claude Code 的 Edit 工具：
- old_string 和 new_string 必须不同
- old_string 在文件中必须唯一（除非 replace_all=true）
- 修改前必须先 read_file（思想：避免盲改），但本实现只做软提醒
"""

import os
from typing import Any, Dict

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_DESC = (
    "在已有文件中做精确字符串替换。\n"
    "- old_string 必须与文件中某段完全匹配（含空白、缩进）\n"
    "- 默认 old_string 在文件中必须唯一；不唯一时设 replace_all=true 全局替换\n"
    "- old_string == new_string 会报错（无意义替换）\n"
    "- 适合改 1-3 行；批量重写请用 write_file"
)


class EditFileTool(BaseTool):
    concurrency_class = "exclusive"

    @property
    def name(self) -> str:
        return "edit_file"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "文件路径",
                },
                "old_string": {
                    "type": "string",
                    "description": "要替换的原文（必须精确匹配，含空白）",
                },
                "new_string": {
                    "type": "string",
                    "description": "替换后的新文本",
                },
                "replace_all": {
                    "type": "boolean",
                    "description": "是否替换所有出现（默认 false，只替换唯一一处）",
                },
            },
            "required": ["path", "old_string", "new_string"],
        }

    def is_read_only(self) -> bool:
        return False

    def requires_plan(self) -> bool:
        return True

    def get_timeout(self) -> float:
        return 15.0

    def get_display_summary(self) -> str:
        return "编辑本地文件"

    async def execute(self, **kwargs) -> ToolResult:
        path = self._require_str(kwargs, "path", "文件路径")
        # old_string 允许空？严格点：不允许
        old_string = kwargs.get("old_string")
        new_string = kwargs.get("new_string")
        if old_string is None or not isinstance(old_string, str):
            return ToolResult.input_error("old_string 必填且必须是字符串", param="old_string")
        if new_string is None or not isinstance(new_string, str):
            return ToolResult.input_error("new_string 必填且必须是字符串", param="new_string")
        if old_string == new_string:
            return ToolResult.input_error(
                "old_string 与 new_string 相同，无修改意义",
                param="new_string",
            )
        if old_string == "":
            return ToolResult.input_error(
                "old_string 不能为空（如要追加内容请用 write_file 重建）",
                param="old_string",
            )

        replace_all = bool(kwargs.get("replace_all", False))

        from arh.runtime.fs_policy import fs_policy
        try:
            abs_path = fs_policy.validate_path(path, operation="write")
        except Exception as e:
            return ToolResult.input_error(str(e), param="path")

        if not os.path.exists(abs_path):
            return ToolResult.not_found_error(f"文件不存在: {abs_path}")
        if os.path.isdir(abs_path):
            return ToolResult.input_error(f"路径是目录: {abs_path}", param="path")

        try:
            with open(abs_path, "r", encoding="utf-8") as f:
                content = f.read()

            occurrences = content.count(old_string)
            if occurrences == 0:
                return ToolResult.input_error(
                    "old_string 未在文件中找到。请先用 read_file 查看实际内容（注意空白和缩进）。",
                    param="old_string",
                )
            if occurrences > 1 and not replace_all:
                return ToolResult.input_error(
                    f"old_string 在文件中出现 {occurrences} 次，不唯一。"
                    f"请：(1) 提供更长的上下文使其唯一，或 (2) 设 replace_all=true 全部替换。",
                    param="old_string",
                )

            if replace_all:
                new_content = content.replace(old_string, new_string)
                replaced = occurrences
            else:
                new_content = content.replace(old_string, new_string, 1)
                replaced = 1

            with open(abs_path, "w", encoding="utf-8") as f:
                f.write(new_content)

            logger.info(f"[edit_file] {abs_path} 替换 {replaced} 处")

            # 记录到 file_ops（兼容旧路径）
            try:
                from arh.runtime.current import record_file_op
                record_file_op("edit_file", abs_path, replaced=replaced)
            except Exception:
                pass

            # 记录到 ArtifactTracker
            try:
                from arh.runtime.artifact_tracker import record_artifact, ArtifactKind
                record_artifact(ArtifactKind.FILE_MODIFIED, path_or_id=abs_path, replaced=replaced)
            except Exception:
                pass

            return ToolResult.ok(
                output=f"✓ 已编辑 {abs_path}: 替换 {replaced} 处",
                data={
                    "path": abs_path,
                    "replaced_count": replaced,
                    "replace_all": replace_all,
                },
            )
        except Exception as e:
            logger.error(f"[edit_file] 失败: {e}", exc_info=True)
            return ToolResult.internal_error(f"编辑失败: {e}")
