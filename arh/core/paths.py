"""
ARH path管理 — 参考 hermes_constants.py

提供所有path's单一事实源（Single Source of Truth），
避免代码各处硬encoding "data/" / "logs/" 等相对path。

设计原则（抄自 hermes）：
1. 环境变量 ARH_HOME 优先；默认 ~/.arh
2. 数据with源码分离：源码in repo 里，run时statusin ARH_HOME
3. 兼容mode：if ARH_HOME not存in但 ./data 存in，自动走 repo-local mode（向后兼容）
4. 子directory按用途分：data/（DB/JSON）、logs/、memory/、sessions/、skills/、hooks/、cron/、cache/

使用：
    from arh.core.paths import get_arh_home, get_memory_dir
    home = get_arh_home()
    mem_dir = get_memory_dir()
"""

from __future__ import annotations

import os
from pathlib import Path


# ============ 核心：HOME parse ============

# globalcache（避免每次重算）
_HOME_CACHE: Path | None = None
_LEGACY_MODE_CACHE: bool | None = None


def get_arh_home() -> Path:
    """return ARH 's根directory

    优先级：
    1. 环境变量 ARH_HOME（绝对path）
    2. 兼容mode：ifwhen前 cwd 有 ./data/arh.db，return ./（legacy repo-local）
    3. 默认：~/.arh

    兼容mode说明：
    - 老用户's数据in repo 根's data/，我们not强制搬家
    - 新用户start时 ~/.arh 会被create
    - 升级后可以用 `arh migrate-home` 把老数据搬to ~/.arh
    """
    global _HOME_CACHE
    if _HOME_CACHE is not None:
        return _HOME_CACHE

    # 1. 环境变量优先
    env_val = os.environ.get("ARH_HOME", "").strip()
    if env_val:
        _HOME_CACHE = Path(env_val).expanduser().resolve()
        return _HOME_CACHE

    # 2. 兼容 repo-local mode：if cwd 下 data/arh.db 已存in，认为is老用户
    if _is_legacy_repo_mode():
        _HOME_CACHE = Path.cwd().resolve()
        return _HOME_CACHE

    # 3. 默认 ~/.arh
    _HOME_CACHE = (Path.home() / ".arh").resolve()
    return _HOME_CACHE


def _is_legacy_repo_mode() -> bool:
    """检测when前isnotis老 repo-local mode"""
    global _LEGACY_MODE_CACHE
    if _LEGACY_MODE_CACHE is not None:
        return _LEGACY_MODE_CACHE
    cwd = Path.cwd()
    _LEGACY_MODE_CACHE = (
        (cwd / "data" / "arh.db").exists()
        or (cwd / "data" / "memory").is_dir()
    )
    return _LEGACY_MODE_CACHE


def is_legacy_mode() -> bool:
    """对外暴露：isnot处于 legacy repo-local mode"""
    # 若用户明确设 ARH_HOME，就notis legacy 
    if os.environ.get("ARH_HOME", "").strip():
        return False
    return _is_legacy_repo_mode()


def reset_cache() -> None:
    """清Nonepathcache（主要给单测用）"""
    global _HOME_CACHE, _LEGACY_MODE_CACHE
    _HOME_CACHE = None
    _LEGACY_MODE_CACHE = None


# ============ 子directory ============

def _mkdir(p: Path) -> Path:
    """createdirectory（若not存in）并return"""
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_data_dir() -> Path:
    """data directory：DB / JSON / audit log 等

    legacy: <repo>/data
    new:    ~/.arh/data
    """
    home = get_arh_home()
    # legacy mode下 data in home 下面（即 cwd/data）
    return _mkdir(home / "data")


def get_logs_dir() -> Path:
    """logdirectory：arh.log / errors.log 等

    legacy: <repo>/logs
    new:    ~/.arh/logs
    """
    return _mkdir(get_arh_home() / "logs")


