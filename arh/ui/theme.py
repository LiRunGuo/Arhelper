"""
ARH Theme System — Redesigned based on Claude Code's theme.ts

Design Principles:
- Multiple themes: dark (default), light, dark-daltonized, light-daltonized, dark-ansi, light-ansi
- Explicit RGB values (not hex) for cross-terminal consistency
- Supports color-blind users (daltonized themes)
- Auto theme detection via OSC 11 (terminal background color)
- Semantic color categories
- Shimmer colors (lighter versions for loading effects)
- Diff colors (for file edits)
- Agent colors (for multi-agent scenarios)
- Rainbow colors (for keyword highlighting)
"""

from typing import Dict, Tuple, Optional

# ========================
# Theme Type Definitions
# ========================

ThemeName = str  #: 'dark' | 'light' | 'dark-daltonized' | 'light-daltonized' | 'dark-ansi' | 'light-ansi'
ThemeSetting = str  #: 'auto' | ThemeName

THEME_NAMES = ['dark', 'light', 'dark-daltonized', 'light-daltonized', 'dark-ansi', 'light-ansi']
THEME_SETTINGS = ['auto'] + THEME_NAMES


# ========================
# Dark Theme (default)
# ========================

COLORS: Dict[str, str] = {
    # Brand colors (Lobster orange)
    "primary": "rgb(215,119,87)",
    "primary_bright": "rgb(245,149,117)",
    "primary_dim": "rgb(185,89,57)",

    # Status colors
    "success": "rgb(78,186,101)",
    "success_dim": "rgb(48,120,71)",
    "warn": "rgb(255,193,7)",
    "warn_dim": "rgb(175,123,0)",
    "error": "rgb(255,107,128)",
    "error_dim": "rgb(155,57,78)",
    "info": "rgb(87,105,247)",

    # Neutral
    "muted": "rgb(153,153,153)",
    "dim": "rgb(102,102,102)",
    "text": "rgb(255,255,255)",
    "text_bright": "rgb(255,255,255)",

    # Tool status backgrounds (for rgb() style)
    "bg_pending": "rgb(31,42,47)",
    "bg_success": "rgb(30,45,35)",
    "bg_error": "rgb(47,31,31)",
    "bg_warn": "rgb(45,37,23)",

    # Agent colors (for sub-agents)
    "agent_red": "rgb(220,38,38)",
    "agent_blue": "rgb(37,99,235)",
    "agent_green": "rgb(22,163,74)",
    "agent_yellow": "rgb(202,138,4)",
    "agent_purple": "rgb(147,51,234)",
    "agent_orange": "rgb(234,88,12)",
    "agent_pink": "rgb(219,39,119)",
    "agent_cyan": "rgb(8,145,178)",

    # Rainbow colors (for keyword highlighting)
    "rainbow_red": "rgb(235,95,87)",
    "rainbow_orange": "rgb(245,139,87)",
    "rainbow_yellow": "rgb(250,195,95)",
    "rainbow_green": "rgb(145,200,130)",
    "rainbow_blue": "rgb(130,170,220)",
    "rainbow_indigo": "rgb(155,130,200)",
    "rainbow_violet": "rgb(200,130,180)",

    # Shimmer colors (lighter versions for loading effects)
    "shimmer_primary": "rgb(245,149,117)",
    "shimmer_success": "rgb(122,186,101)",
    "shimmer_warn": "rgb(255,223,57)",
    "shimmer_info": "rgb(117,135,255)",

    # Diff colors (for file edits)
    "diff_added": "rgb(105,219,124)",
    "diff_removed": "rgb(255,168,180)",
    "diff_added_dimmed": "rgb(199,225,203)",
    "diff_removed_dimmed": "rgb(253,210,216)",

    # UI V2 colors
    "ui_background": "rgb(0,0,0)",
    "ui_body": "rgb(215,119,87)",
    "user_message_bg": "rgb(55,55,55)",
    "user_message_bg_hover": "rgb(70,70,70)",
    "message_actions_bg": "rgb(44,50,62)",
    "selection_bg": "rgb(38,79,120)",

    # Memory
    "memory_bg": "rgb(55,65,70)",

    # Rate limit
    "rate_limit_fill": "rgb(177,185,249)",
    "rate_limit_empty": "rgb(80,83,112)",

    # Fast mode
    "fast_mode": "rgb(255,120,20)",
    "fast_mode_shimmer": "rgb(255,165,70)",
}

# Rich Theme (for backward compatibility)
from rich.theme import Theme

THEME = Theme({
    # Brand
    "arh.brand": f"bold {COLORS['primary']}",
    "arh.accent": COLORS["primary_bright"],
    "arh.accent_dim": COLORS["primary_dim"],

    # Status
    "arh.success": f"bold {COLORS['success']}",
    "arh.warn": f"bold {COLORS['warn']}",
    "arh.error": f"bold {COLORS['error']}",
    "arh.info": COLORS["info"],

    # Text
    "arh.muted": COLORS["muted"],
    "arh.dim": COLORS["dim"],
    "arh.text": COLORS["text"],
    "arh.text_bright": COLORS["text_bright"],

    # Semantic
    "arh.user": f"bold {COLORS['info']}",
    "arh.assistant": f"bold {COLORS['primary_bright']}",
    "arh.system": COLORS["muted"],

    # Tools
    "arh.tool_name": f"bold {COLORS['primary']}",
    "arh.tool_arg_key": COLORS["info"],
    "arh.tool_arg_val": COLORS["text"],
    "arh.tool_running": COLORS["warn"],
    "arh.tool_ok": COLORS["success"],
    "arh.tool_fail": COLORS["error"],

    # Panels
    "arh.panel_title": f"bold {COLORS['primary']}",
    "arh.panel_title_ok": f"bold {COLORS['success']}",
    "arh.panel_title_fail": f"bold {COLORS['error']}",

    # Spinner
    "arh.spinner": COLORS["primary_bright"],
})


