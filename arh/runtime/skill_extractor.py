"""
SkillExtractor — L3 反思：从成功任务中自动提取可复用 Skill

参考 hermes-agent 的 skill_manager_tool.py：
- 成功的复杂任务（5+ tool_calls 且无致命错误）完成后触发
- LLM 基于"任务描述 + 工具序列 + 最终产物"生成 SKILL.md
- 弹出审批（AskUserQuestion）让用户确认"是否保存为 Skill"
- 用户确认后写入 arh/skills/learned/<slug>/SKILL.md

写入的 skill 与内置 skill 格式完全一致：YAML frontmatter + body
下次被 SkillLoader 自动加载，可通过 /skill <name> 或 LLM 工具调用复用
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


# 提取 skill 的 LLM system prompt（中文 + 强结构化输出）
_SKILL_EXTRACTOR_SYSTEM = """你是一个"工作流模板提取器"。

你会收到一段**已成功完成的用户任务**，包括：用户原始诉求、使用的工具序列、最终产物。
请把它浓缩成一份可被复用的 Skill 模板。

**硬要求**：
1. 严格输出一个完整的 SKILL.md（包括 `---` YAML frontmatter 和 markdown body）
2. **泛化具体值**（如具体文件路径换成 {path}、具体主题换成 {topic}）
3. 不要复述工具的执行结果；重点是"这个任务类型下应该按什么顺序调用哪些工具"
4. 控制在 80 行以内；简洁、直接、可操作
5. 只输出 SKILL.md 内容，不要任何前言、解释、包装

**SKILL.md 格式**：
```
---
name: <slug-like-kebab-case>
description: <一句话描述，≤60 字>
version: "1.0"
use_subagent: true
parameters:
  <param_name>:
    type: string
    required: true
    description: <参数描述>
    default: <可选>
tools:
  - <列出关键工具>
max_turns: 10
---

# <skill 的友好名称>

<1-2 句说明何时使用此 skill>

## 执行步骤

1. <第一步做什么，用哪个工具>
2. <第二步...>
...

## 产物

- <产出什么文件/结论>
```

