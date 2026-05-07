"""
ARH 全局 Console

参考 OpenHarness、OpenClaw 的单例 Console 设计。
所有 UI 输出统一用这个 console，保证主题一致。
"""

from rich.console import Console

from arh.ui.theme import THEME


_console: Console = None


def get_console() -> Console:
    """获取全局单例 Console"""
    global _console
    if _console is None:
        _console = Console(
            theme=THEME,
            force_terminal=None,  # 自动检测
            legacy_windows=False,
            markup=True,
            highlight=False,
        )
    return _console


# 便捷导出
console = get_console()
