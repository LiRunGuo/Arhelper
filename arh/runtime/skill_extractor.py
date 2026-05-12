"""SkillExtractor — L3 Reflection: Auto-extract reusable Skill from successful tasks

References hermes-agent's skill_manager_tool.py:
- Triggered after successful complex tasks (5+ tool_calls with no fatal errors)
- LLM generates SKILL.md based on "task description + tool sequence + final artifact"
- Pops approval (AskUserQuestion) for user to confirm "save as Skill"
- After user confirms, writes to arh/skills/learned/<slug>/SKILL.md

Written skill format is identical to built-in skills: YAML frontmatter + body
Auto-loaded by SkillLoader on next invocation, reusable via /skill <name> or LLM tool call
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional


from arh.core.logger import get_logger

logger = get_logger(__name__)


# LLM system prompt for skill extraction (structured output)
_SKILL_EXTRACTOR_SYSTEM = """You are a "workflow template extractor".

You receive a **successfully completed user task**, including: the original user request, tool sequence used, and final artifact.
Please condense it into a reusable Skill template.

**Hard Requirements**:
1. Strictly output a complete SKILL.md (including `---` YAML frontmatter and markdown body)
2. **Generalize specific values** (e.g. specific file paths to {path}, specific topics to {topic})
3. Do not repeat tool execution results; focus on "what tools to call in what order for this task type"
4. Keep within 80 lines; concise, direct, actionable
5. Only output SKILL.md content, no preamble, explanation, or wrapping

**SKILL.md Format**:
```
---
name: <slug-like-kebab-case>
description: <one-sentence description, ≤60 chars>
version: "1.0"
use_subagent: true
parameters:
  <param_name>:
    type: string
    required: true
    description: <parameter description>
    default: <optional>
tools:
  - <list key tools>
max_turns: 10
---

# <skill friendly name>

<1-2 sentences explaining when to use this skill>

## Execution Steps

1. <first step, which tool to use>
2. <second step...>
...

## Artifacts

- <what files/conclusions are produced>
```

