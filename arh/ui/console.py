"""
ARH Global Console

Reference OpenHarness, OpenClaw's singleton Console design.
All UI output uses this console to ensure consistent theming.
"""

from rich.console import Console

from arh.ui.theme import THEME


_console: Console = None


def get_console() -> Console:
    """Get global singleton Console"""
    global _console
    if _console is None:
        _console = Console(
            theme=THEME,
            force_terminal=None,  # auto-detect
            legacy_windows=False,
            markup=True,
            highlight=False,
        )
    return _console


# Convenient export
console = get_console()
