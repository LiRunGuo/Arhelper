"""
ARH Shimmer Effects — Claude Code-style animations

Provides:
- Animated spinners (cycling characters)
- Shimmer text effects (using theme shimmer colors)
- Progress bar animations
- Non-blocking async animations for terminal UI
- Dynamic thinking animation with cyan sparkle patterns

Usage:
    from arh.ui.shimmer import ShimmerSpinner, ThinkingAnimator, render_progress_bar
    
    # In StreamRenderer:
    spinner = ShimmerSpinner(console)
    await spinner.start("Thinking...")
    # ... do work ...
    spinner.stop()
    
    # Dynamic thinking animation:
    animator = ThinkingAnimator(console)
    await animator.start()
    # ... LLM processing ...
    animator.stop()
"""

import asyncio
import random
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


class ThinkingAnimator:
    """Dynamic thinking animation with cyan sparkle patterns (Claude Code style)
    
    Creates a flickering, jumping animation with cyan ✸ ✶ patterns
    and changing words like "Thinking, Processing, Analyzing..."
    
    Usage:
        animator = ThinkingAnimator(console)
        await animator.start()
        # ... LLM processing ...
        animator.stop()
    """
    
    # Sparkle characters that flicker and jump
    SPARKLES = ["✸", "✶", "✦", "✧", "✩", "✪", "✫", "⚡", "💡", "🔮"]
    
    # Words that rotate to show what the LLM might be doing
    THINKING_WORDS = [
        "Thinking", "Processing", "Analyzing", "Reasoning",
        "Computing", "Planning", "Reflecting", "Synthesizing",
        "Exploring", "Evaluating", "Generating", "Understanding",
    ]
    
    def __init__(self, console: Console, style: str = "arh.shimmer_info"):
        self.console = console
        self.style = style
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._frame_index = 0
        self._word_index = 0
        self._sparkle_positions = []
        
    async def start(self, text: str = "") -> None:
        """Start thinking animation"""
        self._running = True
        self._frame_index = 0
        self._word_index = 0
        self._sparkle_positions = self._generate_sparkle_positions()
        self._task = asyncio.create_task(self._animate())
    
    def _generate_sparkle_positions(self) -> List[int]:
        """Generate random positions for sparkle characters"""
        positions = []
        for _ in range(5):  # 5 sparkles at a time
            pos = random.randint(0, 30)  # Spread across ~30 chars
            positions.append(pos)
        return positions
    
    async def _animate(self) -> None:
        """Animation loop - creates flickering, jumping sparkle effect"""
        while self._running:
            # Build display with sparkles and changing word
            display = Text()
            
            # Add flickering sparkles
            sparkle_line = [" "] * 40  # 40-char wide canvas
            for pos in self._sparkle_positions:
                if pos < len(sparkle_line):
                    # Randomly choose sparkle char (flicker effect)
                    if random.random() > 0.3:  # 70% chance to show sparkle
                        sparkle = self.SPARKLES[self._frame_index % len(self.SPARKLES)]
                        sparkle_line[pos] = sparkle
            
            # Add jumping effect (some sparkles move up/down)
            if self._frame_index % 3 == 0:
                self._sparkle_positions = [max(0, p + random.randint(-2, 2)) 
                                           for p in self._sparkle_positions]
            
            # Render sparkles (cyan color)
            sparkle_text = "".join(sparkle_line)
            display.append(f"  {sparkle_text} ", style="cyan")
            
            # Add changing word
            word = self.THINKING_WORDS[self._word_index % len(self.THINKING_WORDS)]
            display.append(f" {word}", style=self.style)
            
            # Add ellipsis that animates
            dots = "." * ((self._frame_index % 3) + 1)
            display.append(f"{dots}  ", style="arh.muted")
            
            # Print with carriage return (overwrite line)
            self.console.print(display, end="\r")
            
            # Update indices
            self._frame_index += 1
            if self._frame_index % 5 == 0:  # Change word every 5 frames
                self._word_index += 1
            
            # Regenerate sparkle positions periodically
            if self._frame_index % 10 == 0:
                self._sparkle_positions = self._generate_sparkle_positions()
            
            await asyncio.sleep(0.15)
    
    def stop(self) -> None:
        """Stop thinking animation"""
        self._running = False
        if self._task:
            self._task.cancel()
            self._task = None
        # Clear the animation line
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
