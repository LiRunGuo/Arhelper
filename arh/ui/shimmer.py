"""
ARH Shimmer Effects — Claude Code-style animations

Provides:
- Animated spinners (cycling characters)
- Shimmer text effects (using theme shimmer colors)
- Progress bar animations
- Non-blocking async animations for terminal UI

Usage:
    from arh.ui.shimmer import ShimmerSpinner, render_progress_bar
    
    # In StreamRenderer:
    spinner = ShimmerSpinner(console)
    await spinner.start("Thinking...")
    # ... do work ...
    spinner.stop()
"""

import asyncio
import time
from typing import List, Optional

from rich.console import Console
from rich.text import Text

from arh.ui.theme import COLORS


# ========================
# Spinner Characters (Claude Code style)
# ========================

SPINNER_FRAMES = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]
SPINNER_DOT_FRAMES = ["   ", ".  ", ".. ", "..."]


class ShimmerSpinner:
    """Animated spinner with shimmer effect (Claude Code style)
    
    Usage:
        spinner = ShimmerSpinner(console)
        await spinner.start("Processing...")
        # ... do work ...
        spinner.stop()
    """
    
    def __init__(self, console: Console, style: str = "arh.spinner"):
        self.console = console
        self.style = style
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._text = ""
        self._frame_index = 0
    
    async def start(self, text: str = "") -> None:
        """Start animated spinner"""
        self._text = text
        self._running = True
        self._frame_index = 0
        self._task = asyncio.create_task(self._animate())
    
    async def _animate(self) -> None:
        """Animation loop"""
        while self._running:
            frame = SPINNER_FRAMES[self._frame_index % len(SPINNER_FRAMES)]
            self._frame_index += 1
            
            # Build display text
            display = Text()
            display.append(frame, style=self.style)
            if self._text:
                display.append(f" {self._text}", style="arh.muted")
            
            # Print with carriage return (overwrite line)
            self.console.print(display, end="\r")
            
            await asyncio.sleep(0.1)
    
    def stop(self) -> None:
        """Stop animated spinner"""
        self._running = False
        if self._task:
            self._task.cancel()
            self._task = None
        # Clear the spinner line
        self.console.print(" " * 80, end="\r")


class DotSpinner:
    """Simple dot spinner (for lightweight operations)"""
    
    def __init__(self, console: Console, style: str = "arh.muted"):
        self.console = console
        self.style = style
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._text = ""
        self._frame_index = 0
    
    async def start(self, text: str = "") -> None:
        """Start dot spinner"""
        self._text = text
        self._running = True
        self._frame_index = 0
        self._task = asyncio.create_task(self._animate())
    
    async def _animate(self) -> None:
        """Animation loop"""
        while self._running:
            frame = SPINNER_DOT_FRAMES[self._frame_index % len(SPINNER_DOT_FRAMES)]
            self._frame_index += 1
            
            display = Text()
            display.append(frame, style=self.style)
            if self._text:
                display.append(f" {self._text}", style="arh.muted")
            
            self.console.print(display, end="\r")
            await asyncio.sleep(0.5)
    
    def stop(self) -> None:
        """Stop spinner"""
        self._running = False
        if self._task:
            self._task.cancel()
            self._task = None
        self.console.print(" " * 80, end="\r")


# ========================
# Progress Bar (Claude Code style)
# ========================

def render_progress_bar(progress: float, width: int = 20, 
                        fill_char: str = "█", empty_char: str = "░") -> str:
    """Render progress as a bar (Claude Code style)"""
    progress = max(0.0, min(1.0, progress))  # Clamp to [0, 1]
    filled = int(progress * width)
    bar = fill_char * filled + empty_char * (width - filled)
    pct = int(progress * 100)
    return f"[{bar}] {pct}%"


class ProgressBar:
    """Animated progress bar (for long-running operations)"""
    
    def __init__(self, console: Console, width: int = 20):
        self.console = console
        self.width = width
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._progress = 0.0
        self._text = ""
    
    async def start(self, text: str = "") -> None:
        """Start progress bar animation"""
        self._text = text
        self._running = True
        self._progress = 0.0
        self._task = asyncio.create_task(self._animate())
    
    async def _animate(self) -> None:
        """Animation loop"""
        while self._running:
            bar_str = render_progress_bar(self._progress, self.width)
            
            display = Text()
            display.append(bar_str, style="arh.info")
            if self._text:
                display.append(f" {self._text}", style="arh.muted")
            
            self.console.print(display, end="\r")
            await asyncio.sleep(0.1)
    
    def update(self, progress: float) -> None:
        """Update progress (0.0 to 1.0)"""
        self._progress = max(0.0, min(1.0, progress))
    
    def stop(self) -> None:
        """Stop progress bar"""
        self._running = False
        if self._task:
            self._task.cancel()
            self._task = None
        # Show final state
        bar_str = render_progress_bar(self._progress, self.width)
        display = Text()
        display.append(bar_str, style="arh.success")
        if self._text:
            display.append(f" {self._text}", style="arh.muted")
        self.console.print(display)
        self.console.print(" " * 80, end="\r")


# ========================
# Shimmer Text Effect
# ========================

def shimmer_text(text: str, base_style: str = "arh.text", 
                shimmer_style: str = "arh.shimmer_primary") -> Text:
    """Create text with shimmer effect (alternating styles)
    
    For terminal UI, this creates a static shimmer effect by
    alternating between base and shimmer styles.
    """
    result = Text()
    chars = list(text)
    
    for i, char in enumerate(chars):
        if char == " ":
            result.append(char)
        elif i % 2 == 0:
            result.append(char, style=base_style)
        else:
            result.append(char, style=shimmer_style)
    
    return result


# ========================
# Integration with StreamRenderer
# ========================

async def render_with_shimmer(console: Console, text: str, 
                             duration: float = 2.0) -> None:
    """Render text with shimmer effect for a duration"""
    shimmer = shimmer_text(text)
    console.print(shimmer)
    
    # For true animation, you'd need Rich's Live display
    # This is a simplified version
    await asyncio.sleep(duration)
