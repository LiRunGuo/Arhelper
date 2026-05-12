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
                    "description": "The file path to write (can be absolute or relative to workspace). Must be a valid file path, e.g. '/home/user/project/src/main.py'",
                },
                "content": {
                    "type": "string",
                    "description": "The complete content to write to the file. Must be the full file content, not empty or partial.",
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
        return "Create/overwrite local file"

    async def execute(self, **kwargs) -> ToolResult:
        path = self._require_str(kwargs, "path", "path")
        # content must be provided
        if "content" not in kwargs:
            return ToolResult.input_error(
                "Missing required parameter 'content'. "
                "You must provide the full file content as a string. "
                "Example: {\"path\": \"/path/to/file.py\", \"content\": \"print('hello')\"}",
                param="content",
            )
        content = kwargs.get("content", "")
        if not isinstance(content, str):
            return ToolResult.input_error(
                f"Parameter 'content' must be a string, got {type(content).__name__}. "
                "Provide the full file content as a string value.",
                param="content",
            )

        from arh.runtime.fs_policy import fs_policy
        try:
            abs_path = fs_policy.validate_path(path, operation="write")
        except Exception as e:
            return ToolResult.input_error(str(e), param="path")

        # size check
        byte_size = len(content.encode("utf-8"))
        if byte_size > fs_policy.max_write_bytes:
            return ToolResult.input_error(
                f"Content too large ({byte_size} bytes > limit {fs_policy.max_write_bytes})",
                param="content",
            )

        if os.path.isdir(abs_path):
            return ToolResult.input_error(f"Path is a directory, cannot write_file: {abs_path}", param="path")

        try:
            existed = os.path.exists(abs_path)

            # Tool constraint: when overwriting an existing file, warn if content appears incomplete
            # This prevents the model from accidentally overwriting with empty/partial content
            if existed and byte_size == 0:
                return ToolResult.input_error(
                    f"File already exists at {abs_path} but content is empty. "
                    "Overwriting an existing file with empty content is usually a mistake. "
                    "If you want to clear the file, use edit_file instead. "
                    "If you intended to write content, make sure to include the full file content in the 'content' parameter.",
                    param="content",
                )

            # create parent directory
            parent = os.path.dirname(abs_path)
            if parent and not os.path.exists(parent):
                os.makedirs(parent, exist_ok=True)

            with open(abs_path, "w", encoding="utf-8") as f:
                f.write(content)

            action = "overwritten" if existed else "created"
            logger.info(f"[write_file] {action} {abs_path} ({byte_size} bytes)")

            # Record to file_ops (legacy path)
            try:
                from arh.runtime.current import record_file_op
                record_file_op("write_file", abs_path, action=action, bytes=byte_size)
            except Exception:
                pass

            # Record to ArtifactTracker (Phase K mechanism)
            try:
                from arh.runtime.artifact_tracker import record_artifact, ArtifactKind
                kind = ArtifactKind.FILE_CREATED if not existed else ArtifactKind.FILE_MODIFIED
                record_artifact(kind, path_or_id=abs_path, bytes=byte_size)
            except Exception:
                pass

            return ToolResult.ok(
                output=f"✓ {action} file: {abs_path} ({byte_size} bytes, {len(content.splitlines())} lines)",
                data={
                    "path": abs_path,
                    "bytes_written": byte_size,
                    "lines": len(content.splitlines()),
                    "action": action,
                },
            )
        except Exception as e:
            logger.error(f"[write_file] failed: {e}", exc_info=True)
            return ToolResult.internal_error(f"Write failed: {e}")
