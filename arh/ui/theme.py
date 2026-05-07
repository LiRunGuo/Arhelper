"""
ARH 颜色主题（Lobster Palette，参考 OpenClaw）

设计原则：
- 暖橙主色（#FF5A2D）作为品牌色
- 绿/琥珀/红区分 success/warn/error
- 状态背景深色（pending 蓝、success 绿、error 红）给工具块涂底
"""

from rich.theme import Theme


# ---- 核心色板 ----

COLORS = {
    # 主色调（Lobster orange）
    "primary": "#FF5A2D",
    "primary_bright": "#FF7A3D",
    "primary_dim": "#D14A22",

    # 状态色
    "success": "#2FBF71",
    "success_dim": "#1E7F4A",
    "warn": "#FFB020",
    "warn_dim": "#B37A00",
    "error": "#E23D2D",
    "error_dim": "#9B2A1E",
    "info": "#5FB3F2",

    # 中性
    "muted": "#8B7F77",
    "dim": "#6B635D",
    "text": "#D8D2CC",
    "text_bright": "#F5EFE9",

    # 工具状态底色（只用于 rgb() 样式）
    "bg_pending": "#1F2A2F",
    "bg_success": "#1E2D23",
    "bg_error": "#2F1F1F",
    "bg_warn": "#2D2517",
}


# ---- Rich Theme 映射 ----

THEME = Theme({
    # 品牌
    "arh.brand": f"bold {COLORS['primary']}",
    "arh.accent": COLORS["primary_bright"],
    "arh.accent_dim": COLORS["primary_dim"],

    # 状态
    "arh.success": f"bold {COLORS['success']}",
    "arh.warn": f"bold {COLORS['warn']}",
    "arh.error": f"bold {COLORS['error']}",
    "arh.info": COLORS["info"],
    "arh.muted": COLORS["muted"],
    "arh.dim": COLORS["dim"],

    # 语义
    "arh.user": f"bold {COLORS['info']}",
    "arh.assistant": f"bold {COLORS['primary_bright']}",
    "arh.system": COLORS["muted"],

    # 工具
    "arh.tool_name": f"bold {COLORS['primary']}",
    "arh.tool_arg_key": COLORS["info"],
    "arh.tool_arg_val": COLORS["text"],
    "arh.tool_running": COLORS["warn"],
    "arh.tool_ok": COLORS["success"],
    "arh.tool_fail": COLORS["error"],

    # Panel titles
    "arh.panel_title": f"bold {COLORS['primary']}",
    "arh.panel_title_ok": f"bold {COLORS['success']}",
    "arh.panel_title_fail": f"bold {COLORS['error']}",

    # Spinner
    "arh.spinner": COLORS["primary_bright"],
})


# ---- 边框字符 ----

class BoxChars:
    # 普通边框（单线）
    HORIZONTAL = "─"
    VERTICAL = "│"
    TOP_LEFT = "╭"
    TOP_RIGHT = "╮"
    BOTTOM_LEFT = "╰"
    BOTTOM_RIGHT = "╯"
    CROSS = "┼"
    T_DOWN = "┬"
    T_UP = "┴"
    T_RIGHT = "├"
    T_LEFT = "┤"

    # 粗线（重要信息/错误）
    HORIZONTAL_BOLD = "━"
    VERTICAL_BOLD = "┃"
    TOP_LEFT_BOLD = "┏"
    TOP_RIGHT_BOLD = "┓"
    BOTTOM_LEFT_BOLD = "┗"
    BOTTOM_RIGHT_BOLD = "┛"

    # 双线（致命错误）
    HORIZONTAL_DOUBLE = "═"
    VERTICAL_DOUBLE = "║"
    TOP_LEFT_DOUBLE = "╔"
    TOP_RIGHT_DOUBLE = "╗"
    BOTTOM_LEFT_DOUBLE = "╚"
    BOTTOM_RIGHT_DOUBLE = "╝"

    # 常用分隔线
    @staticmethod
    def hr(width: int = 60) -> str:
        return "─" * width

    @staticmethod
    def hr_bold(width: int = 60) -> str:
        return "━" * width

    @staticmethod
    def hr_double(width: int = 60) -> str:
        return "═" * width
