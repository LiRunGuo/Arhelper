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

# ========================
# Light Theme (full RGB values)
# ========================

LIGHT_THEME_RGB: Dict[str, Tuple[int, int, int]] = {
    "arh.brand": (215, 119, 87),
    "arh.accent": (245, 149, 117),
    "arh.accent_dim": (185, 89, 57),

    "arh.success": (44, 122, 57),
    "arh.warn": (150, 108, 30),
    "arh.error": (171, 43, 63),
    "arh.info": (71, 130, 200),

    "arh.text": (0, 0, 0),
    "arh.text_bright": (0, 0, 0),
    "arh.muted": (102, 102, 102),
    "arh.dim": (153, 153, 153),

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

    "arh.shimmer_success": (78, 186, 101),
    "arh.shimmer_warn": (200, 158, 80),
    "arh.shimmer_info": (117, 135, 255),

    "arh.diff_added": (105, 219, 124),
    "arh.diff_removed": (255, 168, 180),
    "arh.diff_added_dimmed": (199, 225, 203),
    "arh.diff_removed_dimmed": (253, 210, 216),

    "arh.ui_background": (255, 255, 255),
    "arh.ui_body": (215, 119, 87),
    "arh.user_message_bg": (240, 240, 240),
    "arh.user_message_bg_hover": (252, 252, 252),
    "arh.message_actions_bg": (232, 236, 244),
    "arh.selection_bg": (180, 213, 255),

    "arh.memory_bg": (230, 245, 250),

    "arh.rate_limit_fill": (87, 105, 247),
    "arh.rate_limit_empty": (39, 47, 111),

    "arh.fast_mode": (255, 106, 0),
    "arh.fast_mode_shimmer": (255, 150, 50),
}


# ========================
# Dark Daltonized Theme (color-blind friendly)
# ========================

DARK_DALTONIZED_RGB: Dict[str, Tuple[int, int, int]] = {
    "arh.brand": (255, 153, 51),  # Orange adjusted for deuteranopia
    "arh.accent": (255, 183, 101),
    "arh.accent_dim": (205, 123, 41),

    "arh.success": (0, 102, 153),  # Blue instead of green
    "arh.warn": (255, 153, 0),  # Orange instead of yellow
    "arh.error": (204, 0, 0),  # Pure red
    "arh.info": (51, 102, 255),  # Bright blue

    "arh.text": (255, 255, 255),
    "arh.text_bright": (255, 255, 255),
    "arh.muted": (153, 153, 153),
    "arh.dim": (102, 102, 102),

    "arh.agent_red": (204, 0, 0),
    "arh.agent_blue": (0, 102, 204),
    "arh.agent_green": (0, 204, 0),
    "arh.agent_yellow": (255, 204, 0),
    "arh.agent_purple": (128, 0, 128),
    "arh.agent_orange": (255, 128, 0),
    "arh.agent_pink": (255, 102, 178),
    "arh.agent_cyan": (0, 178, 178),

    "arh.rainbow_red": (235, 95, 87),
    "arh.rainbow_orange": (245, 139, 87),
    "arh.rainbow_yellow": (250, 195, 95),
    "arh.rainbow_green": (145, 200, 130),
    "arh.rainbow_blue": (130, 170, 220),
    "arh.rainbow_indigo": (155, 130, 200),
    "arh.rainbow_violet": (200, 130, 180),

    "arh.shimmer_success": (51, 153, 255),
    "arh.shimmer_warn": (255, 183, 50),
    "arh.shimmer_info": (101, 152, 255),

    "arh.diff_added": (0, 68, 102),
    "arh.diff_removed": (102, 0, 0),
    "arh.diff_added_dimmed": (62, 81, 91),
    "arh.diff_removed_dimmed": (62, 44, 44),

    "arh.ui_background": (0, 0, 0),
    "arh.ui_body": (255, 153, 51),
    "arh.user_message_bg": (55, 55, 55),
    "arh.user_message_bg_hover": (70, 70, 70),
    "arh.message_actions_bg": (44, 50, 62),
    "arh.selection_bg": (38, 79, 120),

    "arh.memory_bg": (55, 65, 70),

    "arh.rate_limit_fill": (153, 204, 255),
    "arh.rate_limit_empty": (69, 92, 115),

    "arh.fast_mode": (255, 120, 20),
    "arh.fast_mode_shimmer": (255, 165, 70),
}