**例子**（用户任务="写 /tmp/code_health.md 代码健康报告"）：
```
---
name: code-health-report
description: 生成代码仓库的健康度分析报告（文件统计、子包占比、TODO 标记）
version: "1.0"
use_subagent: true
parameters:
  repo_path:
    type: string
    required: true
    description: 要分析的代码仓库绝对路径
  output_path:
    type: string
    required: true
    description: 输出报告路径，建议 /tmp/code_health.md
tools:
  - exec
  - write_file
max_turns: 10
---

# Code Health Report

当用户希望快速了解一个仓库的代码健康度（总行数、目录占比、TODO 分布）时使用。

## 执行步骤

1. `exec` 运行 `find {repo_path} -name "*.py" -not -path "*/.venv/*" | wc -l` 统计文件数
2. `exec` 运行 `find {repo_path} -name "*.py" -exec wc -l {} \\; | sort -rn | head -15` 找 Top 15 大文件
3. `exec` 运行 `grep -rn "TODO\\|FIXME" {repo_path} --include="*.py"` 找未完成标记
4. `write_file` 输出结构化报告到 {output_path}

## 产物

- `{output_path}`：包含总体统计、Top 10 大文件、TODO 列表的 markdown 报告
```
"""


@dataclass
class ExtractedSkill:
    """提取出的 skill 结果"""
    name: str
    description: str
    raw_markdown: str  # 完整 SKILL.md 内容（含 frontmatter）
    file_path: Optional[str] = None  # 写入后的路径


def _slugify(text: str, maxlen: int = 40) -> str:
    """把任意文本规范化为 kebab-case slug（强制 ASCII）"""
    # 只保留 ASCII 字母数字 + 空格 + 连字符
    s = re.sub(r"[^A-Za-z0-9\s-]", "", text.lower())
    s = re.sub(r"[\s_]+", "-", s).strip("-")
    s = s[:maxlen].strip("-")
    return s or "unnamed-skill"


class SkillExtractor:
    """L3 技能提取器

    用法：
        extractor = SkillExtractor(approval_callback=my_approval_fn)
        skill = await extractor.try_extract(
            user_query="...",
            tool_summary=[...],  # 工具调用摘要
            final_reply="...",
            provider=llm_provider,
        )
        if skill:
            approved = await extractor.ask_approval(skill)
            if approved:
                extractor.save(skill)
    """

    def __init__(self, skills_dir: str = "", approval_callback=None):
        # 默认写 ~/.arh/skills/learned/；legacy 模式下写 arh/skills/learned/
        if not skills_dir:
            try:
                from arh.core.paths import get_skills_learned_dir, is_legacy_mode
                skills_dir = str(get_skills_learned_dir())
                # legacy 模式下我们仍希望 learned 进 repo 内（为了"开箱即用"）
                if is_legacy_mode():
                    # 不改 —— 保留老路径 arh/skills/learned 让老用户不受影响
                    skills_dir = "arh/skills/learned"
            except Exception:
                skills_dir = "arh/skills/learned"
        self.skills_dir = Path(skills_dir)
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        # 审批回调：async fn(ExtractedSkill) -> bool
        # True=用户确认保存，False=拒绝
        self._approval_callback = approval_callback

    # ---- 触发条件判断 ----

    @staticmethod
    def should_suggest_extraction(
        total_tool_calls: int,
        success: bool,
        final_reply: str,
    ) -> bool:
        """是否应该建议用户提取此任务为 skill

        触发条件（保守，避免打扰用户）：
        - 成功完成（success=True）
        - 至少 5 次工具调用（简单任务不值得沉淀）
        - 最终回复非空（确保任务完成了）
        - 回复中无明显错误关键词
        """
        if not success:
            return False
        if total_tool_calls < 5:
            return False
        if not final_reply or len(final_reply.strip()) < 50:
            return False
        # 粗筛"任务失败"信号
        bad_kw = ["无法完成", "执行失败", "抱歉", "遇到错误", "已放弃", "failed to"]
        low = final_reply.lower()
        if any(kw in final_reply for kw in bad_kw) or "failed" in low:
            return False
        return True

    # ---- LLM 提取 ----

    async def try_extract(
        self,
        user_query: str,
        tool_summary: List[Dict[str, Any]],
        final_reply: str,
        provider,
    ) -> Optional[ExtractedSkill]:
        """让 LLM 生成一份 SKILL.md

        Args:
            user_query: 用户原始请求
            tool_summary: 工具调用简要列表（[{name, args_preview, success}]）
            final_reply: 任务最终回复
            provider: LLM provider

        Returns:
            ExtractedSkill 或 None（LLM 失败）
        """
        if provider is None:
            return None

        # 压缩 tool_summary 避免过长
        tool_lines: List[str] = []
        for i, t in enumerate(tool_summary[:30]):
            name = t.get("name", "?")
            args = t.get("args_preview", "")
            ok = "✓" if t.get("success", True) else "✗"
            tool_lines.append(f"{i+1}. {ok} {name}({args})")

        user_prompt = (
            f"**用户原始请求**：\n{user_query[:1500]}\n\n"
            f"**工具调用序列（共 {len(tool_summary)} 步）**：\n"
            f"{chr(10).join(tool_lines)}\n\n"
            f"**最终回复（节选）**：\n{final_reply[:1500]}\n\n"
            f"请按上方规范输出一份 SKILL.md。"
        )

        messages = [
            {"role": "system", "content": _SKILL_EXTRACTOR_SYSTEM},
            {"role": "user", "content": user_prompt},
        ]

        try:
            response = await provider.chat(messages=messages, temperature=0.3)
            raw = (response.content or "").strip()
        except Exception as e:
            logger.warning(f"[SkillExtractor] LLM 生成失败: {e}")
            return None

        # 去掉代码块包裹
        raw = re.sub(r"^```(?:markdown)?\s*\n", "", raw)
        raw = re.sub(r"\n```\s*$", "", raw).strip()

        # 基本合法性校验：有 frontmatter + 有 body
        # 注：本提取在后台尽力而为，LLM 偶尔不按格式返回是常态，
        # 不要用 warning 否则会污染前台 CLI（见 logger 控制台默认 WARNING+）。
        if not raw.startswith("---"):
            logger.debug(f"[SkillExtractor] LLM 返回无 frontmatter，丢弃: {raw[:200]}")
            return None

        # 解析 name
        fm_match = re.match(r"^---\s*\n(.+?)\n---\s*\n", raw, re.DOTALL)
        if not fm_match:
            logger.debug("[SkillExtractor] frontmatter 格式不合法")
            return None
        fm_text = fm_match.group(1)
        name_match = re.search(r"^name:\s*(.+?)$", fm_text, re.MULTILINE)
        desc_match = re.search(r"^description:\s*(.+?)$", fm_text, re.MULTILINE)
        if not name_match:
            logger.debug("[SkillExtractor] frontmatter 缺 name")
            return None

        name = name_match.group(1).strip().strip("\"'")
        desc = (desc_match.group(1).strip().strip("\"'") if desc_match else "")
        name = _slugify(name)

        return ExtractedSkill(
            name=name,
            description=desc,
            raw_markdown=raw,
        )

    # ---- 审批确认 ----

    async def ask_approval(self, skill: ExtractedSkill) -> bool:
        """弹出审批确认，让用户决定是否保存此 Skill

        如果构造时未传 approval_callback，默认自动通过（保持向后兼容）。

        Returns:
            True=用户确认保存，False=拒绝
        """
        if self._approval_callback is None:
            # 无审批回调 → 自动通过（非交互式场景）
            return True

        try:
            result = self._approval_callback(skill)
            # 支持同步和异步回调
            if asyncio.iscoroutine(result):
                return await result
            return bool(result)
        except Exception as e:
            logger.debug(f"[SkillExtractor] 审批回调异常，默认拒绝: {e}")
            return False

    # ---- 落盘 ----

    def save(self, skill: ExtractedSkill, overwrite: bool = False) -> str:
        """写入 arh/skills/learned/<name>/SKILL.md

        Returns:
            写入路径
        """
        skill_dir = self.skills_dir / skill.name
        skill_dir.mkdir(parents=True, exist_ok=True)
        path = skill_dir / "SKILL.md"

        if path.exists() and not overwrite:
            # 同名 skill 已存在：加时间戳后缀
            ts = time.strftime("%Y%m%d-%H%M%S")
            path = skill_dir / f"SKILL.{ts}.md"

        path.write_text(skill.raw_markdown, encoding="utf-8")
        skill.file_path = str(path)
        logger.info(f"[SkillExtractor] 已保存 skill: {path}")
        return str(path)

    def load_learned_skills(self, skill_loader) -> int:
        """把 learned/ 目录下的 skill 注册到 SkillLoader

        供 app.init 调用。
        """
        if not self.skills_dir.exists():
            return 0
        return skill_loader.load_dir(str(self.skills_dir))


# 全局单例
_extractor: Optional[SkillExtractor] = None


def get_extractor() -> SkillExtractor:
    global _extractor
    if _extractor is None:
        _extractor = SkillExtractor()
    return _extractor
