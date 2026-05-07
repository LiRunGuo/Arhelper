"""
文件系统访问策略

参考 OpenClaw 的 fsPolicy 设计，限制 Agent 文件操作的范围：
- workspace_root: 默认允许的根目录（默认当前工作目录）
- allow_outside: 是否允许访问 workspace 外的路径（默认 False）
- denied_patterns: 黑名单 glob 模式（如 .env, secrets/*）

通过 validate_path() 在所有文件工具入口校验。
"""

import fnmatch
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from arh.core.logger import get_logger
from arh.tools.base import ToolInputError

logger = get_logger(__name__)


# 默认禁止访问的路径模式
DEFAULT_DENIED_PATTERNS = [
    ".env",
    ".env.*",
    "*.key",
    "*.pem",
    "id_rsa*",
    "id_ed25519*",
    "*credentials*",
    ".aws/*",
    ".ssh/*",
    ".gnupg/*",
    "secrets/*",
    "**/secrets/*",
]


@dataclass
class FSPolicy:
    """文件系统访问策略"""
    workspace_root: str = ""
    allow_outside: bool = False
    denied_patterns: List[str] = field(default_factory=lambda: list(DEFAULT_DENIED_PATTERNS))
    max_read_bytes: int = 5 * 1024 * 1024  # 单文件最大读取 5MB
    max_write_bytes: int = 5 * 1024 * 1024

    def __post_init__(self):
        if not self.workspace_root:
            self.workspace_root = os.getcwd()
        # 规范化为绝对路径
        self.workspace_root = os.path.abspath(self.workspace_root)

    def validate_path(self, path: str, operation: str = "read") -> str:
        """校验路径是否允许访问

        Args:
            path: 用户提供的路径（相对/绝对）
            operation: "read" / "write" / "delete"

        Returns:
            规范化后的绝对路径

        Raises:
            ToolInputError: 不允许访问
        """
        if not path or not isinstance(path, str):
            raise ToolInputError("path 不能为空", param="path")

        # 解析为绝对路径
        if not os.path.isabs(path):
            abs_path = os.path.abspath(os.path.join(self.workspace_root, path))
        else:
            abs_path = os.path.abspath(path)

        # workspace 边界检查
        if not self.allow_outside:
            try:
                Path(abs_path).resolve().relative_to(Path(self.workspace_root).resolve())
            except ValueError:
                raise ToolInputError(
                    f"路径超出 workspace ({self.workspace_root}): {abs_path}。"
                    f"如需访问外部路径，请联系管理员调整 fs_policy.allow_outside",
                    param="path",
                )

        # 黑名单 pattern 检查
        rel = os.path.relpath(abs_path, self.workspace_root) if not os.path.isabs(path) else abs_path
        basename = os.path.basename(abs_path)
        for pattern in self.denied_patterns:
            if fnmatch.fnmatch(basename, pattern) or fnmatch.fnmatch(rel, pattern):
                raise ToolInputError(
                    f"路径匹配黑名单 pattern '{pattern}': {abs_path}",
                    param="path",
                )

        return abs_path


# 全局实例（应用启动时可调整 workspace_root）
fs_policy = FSPolicy()


def configure_fs_policy(
    workspace_root: Optional[str] = None,
    allow_outside: Optional[bool] = None,
    extra_denied_patterns: Optional[List[str]] = None,
) -> None:
    """运行时调整 fs_policy"""
    global fs_policy
    if workspace_root is not None:
        fs_policy.workspace_root = os.path.abspath(workspace_root)
    if allow_outside is not None:
        fs_policy.allow_outside = allow_outside
    if extra_denied_patterns:
        fs_policy.denied_patterns.extend(extra_denied_patterns)
    logger.info(
        f"[fs_policy] workspace={fs_policy.workspace_root} "
        f"allow_outside={fs_policy.allow_outside} "
        f"denied_patterns={len(fs_policy.denied_patterns)}"
    )
