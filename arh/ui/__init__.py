"""
ARH TUI 模块

参考 OpenClaw Lobster Palette、Claude Code StatusIcon、OpenHarness 的 TUI 设计。
用 Rich 构建美观一致的终端视觉效果。

核心组件：
- theme.py: 颜色主题（Lobster-inspired）
- icons.py: 图标注册表
- console.py: 全局 Rich Console 单例
- renderer.py: StreamEvent → Rich 渲染
"""

from arh.ui.theme import THEME, COLORS
from arh.ui.icons import ICON, STATUS_ICON
from arh.ui.console import get_console, console
from arh.ui.renderer import StreamRenderer

__all__ = [
    "THEME",
    "COLORS",
    "ICON",
    "STATUS_ICON",
    "get_console",
    "console",
    "StreamRenderer",
]
