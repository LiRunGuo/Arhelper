"""
AllowRuleStore — command/tool审批记忆

参考 Claude Code 's alwaysAllowRules：用户按 'a' (always) 时把规则write持久化存储，
下次同classcommand自动通ed，not再打扰用户。

两级记忆：
- session 级：仅when前会话有效（memory）
- persistent 级：持久化to data/allow_rules.json（重启后仍生效）

command指纹策略（逐级匹配）：
1. 精确command全文 SHA1 前 16 位（完全相同时才命中）
2. command首 token（shell parse），如 "find" / "grep" / "python3"
3. command首 token + 第二 token（command族），如 "git status" / "pip install"

匹配优先级：精确 > command族 > 首 token。越精确's规则越先命中。
"""

from __future__ import annotations

import hashlib
import json
import shlex
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from arh.core.logger import get_logger

logger = get_logger(__name__)


# ---- command指纹calculate ----

# 已知's venv / 解释器path"末位标准化"map：碰to .../bin/python → "python"，
# 让 family 指纹not受path影响。
_BINARY_NORMALIZE = {
    "python": "python",
    "python3": "python",
    "python3.10": "python",
    "python3.11": "python",
    "python3.12": "python",
    "python3.13": "python",
    "pip": "pip",
    "pip3": "pip",
    "node": "node",
    "npx": "npx",
}


def _normalize_token(tok: str) -> str:
    """归一化一个command token：
    - /path/.venv/bin/python → 'python'
    - /usr/bin/python3.11   → 'python'
    - 纯path → 取 basename
    - 其他 → 原样
    """
    # 含path分隔符 & notis flag/pathparameter
    if "/" in tok and not tok.startswith("-"):
        base = tok.rsplit("/", 1)[-1]
        return _BINARY_NORMALIZE.get(base, base)
    return _BINARY_NORMALIZE.get(tok, tok)


def _split_chain_segments(command: str) -> List[str]:
    """把 'A && B || C ; D | E' 拆成 ['A','B','C','D','E']

    只in顶层（非引号内）split；保守做法：用正则in && / || / ; / | 边界 split。
    """
    import re
    # 匹配 shell 控制操作符（保守：notprocess嵌套引号场景）
    parts = re.split(r"\s*(?:&&|\|\||;|\|)\s*", command)
    return [p.strip() for p in parts if p.strip()]


def _meaningful_segment(command: str) -> str:
    """fromcommand链里挑出"True正干活's那一段"

    原则：
      - skip `cd <dir>`、`mkdir -p`、`echo` 这class辅助前置
      - skip纯 env set `VAR=val`
      - return第一段"看上去isTruecommand"'s部分；若都跳就return原command

    例：
      'cd /a/b && rm -rf x && python -m pytest -v'  → 'python -m pytest -v'
      '(`本来is rm 这种危险段，但 rm __pycache__ not应该is"决定性command"`)'
      'cd /tmp && python app.py'                    → 'python app.py'
      'echo hello && tar xf foo.tar'                → 'tar xf foo.tar'
    """
    SKIPPABLE_HEADS = {
        "cd", "pushd", "popd", "mkdir", "rmdir", "echo", "printf",
        "export", "unset",
    }
    # 'rm -rf __pycache__' 也算辅助清理（小风险，not应该成为 fingerprint 主体）
    # 但只inpath明显is临时/cache时skip
    SKIPPABLE_RM_PATTERNS = (
        "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
        "node_modules", ".venv/", "build/", "dist/", ".tox/",
    )

    segments = _split_chain_segments(command)
    if not segments:
        return command

    chosen: Optional[str] = None
    for seg in segments:
        try:
            toks = shlex.split(seg)
        except ValueError:
            toks = seg.split()
        if not toks:
            continue
        head = toks[0]
        # env VAR=val 形式 → 跳to第一个非赋value token
        i = 0
        while (i < len(toks)
               and "=" in toks[i]
               and not toks[i].startswith("-")
               and not toks[i].startswith("/")):
            i += 1
        if i >= len(toks):
            continue
        head = toks[i]
        # 1) cd / mkdir / echo 等辅助 → 跳
        if head in SKIPPABLE_HEADS:
            continue
        # 2) rm + cachepath → 跳
        if head == "rm" and any(p in seg for p in SKIPPABLE_RM_PATTERNS):
            continue
        # 找to一段Truecommand
        chosen = " ".join(toks[i:])
        break

    return chosen if chosen else command