**Example** (user task="write /tmp/code_health.md code health report"):
```
---
name: code-health-report
description: Generate code repository health analysis report (file count, sub-package ratios, TODO markers)
version: "1.0"
use_subagent: true
parameters:
  repo_path:
    type: string
    required: true
    description: Absolute path to the code repository to analyze
  output_path:
    type: string
    required: true
    description: Output report path, recommended /tmp/code_health.md
tools:
  - exec
  - write_file
max_turns: 10
---

# Code Health Report

Use when the user wants a quick understanding of a repo's code health (total lines, directory ratios, TODO distribution).

## Execution Steps

1. `exec` run `find {repo_path} -name "*.py" -not -path "*/.venv/*" | wc -l` to count files
2. `exec` run `find {repo_path} -name "*.py" -exec wc -l {} \\; | sort -rn | head -15` to find Top 15 largest files
3. `exec` run `grep -rn "TODO\\|FIXME" {repo_path} --include="*.py"` to find unfinished markers
4. `write_file` output structured report to {output_path}

## Artifacts

- `{output_path}`: Markdown report with overall stats, Top 10 large files, TODO list
```"""


@dataclass
class ExtractedSkill:
    """Extracted skill result"""
    name: str
    description: str
    raw_markdown: str  # Complete SKILL.md content (including frontmatter)
    file_path: Optional[str] = None  # Path after writing


def _slugify(text: str, maxlen: int = 40) -> str:
    """Normalize arbitrary text to kebab-case slug (force ASCII)"""
    # Only keep ASCII letters, numbers, spaces, and hyphens
    s = re.sub(r"[^A-Za-z0-9\s-]", "", text.lower())
    s = re.sub(r"[\s_]+", "-", s).strip("-")
    s = s[:maxlen].strip("-")
    return s or "unnamed-skill"


class SkillExtractor:
    """L3 Skill Extractor

    Usage:
        extractor = SkillExtractor(approval_callback=my_approval_fn)
        skill = await extractor.try_extract(
            user_query="...",
            tool_summary=[...],  # Tool call summary
            final_reply="...",
            provider=llm_provider,
        )
        if skill:
            approved = await extractor.ask_approval(skill)
            if approved:
                extractor.save(skill)
    """

    def __init__(self, skills_dir: str = "", approval_callback=None):
        # Default: write to ~/.arh/skills/learned/; legacy mode: write to arh/skills/learned/
        if not skills_dir:
            try:
                from arh.core.paths import get_skills_learned_dir, is_legacy_mode
                skills_dir = str(get_skills_learned_dir())
                # In legacy mode we still want learned to go into the repo (for "out-of-the-box" experience)
                if is_legacy_mode():
                    # Don't change - keep the old path arh/skills/learned so existing users aren't affected
                    skills_dir = "arh/skills/learned"
            except Exception:
                skills_dir = "arh/skills/learned"
        self.skills_dir = Path(skills_dir)
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        # Approval callback: async fn(ExtractedSkill) -> bool
        # True=user confirmed save, False=rejected
        self._approval_callback = approval_callback

    # ---- Trigger Condition Check ----

    @staticmethod
    def should_suggest_extraction(
        total_tool_calls: int,
        success: bool,
        final_reply: str,
    ) -> bool:
        """Whether to suggest the user extract this task as a skill

        Trigger conditions (conservative, avoid bothering the user):
        - Successfully completed (success=True)
        - At least 5 tool calls (simple tasks aren't worth saving)
        - Final reply is non-empty (ensures task was completed)
        - No obvious error keywords in the reply
        """
        if not success:
            return False
        if total_tool_calls < 5:
            return False
        if not final_reply or len(final_reply.strip()) < 50:
            return False
        # Rough "task failed" signal
        bad_kw = ["unable to complete", "execution failed", "sorry", "encountered error", "aborted", "failed to"]
        low = final_reply.lower()
        if any(kw in final_reply for kw in bad_kw) or "failed" in low:
            return False
        return True

    # ---- LLM Extraction ----

    async def try_extract(
        self,
        user_query: str,
        tool_summary: List[Dict[str, Any]],
        final_reply: str,
        provider,
    ) -> Optional[ExtractedSkill]:
        """Let the LLM generate a SKILL.md

        Args:
            user_query: Original user request
            tool_summary: Brief tool call list ([{name, args_preview, success}])
            final_reply: Final task reply
            provider: LLM provider

        Returns:
            ExtractedSkill or None (LLM failed)
        """
        if provider is None:
            return None

        # Compress tool_summary to avoid excessive length
        tool_lines: List[str] = []
        for i, t in enumerate(tool_summary[:30]):
            name = t.get("name", "?")
            args = t.get("args_preview", "")
            ok = "✓" if t.get("success", True) else "✗"
            tool_lines.append(f"{i+1}. {ok} {name}({args})")

        user_prompt = (
            f"**Original user request**:\n{user_query[:1500]}\n\n"
            f"**Tool call sequence ({len(tool_summary)} steps)**:\n"
            f"{chr(10).join(tool_lines)}\n\n"
            f"**Final reply (excerpt)**:\n{final_reply[:1500]}\n\n"
            f"Please output a SKILL.md according to the specification above."
        )

        messages = [
            {"role": "system", "content": _SKILL_EXTRACTOR_SYSTEM},
            {"role": "user", "content": user_prompt},
        ]

        try:
            response = await provider.chat(messages=messages, temperature=0.3)
            raw = (response.content or "").strip()
        except Exception as e:
            logger.warning(f"[SkillExtractor] LLM generation failed: {e}")
            return None

        # Remove code block wrapping
        raw = re.sub(r"^```(?:markdown)?\s*\n", "", raw)
        raw = re.sub(r"\n```\s*$", "", raw).strip()

        # Basic validity check: has frontmatter + has body
        # Note: This extraction runs best-effort in the background. The LLM occasionally
        # doesn't follow the format. Don't use warning level or it will pollute the CLI
        # (logger defaults to WARNING+ on console).
        if not raw.startswith("---"):
            logger.debug(f"[SkillExtractor] LLM returned without frontmatter, discarding: {raw[:200]}")
            return None

        # Parse name
        fm_match = re.match(r"^---\s*\n(.+?)\n---\s*\n", raw, re.DOTALL)
        if not fm_match:
            logger.debug("[SkillExtractor] frontmatter format invalid")
            return None
        fm_text = fm_match.group(1)
        name_match = re.search(r"^name:\s*(.+?)$", fm_text, re.MULTILINE)
        desc_match = re.search(r"^description:\s*(.+?)$", fm_text, re.MULTILINE)
        if not name_match:
            logger.debug("[SkillExtractor] frontmatter missing name")
            return None

        name = name_match.group(1).strip().strip("\"'")
        desc = (desc_match.group(1).strip().strip("\"'") if desc_match else "")
        name = _slugify(name)

        return ExtractedSkill(
            name=name,
            description=desc,
            raw_markdown=raw,
        )

    # ---- Approval Confirmation ----

    async def ask_approval(self, skill: ExtractedSkill) -> bool:
        """Pop up approval confirmation, letting the user decide whether to save this Skill

        If no approval_callback was provided at construction, auto-approve by default (backward compatible).

        Returns:
            True=user confirmed save, False=rejected
        """
        if self._approval_callback is None:
            # No approval callback -> auto-approve (non-interactive scenario)
            return True

        try:
            result = self._approval_callback(skill)
            # Support both sync and async callbacks
            if asyncio.iscoroutine(result):
                return await result
            return bool(result)
        except Exception as e:
            logger.debug(f"[SkillExtractor] approval callback exception, default reject: {e}")
            return False

    # ---- Persist to disk ----

    def save(self, skill: ExtractedSkill, overwrite: bool = False) -> str:
        """Write to arh/skills/learned/<name>/SKILL.md

        Returns:
            Write path
        """
        skill_dir = self.skills_dir / skill.name
        skill_dir.mkdir(parents=True, exist_ok=True)
        path = skill_dir / "SKILL.md"

        if path.exists() and not overwrite:
            # Skill with same name exists: add timestamp suffix
            ts = time.strftime("%Y%m%d-%H%M%S")
            path = skill_dir / f"SKILL.{ts}.md"

        path.write_text(skill.raw_markdown, encoding="utf-8")
        skill.file_path = str(path)
        logger.info(f"[SkillExtractor] Saved skill: {path}")
        return str(path)

    def load_learned_skills(self, skill_loader) -> int:
        """Register learned/ directory skills into SkillLoader

        Called by app.init.
        """
        if not self.skills_dir.exists():
            return 0
        return skill_loader.load_dir(str(self.skills_dir))


# Global singleton
_extractor: Optional[SkillExtractor] = None


def get_extractor() -> SkillExtractor:
    global _extractor
    if _extractor is None:
        _extractor = SkillExtractor()
    return _extractor
