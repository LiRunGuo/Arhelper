"""
write_file tool - create or overwrite file

Reference Claude Code's Write tool:
- Fully overwrite file (create if not exists)
- Automatically create parent directories
- Return byte count after writing
- Dangerous paths intercepted by fs_policy
"""

import os
from typing import Any, Dict

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_DESC = (
    "Create file or fully overwrite existing file.\n"
    "- File not exists → create (including parent directory)\n"
    "- File already exists → fully overwrite\n"
    "- If you only want to modify file content, please use edit_file tool (precise replacement)\n"
    "- Restricted by fs_policy: default prohibits access to .env / *.key / secrets/* and other sensitive files"
)


class WriteFileTool(BaseTool):
    concurrency_class = "exclusive"

    @property
    def name(self) -> str:
        return "write_file"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "File path (relative to workspace or absolute path)",
                },
                "content": {
                    "type": "string",
                    "description": "Complete content to write",
                },
            },
            "required": ["path", "content"],
        }

    def is_read_only(self) -> bool:
        return False

    def requires_plan(self) -> bool:
        return True

    def get_timeout(self) -> float:
        return 15.0

    def get_display_summary(self) -> str:
        return "create/覆盖本地file"

    async def execute(self, **kwargs) -> ToolResult:
        path = self._require_str(kwargs, "path", "filepath")
        # content 允许Nonestring，但required存in key
        if "content" not in kwargs:
            return ToolResult.input_error("缺少必填parameter: content", param="content")
        content = kwargs.get("content", "")
        if not isinstance(content, str):
            return ToolResult.input_error("content requiredisstring", param="content")

        from arh.runtime.fs_policy import fs_policy
        try:
            abs_path = fs_policy.validate_path(path, operation="write")
        except Exception as e:
            return ToolResult.input_error(str(e), param="path")

        # sizecheck
        byte_size = len(content.encode("utf-8"))
        if byte_size > fs_policy.max_write_bytes:
            return ToolResult.input_error(
                f"内容ed大 ({byte_size} bytes > 限制 {fs_policy.max_write_bytes})",
                param="content",
            )

        if os.path.isdir(abs_path):
            return ToolResult.input_error(f"pathisdirectory，not能 write_file: {abs_path}", param="path")

        try:
            existed = os.path.exists(abs_path)
            # create父directory
            parent = os.path.dirname(abs_path)
            if parent and not os.path.exists(parent):
                os.makedirs(parent, exist_ok=True)

            with open(abs_path, "w", encoding="utf-8") as f:
                f.write(content)

            action = "覆盖" if existed else "create"
            logger.info(f"[write_file] {action} {abs_path} ({byte_size} bytes)")

            # 记录to file_ops（兼容旧path）
            try:
                from arh.runtime.current import record_file_op
                record_file_op("write_file", abs_path, action=action, bytes=byte_size)
            except Exception:
                pass

            # 记录to ArtifactTracker（Phase K 新机制）
            try:
                from arh.runtime.artifact_tracker import record_artifact, ArtifactKind
                kind = ArtifactKind.FILE_CREATED if not existed else ArtifactKind.FILE_MODIFIED
                record_artifact(kind, path_or_id=abs_path, bytes=byte_size)
            except Exception:
                pass

            return ToolResult.ok(
                output=f"✓ ed{action}file: {abs_path} ({byte_size} bytes, {len(content.splitlines())} row)",
                data={
                    "path": abs_path,
                    "bytes_written": byte_size,
                    "lines": len(content.splitlines()),
                    "action": action,
                },
            )
        except Exception as e:
            logger.error(f"[write_file] failed: {e}", exc_info=True)
            return ToolResult.internal_error(f"writefailed: {e}")