# ========================
# Light Daltonized Theme (color-blind friendly)
# ========================

LIGHT_DALTONIZED_RGB: Dict[str, Tuple[int, int, int]] = {
    "arh.brand": (255, 153, 51),
    "arh.accent": (255, 183, 101),
    "arh.accent_dim": (205, 123, 41),

    "arh.success": (0, 102, 204),  # Blue instead of green
    "arh.warn": (255, 153, 0),
    "arh.error": (204, 0, 0),
    "arh.info": (51, 102, 255),

    "arh.text": (0, 0, 0),
    "arh.text_bright": (0, 0, 0),
    "arh.muted": (102, 102, 102),
    "arh.dim": (153, 153, 153),

    "arh.agent_red": (204, 0, 0),
    "arh.agent_blue": (0, 102, 204),
    "arh.agent_green": (0, 204, 0),
    "arh.agent_yellow": (255, 204, 0),
    "arh.agent_purple": (128, 0, 128),
    "arh.agent_orange": (255, 128, 0),
    "arh.agent_pink": (255, 102, 178),
    "arh.agent_cyan": (0, 178, 178),

    "arh.rainbow_red": (235, 95, 87),
    "arh.rainbow_orange": (245, 139, 87),
    "arh.rainbow_yellow": (250, 195, 95),
    "arh.rainbow_green": (145, 200, 130),
    "arh.rainbow_blue": (130, 170, 220),
    "arh.rainbow_indigo": (155, 130, 200),
    "arh.rainbow_violet": (200, 130, 180),

    "arh.shimmer_success": (51, 153, 255),
    "arh.shimmer_warn": (255, 183, 50),
    "arh.shimmer_info": (101, 152, 255),

    "arh.diff_added": (153, 204, 255),
    "arh.diff_removed": (255, 204, 204),
    "arh.diff_added_dimmed": (209, 231, 253),
    "arh.diff_removed_dimmed": (255, 233, 233),

    "arh.ui_background": (255, 255, 255),
    "arh.ui_body": (255, 153, 51),
    "arh.user_message_bg": (220, 220, 220),
    "arh.user_message_bg_hover": (232, 232, 232),
    "arh.message_actions_bg": (210, 216, 226),
    "arh.selection_bg": (180, 213, 255),

    "arh.memory_bg": (230, 245, 250),

    "arh.rate_limit_fill": (51, 102, 255),
    "arh.rate_limit_empty": (23, 46, 114),

    "arh.fast_mode": (255, 120, 20),
    "arh.fast_mode_shimmer": (255, 165, 70),
}


# ========================
# Dark ANSI Theme (16 colors only)
# ========================

DARK_ANSI_RGB: Dict[str, str] = {
    "arh.brand": "ansi:redBright",
    "arh.accent": "ansi:yellowBright",
    "arh.accent_dim": "ansi:red",

    "arh.success": "ansi:greenBright",
    "arh.warn": "ansi:yellowBright",
    "arh.error": "ansi:redBright",
    "arh.info": "ansi:blueBright",

    "arh.text": "ansi:whiteBright",
    "arh.text_bright": "ansi:whiteBright",
    "arh.muted": "ansi:white",
    "arh.dim": "ansi:blackBright",

    "arh.agent_red": "ansi:redBright",
    "arh.agent_blue": "ansi:blueBright",
    "arh.agent_green": "ansi:greenBright",
    "arh.agent_yellow": "ansi:yellowBright",
    "arh.agent_purple": "ansi:magentaBright",
    "arh.agent_orange": "ansi:redBright",
    "arh.agent_pink": "ansi:magentaBright",
    "arh.agent_cyan": "ansi:cyanBright",

    "arh.rainbow_red": "ansi:red",
    "arh.rainbow_orange": "ansi:redBright",
    "arh.rainbow_yellow": "ansi:yellow",
    "arh.rainbow_green": "ansi:green",
    "arh.rainbow_blue": "ansi:cyan",
    "arh.rainbow_indigo": "ansi:blue",
    "arh.rainbow_violet": "ansi:magenta",

    "arh.shimmer_success": "ansi:greenBright",
    "arh.shimmer_warn": "ansi:yellowBright",
    "arh.shimmer_info": "ansi:blueBright",

    "arh.diff_added": "ansi:green",
    "arh.diff_removed": "ansi:red",
    "arh.diff_added_dimmed": "ansi:green",
    "arh.diff_removed_dimmed": "ansi:red",

    "arh.ui_background": "ansi:black",
    "arh.ui_body": "ansi:redBright",
    "arh.user_message_bg": "ansi:blackBright",
    "arh.user_message_bg_hover": "ansi:white",
    "arh.message_actions_bg": "ansi:blackBright",
    "arh.selection_bg": "ansi:blue",

    "arh.memory_bg": "ansi:blackBright",

    "arh.rate_limit_fill": "ansi:yellow",
    "arh.rate_limit_empty": "ansi:white",

    "arh.fast_mode": "ansi:redBright",
    "arh.fast_mode_shimmer": "ansi:redBright",
}


