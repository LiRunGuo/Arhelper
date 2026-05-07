"""
write_file 工具 — 创建或覆盖文件

参考 Claude Code 的 Write 工具：
- 完全覆盖文件（不存在则创建）
- 自动创建父目录
- 写入后返回字节数
- 危险路径由 fs_policy 拦截
"""

import os
from typing import Any, Dict

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_DESC = (
    "创建文件或完全覆盖已有文件。\n"
    "- 文件不存在 → 创建（含父目录）\n"
    "- 文件已存在 → 完全覆盖\n"
    "- 如果只想修改文件局部内容，请用 edit_file 工具（精确替换）\n"
    "- 受 fs_policy 限制：默认禁止访问 .env / *.key / secrets/* 等敏感文件"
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
                    "description": "文件路径（相对 workspace 或绝对路径）",
                },
                "content": {
                    "type": "string",
                    "description": "要写入的完整内容",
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
        return "创建/覆盖本地文件"

    async def execute(self, **kwargs) -> ToolResult:
        path = self._require_str(kwargs, "path", "文件路径")
        # content 允许空字符串，但必须存在 key
        if "content" not in kwargs:
            return ToolResult.input_error("缺少必填参数: content", param="content")
        content = kwargs.get("content", "")
        if not isinstance(content, str):
            return ToolResult.input_error("content 必须是字符串", param="content")

        from arh.runtime.fs_policy import fs_policy
        try:
            abs_path = fs_policy.validate_path(path, operation="write")
        except Exception as e:
            return ToolResult.input_error(str(e), param="path")

        # 大小检查
        byte_size = len(content.encode("utf-8"))
        if byte_size > fs_policy.max_write_bytes:
            return ToolResult.input_error(
                f"内容过大 ({byte_size} bytes > 限制 {fs_policy.max_write_bytes})",
                param="content",
            )

        if os.path.isdir(abs_path):
            return ToolResult.input_error(f"路径是目录，不能 write_file: {abs_path}", param="path")

        try:
            existed = os.path.exists(abs_path)
            # 创建父目录
            parent = os.path.dirname(abs_path)
            if parent and not os.path.exists(parent):
                os.makedirs(parent, exist_ok=True)

            with open(abs_path, "w", encoding="utf-8") as f:
                f.write(content)

            action = "覆盖" if existed else "创建"
            logger.info(f"[write_file] {action} {abs_path} ({byte_size} bytes)")

            # 记录到 file_ops（兼容旧路径）
            try:
                from arh.runtime.current import record_file_op
                record_file_op("write_file", abs_path, action=action, bytes=byte_size)
            except Exception:
                pass

            # 记录到 ArtifactTracker（Phase K 新机制）
            try:
                from arh.runtime.artifact_tracker import record_artifact, ArtifactKind
                kind = ArtifactKind.FILE_CREATED if not existed else ArtifactKind.FILE_MODIFIED
                record_artifact(kind, path_or_id=abs_path, bytes=byte_size)
            except Exception:
                pass

            return ToolResult.ok(
                output=f"✓ 已{action}文件: {abs_path} ({byte_size} bytes, {len(content.splitlines())} 行)",
                data={
                    "path": abs_path,
                    "bytes_written": byte_size,
                    "lines": len(content.splitlines()),
                    "action": action,
                },
            )
        except Exception as e:
            logger.error(f"[write_file] 失败: {e}", exc_info=True)
            return ToolResult.internal_error(f"写入失败: {e}")
