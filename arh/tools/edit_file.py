"""
edit_file tool - precise string replacement within file

Reference Claude Code's Edit tool:
- old_string and new_string must be different
- old_string must be unique in file (unless replace_all=true)
- Must read_file before editing (philosophy: avoid blind changes), but this implementation only gives soft reminder
"""

import os
from typing import Any, Dict

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_DESC = (
    "Make precise string replacement in existing file。\n"
    "- old_string must match exactly a segment in the file (including whitespace, indentation)\n"
    "- By default old_string must be unique in file; set replace_all=true for global replacement\n"
    "- old_string == new_string will raise error (meaningless replacement)\n"
    "- Suitable for 1-3 lines; for batch rewrite use write_file"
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
                    "description": "The file path to edit (can be absolute or relative to workspace). Must be a valid file path.",
                },
                "old_string": {
                    "type": "string",
                    "description": "Original text to replace (exact match required, including whitespace)",
                },
                "new_string": {
                    "type": "string",
                    "description": "New text after replacement",
                },
                "replace_all": {
                    "type": "boolean",
                    "description": "Whether to replace all occurrences (default false, replace only first unique match)",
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
        return "Edit local file (precise replacement)"

    async def execute(self, **kwargs) -> ToolResult:
        path = self._require_str(kwargs, "path", "path")
        old_string = kwargs.get("old_string")
        new_string = kwargs.get("new_string")
        if old_string is None or not isinstance(old_string, str):
            return ToolResult.input_error(
                "Parameter 'old_string' is required and must be a string. "
                "Provide the exact text to find in the file.",
                param="old_string",
            )
        if new_string is None or not isinstance(new_string, str):
            return ToolResult.input_error(
                "Parameter 'new_string' is required and must be a string. "
                "Provide the replacement text.",
                param="new_string",
            )
        if old_string == new_string:
            return ToolResult.input_error(
                "old_string and new_string are identical — no change would be made. "
                "Provide different strings for old_string and new_string.",
                param="new_string",
            )
        if old_string == "":
            return ToolResult.input_error(
                "old_string cannot be empty. To append content, use write_file instead.",
                param="old_string",
            )

        replace_all = bool(kwargs.get("replace_all", False))

        from arh.runtime.fs_policy import fs_policy
        try:
            abs_path = fs_policy.validate_path(path, operation="write")
        except Exception as e:
            return ToolResult.input_error(str(e), param="path")

        if not os.path.exists(abs_path):
            return ToolResult.not_found_error(f"File does not exist: {abs_path}")
        if os.path.isdir(abs_path):
            return ToolResult.input_error(f"Path is a directory, not a file: {abs_path}", param="path")

        try:
            with open(abs_path, "r", encoding="utf-8") as f:
                content = f.read()

            occurrences = content.count(old_string)
            if occurrences == 0:
                return ToolResult.input_error(
                    "old_string not found in file. Please use read_file to view the actual content first "
                    "(note: whitespace and indentation must match exactly).",
                    param="old_string",
                )
            if occurrences > 1 and not replace_all:
                return ToolResult.input_error(
                    f"old_string appears {occurrences} times in file (not unique). "
                    f"Either (1) provide a longer context to make it unique, or "
                    f"(2) set replace_all=true to replace all occurrences.",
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

            logger.info(f"[edit_file] {abs_path} replaced {replaced} occurrence(s)")

            # Record to file_ops (legacy path)
            try:
                from arh.runtime.current import record_file_op
                record_file_op("edit_file", abs_path, replaced=replaced)
            except Exception:
                pass

            # Record to ArtifactTracker
            try:
                from arh.runtime.artifact_tracker import record_artifact, ArtifactKind
                record_artifact(ArtifactKind.FILE_MODIFIED, path_or_id=abs_path, replaced=replaced)
            except Exception:
                pass

            return ToolResult.ok(
                output=f"✓ Edited {abs_path}: replaced {replaced} occurrence(s)",
                data={
                    "path": abs_path,
                    "replaced_count": replaced,
                    "replace_all": replace_all,
                },
            )
        except Exception as e:
            logger.error(f"[edit_file] failed: {e}", exc_info=True)
            return ToolResult.internal_error(f"Edit failed: {e}")