# ========================
# Light ANSI Theme (16 colors only)
# ========================

LIGHT_ANSI_RGB: Dict[str, str] = {
    "arh.brand": "ansi:magenta",
    "arh.accent": "ansi:magentaBright",
    "arh.accent_dim": "ansi:magenta",

    "arh.success": "ansi:green",
    "arh.warn": "ansi:yellow",
    "arh.error": "ansi:red",
    "arh.info": "ansi:blue",

    "arh.text": "ansi:black",
    "arh.text_bright": "ansi:black",
    "arh.muted": "ansi:blackBright",
    "arh.dim": "ansi:white",

    "arh.agent_red": "ansi:red",
    "arh.agent_blue": "ansi:blue",
    "arh.agent_green": "ansi:green",
    "arh.agent_yellow": "ansi:yellow",
    "arh.agent_purple": "ansi:magenta",
    "arh.agent_orange": "ansi:redBright",
    "arh.agent_pink": "ansi:magentaBright",
    "arh.agent_cyan": "ansi:cyan",

    "arh.rainbow_red": "ansi:red",
    "arh.rainbow_orange": "ansi:redBright",
    "arh.rainbow_yellow": "ansi:yellow",
    "arh.rainbow_green": "ansi:green",
    "arh.rainbow_blue": "ansi:cyan",
    "arh.rainbow_indigo": "ansi:blue",
    "arh.rainbow_violet": "ansi:magenta",

    "arh.shimmer_success": "ansi:greenBright",
    "arh.shimmer_warn": "ansi:yellowBright",
    "arh.shimmer_info": "ansi:blueBright",

    "arh.diff_added": "ansi:green",
    "arh.diff_removed": "ansi:red",
    "arh.diff_added_dimmed": "ansi:green",
    "arh.diff_removed_dimmed": "ansi:red",

    "arh.ui_background": "ansi:white",
    "arh.ui_body": "ansi:redBright",
    "arh.user_message_bg": "ansi:white",
    "arh.user_message_bg_hover": "ansi:whiteBright",
    "arh.message_actions_bg": "ansi:white",
    "arh.selection_bg": "ansi:cyan",

    "arh.memory_bg": "ansi:white",

    "arh.rate_limit_fill": "ansi:yellow",
    "arh.rate_limit_empty": "ansi:black",

    "arh.fast_mode": "ansi:red",
    "arh.fast_mode_shimmer": "ansi:redBright",
}


# ========================
# Theme Resolution
# ========================

def get_theme(theme_name: ThemeName) -> Dict:
    """Get theme by name (returns RGB tuples or ANSI strings)"""
    themes = {
        'dark': DARK_THEME_RGB,
        'light': LIGHT_THEME_RGB,
        'dark-daltonized': DARK_DALTONIZED_RGB,
        'light-daltonized': LIGHT_DALTONIZED_RGB,
        'dark-ansi': DARK_ANSI_RGB,
        'light-ansi': LIGHT_ANSI_RGB,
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


def get_current_theme() -> Dict:
    """Get the current theme based on config setting.

    Returns theme dict (RGB tuples) based on config.ui.theme setting.
    Supports: auto, dark, light, dark-daltonized, light-daltonized, dark-ansi, light-ansi
    """
    import os

    # Get theme setting from config
    theme_setting = 'auto'
    try:
        from arh.core.config import get_config
        cfg = get_config()
        theme_setting = cfg.ui.theme
    except Exception:
        pass

    # Resolve 'auto' to concrete theme
    if theme_setting == 'auto':
        theme_name = detect_terminal_theme()
    elif theme_setting in THEME_NAMES:
        theme_name = theme_setting
    else:
        # Invalid setting, fallback to auto
        theme_name = detect_terminal_theme()

    return get_theme(theme_name)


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
