# ARH UI Optimization Plan (Based on Claude Code Design Patterns)

## 1. Theme System Overhaul

### Current State (ARH `theme.py`)
- Single theme (Lobster orange)
- Hex color values
- Basic Rich Theme mapping

### Target State (Claude Code-style)
- 6 themes: `dark`, `light`, `light-daltonized`, `dark-daltonized`, `light-ansi`, `dark-ansi`
- RGB color values (not hex) for consistency
- Auto theme detection via terminal background color
- Semantic color categories

### Implementation Plan

#### Step 1: Rewrite `arh/ui/theme.py`

```python
"""
ARH Theme System — Referenced from Claude Code's theme.ts

Design Principles:
- 6 themes for different terminal capabilities and user needs
- Explicit RGB values (not ANSI codes) for consistency
- Supports color-blind users (daltonized themes)
- Auto-detection via OSC 11 (terminal background color)

Theme Categories:
1. dark (default) — Dark theme with RGB values
2. light — Light theme with RGB values
3. dark-ansi — Dark theme using 16 ANSI colors only
4. light-ansi — Light theme using 16 ANSI colors only
5. dark-daltonized — Color-blind friendly dark theme
6. light-daltonized — Color-blind friendly light theme
"""

from typing import Dict, Tuple

# Type definitions
ThemeName = str  #: 'dark' | 'light' | 'dark-daltonized' | 'light-daltonized' | 'dark-ansi' | 'light-ansi'
ThemeSetting = str  #: 'auto' | ThemeName

# ========================
# Theme Definitions (RGB values)
# ========================

# Dark theme (default)
DARK_THEME = {
    # Brand colors
    "arh.brand": (215, 119, 87),  # Claude orange
    "arh.accent": (245, 149, 117),  # Lighter orange for shimmer
    # Status colors
    "arh.success": (78, 186, 101),  # Green
    "arh.warn": (255, 193, 7),  # Amber
    "arh.error": (255, 107, 128),  # Red
    "arh.info": (87, 105, 247),  # Blue
    # Text colors
    "arh.text": (255, 255, 255),  # White
    "arh.text_bright": (255, 255, 255),  # White (bright)
    "arh.muted": (153, 153, 153),  # Light gray
    "arh.dim": (102, 102, 102),  # Dark gray
    # Agent colors (for sub-agents)
    "arh.agent_red": (220, 38, 38),
    "arh.agent_blue": (37, 99, 235),
    "arh.agent_green": (22, 163, 74),
    "arh.agent_yellow": (202, 138, 4),
    "arh.agent_purple": (147, 51, 234),
    "arh.agent_orange": (234, 88, 12),
    "arh.agent_pink": (219, 39, 119),
    "arh.agent_cyan": (8, 145, 178),
    # Rainbow colors (for keyword highlighting)
    "arh.rainbow_red": (235, 95, 87),
    "arh.rainbow_orange": (245, 139, 87),
    "arh.rainbow_yellow": (250, 195, 95),
    "arh.rainbow_green": (145, 200, 130),
    "arh.rainbow_blue": (130, 170, 220),
    "arh.rainbow_indigo": (155, 130, 200),
    "arh.rainbow_violet": (200, 130, 180),
    # Shimmer colors (lighter versions for loading)
    "arh.shimmer_success": (122, 186, 101),
    "arh.shimmer_warn": (200, 158, 80),
    "arh.shimmer_info": (117, 135, 255),
    # Diff colors (for file edits)
    "arh.diff_added": (105, 219, 124),
    "arh.diff_removed": (255, 168, 180),
    "arh.diff_added_dimmed": (199, 225, 203),
    "arh.diff_removed_dimmed": (253, 210, 216),
    # UI V2 colors (for new UI)
    "arh.ui_body": (215, 119, 87),
    "arh.ui_background": (0, 0, 0),
    "arh.user_message_bg": (55, 55, 55),
    "arh.user_message_bg_hover": (70, 70, 70),
    "arh.message_actions_bg": (44, 50, 62),
    "arh.selection_bg": (38, 79, 120),
}

LIGHT_THEME = {
    # (Same structure, light-appropriate colors)
    ...
}

# (Define other 4 themes similarly)

# ========================
# Theme Resolution
# ========================

THEME_NAMES = ['dark', 'light', 'dark-daltonized', 'light-daltonized', 'dark-ansi', 'light-ansi']

def get_theme(theme_name: ThemeName) -> Dict:
    """Get theme by name"""
    themes = {
        'dark': DARK_THEME,
        'light': LIGHT_THEME,
        'dark-ansi': DARK_ANSI_THEME,
        'light-ansi': LIGHT_ANSI_THEME,
        'dark-daltonized': DARK_DALTONIZED_THEME,
        'light-daltonized': LIGHT_DALTONIZED_THEME,
    }
    return themes.get(theme_name, DARK_THEME)

def detect_terminal_theme() -> str:
    """Detect terminal theme via OSC 11 (background color)
    
    Returns 'dark' or 'light' based on terminal background luminance.
    Falls back to $COLORFGBG environment variable.
    """
    import os
    import sys
    
    # Try OSC 11 query (if terminal supports it)
    # (Implementation depends on terminal capability)
    
    # Fallback: Check $COLORFGBG
    colorfgbg = os.environ.get('COLORFGBG', '')
    if colorfgbg:
        parts = colorfgbg.split(';')
        bg = parts[-1] if parts else ''
        try:
            bg_num = int(bg)
            # 0-6 and 8 are dark ANSI colors
            return 'dark' if bg_num <= 6 or bg_num == 8 else 'light'
        except ValueError:
            pass
    
    # Default to dark
    return 'dark'

def resolve_theme(setting: ThemeSetting) -> ThemeName:
    """Resolve 'auto' to concrete theme name"""
    if setting == 'auto':
        return detect_terminal_theme()
    return setting
```