def get_memory_dir() -> Path:
    """记忆directory：markdown + MEMORY.md + sessions/"""
    return _mkdir(get_data_dir() / "memory")


def get_sessions_dir() -> Path:
    """Session L2 反思摘要存储"""
    return _mkdir(get_memory_dir() / "sessions")


def get_skills_user_dir() -> Path:
    """用户自定义 skill directory（with内置 skill mergeload）

    legacy: <repo>/arh/skills/user（not推荐）
    new:    ~/.arh/skills
    """
    return _mkdir(get_arh_home() / "skills")


def get_skills_learned_dir() -> Path:
    """L3 自动提取's skill directory"""
    # 两种选择：repo 内（已有）vs ~/.arh 下
    # 我们保留 repo 内那个（arh/skills/learned）做为"内置可shared"'s
    # 新增 ~/.arh/skills/learned/ 给when前用户独有's（learned from this user）
    # 这里return用户私有's
    return _mkdir(get_skills_user_dir() / "learned")


def get_hooks_dir() -> Path:
    """用户 shell hook 脚本"""
    return _mkdir(get_arh_home() / "hooks")


def get_cron_dir() -> Path:
    """Cron task定义"""
    return _mkdir(get_arh_home() / "cron")


def get_cache_dir() -> Path:
    """通用cache（model price / env_snapshot / prompt snapshot 等）"""
    return _mkdir(get_arh_home() / "cache")


def get_checkpoints_dir() -> Path:
    """Checkpoint 存档（taskresume用）"""
    return _mkdir(get_data_dir() / "checkpoints")


# ============ 常用file ============

def get_config_path() -> Path:
    """主 config.yaml path

    优先级：
    1. 环境变量 ARH_CONFIG
    2. ~/.arh/config.yaml （若已存in）
    3. <repo>/config.yaml （legacy）
    """
    env_val = os.environ.get("ARH_CONFIG", "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()

    user_config = get_arh_home() / "config.yaml"
    if user_config.exists():
        return user_config

    # 回退to repo 's config.yaml
    repo_config = Path.cwd() / "config.yaml"
    if repo_config.exists():
        return repo_config

    # 都not存in —— return ~/.arh/config.yaml（让call方触发首次config）
    return user_config


def get_env_path() -> Path:
    """~/.arh/.env — 存敏感info（API keys 等）"""
    return get_arh_home() / ".env"


def get_soul_path() -> Path:
    """~/.arh/SOUL.md — 用户自定义 persona overlay

    （class似 hermes SOUL.md，start时read，叠加to persona 上）
    """
    return get_arh_home() / "SOUL.md"


def get_db_path() -> Path:
    """主databasefile arh.db"""
    return get_data_dir() / "arh.db"


def get_allow_rules_path() -> Path:
    """审批规则持久化file"""
    return get_data_dir() / "allow_rules.json"


def get_audit_log_path() -> Path:
    """审计log（exec 审批记录）"""
    return get_data_dir() / "audit.log"


def get_env_snapshot_path() -> Path:
    """start时环境探测结果cache"""
    return get_cache_dir() / "env_snapshot.json"


def get_history_path() -> Path:
    """CLI readline 历史（~/.arh_cli_history → ~/.arh/.cli_history）"""
    return get_arh_home() / ".cli_history"


def get_arh_log_path() -> Path:
    """主logfile"""
    return get_logs_dir() / "arh.log"


# ============ toolfunction ============

def display_home() -> str:
    """渲染用 —— 把 $HOME 替换为 ~"""
    h = str(get_arh_home())
    home = str(Path.home())
    if h.startswith(home):
        return "~" + h[len(home):]
    return h


def ensure_structure() -> None:
    """确保所有标准directory存in（首次startcall）"""
    for fn in (
        get_data_dir, get_logs_dir, get_memory_dir, get_sessions_dir,
        get_skills_user_dir, get_skills_learned_dir,
        get_hooks_dir, get_cron_dir, get_cache_dir, get_checkpoints_dir,
    ):
        fn()