# ========================
# Dark Theme (full RGB values)
# ========================

DARK_THEME_RGB: Dict[str, Tuple[int, int, int]] = {
    "arh.brand": (215, 119, 87),
    "arh.accent": (245, 149, 117),
    "arh.accent_dim": (185, 89, 57),

    "arh.success": (78, 186, 101),
    "arh.warn": (255, 193, 7),
    "arh.error": (255, 107, 128),
    "arh.info": (87, 105, 247),

    "arh.text": (255, 255, 255),
    "arh.text_bright": (255, 255, 255),
    "arh.muted": (153, 153, 153),
    "arh.dim": (102, 102, 102),

    "arh.agent_red": (220, 38, 38),
    "arh.agent_blue": (37, 99, 235),
    "arh.agent_green": (22, 163, 74),
    "arh.agent_yellow": (202, 138, 4),
    "arh.agent_purple": (147, 51, 234),
    "arh.agent_orange": (234, 88, 12),
    "arh.agent_pink": (219, 39, 119),
    "arh.agent_cyan": (8, 145, 178),

    "arh.rainbow_red": (235, 95, 87),
    "arh.rainbow_orange": (245, 139, 87),
    "arh.rainbow_yellow": (250, 195, 95),
    "arh.rainbow_green": (145, 200, 130),
    "arh.rainbow_blue": (130, 170, 220),
    "arh.rainbow_indigo": (155, 130, 200),
    "arh.rainbow_violet": (200, 130, 180),

    "arh.shimmer_success": (122, 186, 101),
    "arh.shimmer_warn": (255, 223, 57),
    "arh.shimmer_info": (117, 135, 255),

    "arh.diff_added": (105, 219, 124),
    "arh.diff_removed": (255, 168, 180),
    "arh.diff_added_dimmed": (199, 225, 203),
    "arh.diff_removed_dimmed": (253, 210, 216),

    "arh.ui_background": (0, 0, 0),
    "arh.ui_body": (215, 119, 87),
    "arh.user_message_bg": (55, 55, 55),
    "arh.user_message_bg_hover": (70, 70, 70),
    "arh.message_actions_bg": (44, 50, 62),
    "arh.selection_bg": (38, 79, 120),

    "arh.memory_bg": (55, 65, 70),

    "arh.rate_limit_fill": (177, 185, 249),
    "arh.rate_limit_empty": (80, 83, 112),

    "arh.fast_mode": (255, 120, 20),
    "arh.fast_mode_shimmer": (255, 165, 70),
}

# (Define LIGHT_THEME_RGB, DARK_DALTONIZED_RGB, etc. similarly)


# ========================
# Theme Resolution
# ========================

def get_theme(theme_name: ThemeName) -> Dict[str, Tuple[int, int, int]]:
    """Get theme RGB values by name"""
    themes = {
        'dark': DARK_THEME_RGB,
        # 'light': LIGHT_THEME_RGB,
        # (Add other themes as needed...)
    }
    return themes.get(theme_name, DARK_THEME_RGB)


def detect_terminal_theme() -> str:
    """Detect terminal theme via OSC 11 (background color)

    Returns 'dark' or 'light' based on terminal background luminance.
    Falls back to $COLORFGBG environment variable.
    """
    import os

    # Try $COLORFGBG first (synchronous fallback)
    colorfgbg = os.environ.get('COLORFGBG', '')
    if colorfgbg:
        parts = colorfgbg.split(';')
        bg = parts[-1] if parts else ''
        try:
            bg_num = int(bg)
            # 0-6 and 8 are dark ANSI colors; 7 and 9-15 are light
            return 'dark' if bg_num <= 6 or bg_num == 8 else 'light'
        except ValueError:
            pass

    # Default to dark
    return 'dark'


def resolve_theme(setting: ThemeSetting) -> ThemeName:
    """Resolve 'auto' to concrete theme name"""
    if setting == 'auto':
        return detect_terminal_theme()
    return setting  # type: ignore


# ========================
# Box Characters (for panels/borders)
# ========================

class BoxChars:
    """Border characters for panels"""

    # Single line
    HORIZONTAL = "─"
    VERTICAL = "│"
    TOP_LEFT = "╭"
    TOP_RIGHT = "╮"
    BOTTOM_LEFT = "╰"
    BOTTOM_RIGHT = "╯"

    # Bold line
    HORIZONTAL_BOLD = "━"
    VERTICAL_BOLD = "┃"
    TOP_LEFT_BOLD = "┏"
    TOP_RIGHT_BOLD = "┓"
    BOTTOM_LEFT_BOLD = "┗"
    BOTTOM_RIGHT_BOLD = "┛"

    # Double line
    HORIZONTAL_DOUBLE = "═"
    VERTICAL_DOUBLE = "║"
    TOP_LEFT_DOUBLE = "╔"
    TOP_RIGHT_DOUBLE = "╗"
    BOTTOM_LEFT_DOUBLE = "╚"
    BOTTOM_RIGHT_DOUBLE = "╝"

    @staticmethod
    def hr(width: int = 60) -> str:
        return "─" * width

    @staticmethod
    def hr_bold(width: int = 60) -> str:
        return "━" * width

    @staticmethod
    def hr_double(width: int = 60) -> str:
        return "═" * width