#### Step 2: Add Theme Configuration to `config.yaml`

```yaml
ui:
  theme: "auto"  # auto | dark | light | dark-daltonized | light-daltonized | dark-ansi | light-ansi
  animations: true  # Enable shimmer effects
  compact_mode: false  # Compact display
```

---

## 2. Enhanced Rendering (StreamRenderer Optimizations)

### Current State
- Basic tool call display
- Simple timing information
- No progress indicators for long-running tools

### Optimizations

#### A. Better Tool Call Display

```python
# In StreamRenderer.render()

if isinstance(event, ToolCallStart):
    # (Existing code...)
    
    # NEW: Show tool argument details in a formatted way
    if event.tool_name in ("exec", "process"):
        # (Existing code...)
    else:
        # NEW: Format arguments as a table (like Claude Code)
        args_table = self._format_args_as_table(event.args)
        c.print(
            Text.from_markup(
                f"  {tool_icon} [arh.tool_name]{event.tool_name}[/]\n"
                f"[arh.muted]{args_table}[/]"
            )
        )
    return

def _format_args_as_table(self, args: dict) -> str:
    """Format tool arguments as a compact table"""
    if not args:
        return ""
    
    lines = []
    for k, v in args.items():
        # Truncate long values
        v_str = str(v)
        if len(v_str) > 80:
            v_str = v_str[:77] + "..."
        lines.append(f"  [arh.tool_arg_key]{k}[/] = [arh.tool_arg_val]{v_str}[/]")
    
    return "\n".join(lines)
```

#### B. Progress Indicators for Long-Running Tools

```python
# In StreamRenderer

def render(self, event):
    # (Existing code...)
    
    # NEW: Progress indicator for long-running tools
    if isinstance(event, ToolCallProgress):
        # Show progress bar or spinner
        progress_bar = self._render_progress_bar(event.progress)
        c.print(
            Text.from_markup(
                f"  [arh.dim]{ICON.HOURGLASS} {progress_bar}[/]"
            )
        )
        return

def _render_progress_bar(self, progress: float, width: int = 20) -> str:
    """Render progress as a bar (like Claude Code)"""
    filled = int(progress * width)
    bar = "█" * filled + "░" * (width - filled)
    pct = int(progress * 100)
    return f"[{bar}] {pct}%"
```

#### C. Better Error Display

