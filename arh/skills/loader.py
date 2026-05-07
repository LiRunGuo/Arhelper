"""
SkillLoader — 扫描 skills 目录，解析 .md 文件
"""

import os
import re
from pathlib import Path
from typing import Dict, List, Optional

import yaml

from arh.core.logger import get_logger
from arh.skills.base import Skill

logger = get_logger(__name__)


FRONTMATTER_PATTERN = re.compile(
    r"^---\s*\n(.*?)\n---\s*\n(.*)", re.DOTALL
)


class SkillLoader:
    """Skill 加载器

    从指定目录扫描 .md 文件，解析为 Skill 对象注册到内存。
    支持：
    - 内置 skills 目录：arh/skills/builtin/
    - 用户自定义目录：由 load_dir() 指定
    """

    def __init__(self):
        self._skills: Dict[str, Skill] = {}

    # ---- 查询 ----

    def get(self, name: str) -> Optional[Skill]:
        return self._skills.get(name)

    def list_skills(self) -> List[str]:
        return list(self._skills.keys())

    def all_skills(self) -> Dict[str, Skill]:
        return dict(self._skills)

    def register(self, skill: Skill) -> None:
        if skill.name in self._skills:
            logger.warning(f"覆盖同名 Skill: {skill.name}")
        self._skills[skill.name] = skill
        logger.debug(f"注册 Skill: {skill.name}")

    # ---- 加载 ----

    def load_builtin(self) -> int:
        """加载内置 skills"""
        builtin_dir = Path(__file__).parent / "builtin"
        if not builtin_dir.exists():
            logger.warning(f"内置 Skill 目录不存在: {builtin_dir}")
            return 0
        return self.load_dir(str(builtin_dir))

    def load_dir(self, dir_path: str) -> int:
        """扫描目录加载所有 .md skills

        Args:
            dir_path: 目录路径

        Returns:
            加载成功的 skill 数量
        """
        p = Path(dir_path)
        if not p.exists():
            logger.warning(f"Skill 目录不存在: {dir_path}")
            return 0

        count = 0
        for md_file in p.rglob("*.md"):
            # 跳过 README 和以 _ 开头的文件
            if md_file.name.lower() in ("readme.md",) or md_file.name.startswith("_"):
                continue
            try:
                skill = self.load_file(str(md_file))
                if skill is not None:
                    self.register(skill)
                    count += 1
            except Exception as e:
                logger.warning(f"加载 skill 失败 {md_file}: {e}")
        logger.info(f"从 {dir_path} 加载 {count} 个 skills")
        return count

    def load_file(self, path: str) -> Optional[Skill]:
        """解析单个 .md 文件"""
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()

        match = FRONTMATTER_PATTERN.match(content)
        if not match:
            logger.warning(f"Skill 文件缺少 YAML frontmatter: {path}")
            return None

        frontmatter_str, body = match.group(1), match.group(2)
        try:
            meta = yaml.safe_load(frontmatter_str) or {}
        except yaml.YAMLError as e:
            logger.warning(f"Skill frontmatter 解析失败 {path}: {e}")
            return None

        name = meta.get("name")
        if not name:
            logger.warning(f"Skill 缺少 name: {path}")
            return None

        skill = Skill(
            name=str(name),
            description=str(meta.get("description", "")),
            version=str(meta.get("version", "1.0")),
            tools=list(meta.get("tools") or []),
            parameters=dict(meta.get("parameters") or {}),
            max_turns=int(meta.get("max_turns", 10)),
            use_subagent=bool(meta.get("use_subagent", True)),
            prompt_template=body.strip(),
            file_path=path,
        )
        return skill


# 全局实例
skill_loader = SkillLoader()
