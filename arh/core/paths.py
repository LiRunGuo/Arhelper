"""
ARH 路径管理 — 参考 hermes_constants.py

提供所有路径的单一事实源（Single Source of Truth），
避免代码各处硬编码 "data/" / "logs/" 等相对路径。

设计原则（抄自 hermes）：
1. 环境变量 ARH_HOME 优先；默认 ~/.arh
2. 数据与源码分离：源码在 repo 里，运行时状态在 ARH_HOME
3. 兼容模式：如果 ARH_HOME 不存在但 ./data 存在，自动走 repo-local 模式（向后兼容）
4. 子目录按用途分：data/（DB/JSON）、logs/、memory/、sessions/、skills/、hooks/、cron/、cache/

使用：
    from arh.core.paths import get_arh_home, get_memory_dir
    home = get_arh_home()
    mem_dir = get_memory_dir()
"""

from __future__ import annotations

import os
from pathlib import Path


# ============ 核心：HOME 解析 ============

# 全局缓存（避免每次重算）
_HOME_CACHE: Path | None = None
_LEGACY_MODE_CACHE: bool | None = None


def get_arh_home() -> Path:
    """返回 ARH 的根目录

    优先级：
    1. 环境变量 ARH_HOME（绝对路径）
    2. 兼容模式：如果当前 cwd 有 ./data/arh.db，返回 ./（legacy repo-local）
    3. 默认：~/.arh

    兼容模式说明：
    - 老用户的数据在 repo 根的 data/，我们不强制搬家
    - 新用户启动时 ~/.arh 会被创建
    - 升级后可以用 `arh migrate-home` 把老数据搬到 ~/.arh
    """
    global _HOME_CACHE
    if _HOME_CACHE is not None:
        return _HOME_CACHE

    # 1. 环境变量优先
    env_val = os.environ.get("ARH_HOME", "").strip()
    if env_val:
        _HOME_CACHE = Path(env_val).expanduser().resolve()
        return _HOME_CACHE

    # 2. 兼容 repo-local 模式：如果 cwd 下 data/arh.db 已存在，认为是老用户
    if _is_legacy_repo_mode():
        _HOME_CACHE = Path.cwd().resolve()
        return _HOME_CACHE

    # 3. 默认 ~/.arh
    _HOME_CACHE = (Path.home() / ".arh").resolve()
    return _HOME_CACHE


def _is_legacy_repo_mode() -> bool:
    """检测当前是不是老 repo-local 模式"""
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
    """对外暴露：是否处于 legacy repo-local 模式"""
    # 若用户明确设 ARH_HOME，就不是 legacy 了
    if os.environ.get("ARH_HOME", "").strip():
        return False
    return _is_legacy_repo_mode()


def reset_cache() -> None:
    """清空路径缓存（主要给单测用）"""
    global _HOME_CACHE, _LEGACY_MODE_CACHE
    _HOME_CACHE = None
    _LEGACY_MODE_CACHE = None


# ============ 子目录 ============

def _mkdir(p: Path) -> Path:
    """创建目录（若不存在）并返回"""
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_data_dir() -> Path:
    """data 目录：DB / JSON / audit log 等

    legacy: <repo>/data
    new:    ~/.arh/data
    """
    home = get_arh_home()
    # legacy 模式下 data 在 home 下面（即 cwd/data）
    return _mkdir(home / "data")


def get_logs_dir() -> Path:
    """日志目录：arh.log / errors.log 等

    legacy: <repo>/logs
    new:    ~/.arh/logs
    """
    return _mkdir(get_arh_home() / "logs")


def get_memory_dir() -> Path:
    """记忆目录：markdown + MEMORY.md + sessions/"""
    return _mkdir(get_data_dir() / "memory")


def get_sessions_dir() -> Path:
    """Session L2 反思摘要存储"""
    return _mkdir(get_memory_dir() / "sessions")


def get_skills_user_dir() -> Path:
    """用户自定义 skill 目录（与内置 skill 合并加载）

    legacy: <repo>/arh/skills/user（不推荐）
    new:    ~/.arh/skills
    """
    return _mkdir(get_arh_home() / "skills")


def get_skills_learned_dir() -> Path:
    """L3 自动提取的 skill 目录"""
    # 两种选择：repo 内（已有）vs ~/.arh 下
    # 我们保留 repo 内那个（arh/skills/learned）做为"内置可共享"的
    # 新增 ~/.arh/skills/learned/ 给当前用户独有的（learned from this user）
    # 这里返回用户私有的
    return _mkdir(get_skills_user_dir() / "learned")


def get_hooks_dir() -> Path:
    """用户 shell hook 脚本"""
    return _mkdir(get_arh_home() / "hooks")


def get_cron_dir() -> Path:
    """Cron 任务定义"""
    return _mkdir(get_arh_home() / "cron")


def get_cache_dir() -> Path:
    """通用缓存（model price / env_snapshot / prompt snapshot 等）"""
    return _mkdir(get_arh_home() / "cache")


def get_checkpoints_dir() -> Path:
    """Checkpoint 存档（任务恢复用）"""
    return _mkdir(get_data_dir() / "checkpoints")


# ============ 常用文件 ============

def get_config_path() -> Path:
    """主 config.yaml 路径

    优先级：
    1. 环境变量 ARH_CONFIG
    2. ~/.arh/config.yaml （若已存在）
    3. <repo>/config.yaml （legacy）
    """
    env_val = os.environ.get("ARH_CONFIG", "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()

    user_config = get_arh_home() / "config.yaml"
    if user_config.exists():
        return user_config

    # 回退到 repo 的 config.yaml
    repo_config = Path.cwd() / "config.yaml"
    if repo_config.exists():
        return repo_config

    # 都不存在 —— 返回 ~/.arh/config.yaml（让调用方触发首次配置）
    return user_config


def get_env_path() -> Path:
    """~/.arh/.env — 存敏感信息（API keys 等）"""
    return get_arh_home() / ".env"


def get_soul_path() -> Path:
    """~/.arh/SOUL.md — 用户自定义 persona overlay

    （类似 hermes SOUL.md，启动时读取，叠加到 persona 上）
    """
    return get_arh_home() / "SOUL.md"


def get_db_path() -> Path:
    """主数据库文件 arh.db"""
    return get_data_dir() / "arh.db"


def get_allow_rules_path() -> Path:
    """审批规则持久化文件"""
    return get_data_dir() / "allow_rules.json"


def get_audit_log_path() -> Path:
    """审计日志（exec 审批记录）"""
    return get_data_dir() / "audit.log"


def get_env_snapshot_path() -> Path:
    """启动时环境探测结果缓存"""
    return get_cache_dir() / "env_snapshot.json"


def get_history_path() -> Path:
    """CLI readline 历史（~/.arh_cli_history → ~/.arh/.cli_history）"""
    return get_arh_home() / ".cli_history"


def get_arh_log_path() -> Path:
    """主日志文件"""
    return get_logs_dir() / "arh.log"


# ============ 工具函数 ============

def display_home() -> str:
    """渲染用 —— 把 $HOME 替换为 ~"""
    h = str(get_arh_home())
    home = str(Path.home())
    if h.startswith(home):
        return "~" + h[len(home):]
    return h


def ensure_structure() -> None:
    """确保所有标准目录存在（首次启动调用）"""
    for fn in (
        get_data_dir, get_logs_dir, get_memory_dir, get_sessions_dir,
        get_skills_user_dir, get_skills_learned_dir,
        get_hooks_dir, get_cron_dir, get_cache_dir, get_checkpoints_dir,
    ):
        fn()