def _first_tokens(command: str, n: int = 2) -> List[str]:
    """提取command's前 n 个 token（shlex parse，容错 + path归一化）

    会先skip辅助前缀（cd && / env VAR= / sudo），再挑出Truecommand段。
    """
    seg = _meaningful_segment(command)
    try:
        parts = shlex.split(seg)
    except ValueError:
        parts = seg.split()
    out: List[str] = []
    i = 0
    while i < len(parts) and len(out) < n:
        tok = parts[i]
        if tok == "sudo":
            i += 1
            continue
        if "=" in tok and not tok.startswith("-") and not tok.startswith("/"):
            i += 1
            continue
        out.append(_normalize_token(tok))
        i += 1
    return out


def fingerprint_exact(command: str) -> str:
    h = hashlib.sha1(command.strip().encode("utf-8")).hexdigest()[:16]
    return f"exact:{h}"


def fingerprint_family(command: str) -> Optional[str]:
    """command族指纹：'git status' / 'pip install' / 'python -m pytest'

    特殊process：when第二个 token is -m / -c / 子command flag 时，
    continue吸收第三个 token，让 'python -m pytest' 成为一个指纹族
    （而notis退化成 'python'，那样会授权所有 python call——not安全）。
    """
    toks = _first_tokens(command, n=3)
    if not toks:
        return None
    if len(toks) >= 2:
        head, second = toks[0], toks[1]
        if second.startswith("-"):
            # 'python -m pytest' / 'pip install' / 'docker run'
            if second in ("-m", "-c") and len(toks) >= 3:
                # python -m pytest → 'python -m pytest'
                return f"family:{head} {second} {toks[2]}"
            # 'rm -rf' / 'ls -la' → family 仅取 head
            return f"family:{head}"
        # 'git status' / 'pip install' / 'docker compose'
        return f"family:{head} {second}"
    return f"family:{toks[0]}"


def fingerprint_head(command: str) -> Optional[str]:
    """单 token 指纹：'grep' / 'find'"""
    toks = _first_tokens(command, n=1)
    return f"head:{toks[0]}" if toks else None


def fingerprints_for(command: str) -> List[str]:
    """generate多级指纹（from具体to抽象）"""
    fps: List[str] = [fingerprint_exact(command)]
    fam = fingerprint_family(command)
    if fam:
        fps.append(fam)
    head = fingerprint_head(command)
    if head and head != fam:
        fps.append(head)
    return fps


# ---- 规则with存储 ----

@dataclass
class AllowRule:
    """一条审批规则"""
    fingerprint: str          # "exact:xxxx" / "family:git status" / "head:grep"
    scope: str = "session"    # "session" / "persistent"
    operation: str = "exec"   # 一般is exec / tool:name
    sample_command: str = ""  # 原始command（供用户回溯）
    created_at: float = field(default_factory=time.time)
    last_used_at: float = field(default_factory=time.time)
    hit_count: int = 0

    def is_persistent(self) -> bool:
        return self.scope == "persistent"


_DEFAULT_STORE_PATH = "data/allow_rules.json"


def _resolve_default_path() -> str:
    try:
        from arh.core.paths import get_allow_rules_path
        return str(get_allow_rules_path())
    except Exception:
        return _DEFAULT_STORE_PATH