```python
# In StreamRenderer

if isinstance(event, ToolCallError):
    # (Existing code...)
    
    # NEW: Show error category with icon
    error_icon = getattr(STATUS_ICON, (event.error_category or "").upper(), ICON.TOOL_FAIL)
    
    # NEW: Show error details in a panel (like Claude Code)
    error_panel = Panel(
        Text.from_markup(
            f"[arh.error]Error: {event.error_category or 'Unknown'}[/]\n"
            f"[arh.muted]{event.error[:500]}[/]"
        ),
        title=f"[arh.panel_title_fail]{error_icon} Tool Failed[/]",
        border_style=COLORS["error"],
        padding=(0, 1),
    )
    c.print(error_panel)
    return
```

---

## 3. Diff Display for File Edits

### Current State
- No diff display for file edits
- Just shows "file edited" message

### Optimization

```python
# NEW: Add diff display to renderer

if isinstance(event, ToolCallComplete):
    if event.tool_name in ("edit_file", "write_file"):
        # NEW: Show diff of changes
        diff_text = self._render_file_diff(event)
        if diff_text:
            c.print(
                Panel(
                    Text.from_markup(diff_text),
                    title=f"[arh.panel_title]{ICON.FILE_EDIT} File Changes[/]",
                    border_style=COLORS["info"],
                    padding=(0, 1),
                )
            )
    # (Rest of existing code...)

def _render_file_diff(self, event) -> str:
    """Render file diff (like Claude Code)"""
    # Get file changes from event
    changes = getattr(event, 'changes', [])
    if not changes:
        return ""
    
    lines = []
    for change in changes:
        if change['type'] == 'added':
            lines.append(f"[arh.diff_added]+ {change['content']}[/]")
        elif change['type'] == 'removed':
            lines.append(f"[arh.diff_removed]- {change['content']}[/]")
        else:
            lines.append(f"  {change['content']}")
    
    return "\n".join(lines)
```

---

## 4. User Interaction Enhancements

### A. Better Input Handling

```python
# In CLI adapter (arh/gateway/cli/adapter.py)

class CLIAdapter:
    def read_input(self) -> str:
        """Read multi-line input (like Claude Code)"""
        # Enable multi-line input with Alt+Enter
        # (Implementation depends on prompt_toolkit version)
        
        # Show inline suggestion (like Claude Code's suggestion)
        # suggestion = self._get_suggestion()
        # if suggestion:
        #     print(f"[arh.suggestion]{suggestion}[/]")
        
        return self.session.prompt()
```

### B. Command Completion

```python
# In arh/gateway/cli/completer.py

class ARHCompleter(Completer):
    def get_completions(self, document, complete_event):
        # (Existing code...)
        
        # NEW: Show command descriptions in completion menu
        if word_before_cursor.startswith('/'):
            for cmd, desc in self.commands.items():
                if cmd.startswith(word_before_cursor):
                    yield Completion(
                        cmd,
                        start_position=-len(word_before_cursor),
                        display=f"{cmd} — {desc}"
                    )
```

---

## 5. Animation and Shimmer Effects

### Current State
- No animations
- Static display only

### Optimization

```python
# NEW: Add shimmer effect (like Claude Code)

class ShimmerEffect:
    """Shimmer animation for loading states"""
    
    SPINNER_FRAMES = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧"]
    
    @staticmethod
    def shimmer_text(text: str, style: str) -> str:
        """Add shimmer effect to text"""
        # (Implementation: animate text with changing style)
        pass

# In StreamRenderer, use shimmer for:
# - LLM thinking (spinner)
# - Tool execution (progress bar)
# - Plan mode (animated border)
```

---

## Implementation Priority

1. **High Priority** (immediate UX improvement):
   - Expand theme system (add dark/light/daltonized themes)
   - Add RGB color values (not hex)
   - Better tool call display (argument formatting)

2. **Medium Priority** (enhanced UX):
   - Progress indicators for long-running tools
   - Better error display (with error categories)
   - Diff display for file edits

3. **Low Priority** (polish):
   - Animation and shimmer effects
   - Multi-line input
   - Command completion with descriptions

---

## Next Steps

1. Implement theme system overhaul (Step 1 & 2 above)
2. Enhance StreamRenderer with better tool display
3. Add diff display for file edits
4. Test with various terminals (dark/light mode)
5. Add theme auto-detection via OSC 11
