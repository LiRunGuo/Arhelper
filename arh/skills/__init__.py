"""
Skill 声明层 — Markdown + YAML frontmatter 定义的任务模板

参考 OpenClaw 的 SKILL.md 设计：
- Skill 是一个 Markdown 文件，YAML frontmatter 声明元信息（name/tools/parameters）
- Markdown 正文是 system prompt 模板，支持 {parameter} 插值
- Skill 执行 = 构造专用 prompt + 限定工具白名单 + 调用 Runtime（或 SubAgent）

优势（对比纯 Tool 方案）：
- 非开发者可以编写 .md 文件扩展能力
- 声明式、易审核、易版本化
- 热加载（改 .md 不需要重启）

核心类：
- Skill：数据类，封装一个 skill 的 metadata + prompt_template
- SkillLoader：扫描 skills/ 目录，解析 .md
- SkillExecutor：执行 Skill，内部调用 Runtime
"""

from arh.skills.base import Skill, SkillExecutor
from arh.skills.loader import SkillLoader, skill_loader

__all__ = [
    "Skill",
    "SkillExecutor",
    "SkillLoader",
    "skill_loader",
]