class AllowRuleStore:
    """规则存储：session memory + persistent JSON file"""

    def __init__(self, persistent_path: str = ""):
        # Nonevalue → 用 ARH_HOME parse；保持显式pathparameter（测试用）
        if not persistent_path:
            persistent_path = _resolve_default_path()
        self._persistent_path = Path(persistent_path)
        self._persistent: Dict[str, AllowRule] = {}  # fingerprint -> rule
        self._session: Dict[str, AllowRule] = {}
        self._lock = threading.Lock()
        self._load_persistent()

    def _load_persistent(self) -> None:
        if not self._persistent_path.exists():
            return
        try:
            with open(self._persistent_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for rec in data.get("rules", []):
                rule = AllowRule(**rec)
                self._persistent[rule.fingerprint] = rule
            logger.info(f"[AllowRules] load {len(self._persistent)} 条持久化规则")
        except Exception as e:
            logger.warning(f"[AllowRules] loadfailed: {e}")

    def _save_persistent(self) -> None:
        try:
            self._persistent_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._persistent_path, "w", encoding="utf-8") as f:
                json.dump(
                    {"version": 1, "rules": [asdict(r) for r in self._persistent.values()]},
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
        except Exception as e:
            logger.warning(f"[AllowRules] savefailed: {e}")

    def find_match(
        self,
        command: str,
        operation: str = "exec",
    ) -> Optional[AllowRule]:
        """按多级指纹find命中's规则"""
        fps = fingerprints_for(command)
        with self._lock:
            for fp in fps:
                rule = self._session.get(fp)
                if rule and rule.operation == operation:
                    rule.hit_count += 1
                    rule.last_used_at = time.time()
                    return rule
                rule = self._persistent.get(fp)
                if rule and rule.operation == operation:
                    rule.hit_count += 1
                    rule.last_used_at = time.time()
                    # 命中也写回（方便下次start时看出冷热）
                    self._save_persistent()
                    return rule
        return None

    def add_session(self, command: str, operation: str = "exec",
                    level: str = "family") -> AllowRule:
        """加入 session 规则（本次会话有效）

        level:  "exact" / "family" / "head"
        """
        fp = {
            "exact": fingerprint_exact(command),
            "family": fingerprint_family(command) or fingerprint_head(command) or fingerprint_exact(command),
            "head": fingerprint_head(command) or fingerprint_exact(command),
        }.get(level, fingerprint_family(command) or fingerprint_exact(command))
        rule = AllowRule(
            fingerprint=fp, scope="session",
            operation=operation, sample_command=command[:200],
        )
        with self._lock:
            self._session[fp] = rule
        return rule

    def add_persistent(self, command: str, operation: str = "exec",
                       level: str = "family") -> AllowRule:
        """加入持久化规则（write data/allow_rules.json）"""
        fp = {
            "exact": fingerprint_exact(command),
            "family": fingerprint_family(command) or fingerprint_head(command) or fingerprint_exact(command),
            "head": fingerprint_head(command) or fingerprint_exact(command),
        }.get(level, fingerprint_family(command) or fingerprint_exact(command))
        rule = AllowRule(
            fingerprint=fp, scope="persistent",
            operation=operation, sample_command=command[:200],
        )
        with self._lock:
            self._persistent[fp] = rule
            self._save_persistent()
        return rule

    def remove(self, fingerprint: str) -> bool:
        with self._lock:
            s = self._session.pop(fingerprint, None)
            p = self._persistent.pop(fingerprint, None)
            if p is not None:
                self._save_persistent()
            return bool(s or p)

    def list_all(self) -> List[AllowRule]:
        with self._lock:
            return list(self._session.values()) + list(self._persistent.values())

    def clear_session(self) -> None:
        with self._lock:
            self._session.clear()

    def stats(self) -> Dict[str, int]:
        with self._lock:
            return {
                "session_rules": len(self._session),
                "persistent_rules": len(self._persistent),
                "total_hits": sum(r.hit_count for r in
                                  list(self._session.values()) + list(self._persistent.values())),
            }


# global单例
allow_rule_store = AllowRuleStore()
