"""
ApprovalGate — 危险操作审批 + 审计log

参考 OpenClaw 's security/ask mode + Claude Code 's alwaysAllowRules：
- security_mode: 'deny' / 'allowlist' / 'full'
- ask_mode: 'off' / 'on-miss' / 'always'
- 3 选item审批：y (允许一次) / a (加入规则永久允许) / n (拒绝)
- 命中 allow_rules 'scommand自动通ed，not再打扰用户

危险commandmode（默认拦截）：
- rm -rf, rm -f /
- dd of=
- mkfs
- shutdown / reboot / halt
- :(){ :|:& };:  (fork bomb)
- chmod 777 /
- > /dev/sda
- git push --force / git reset --hard
- DROP TABLE / DELETE FROM ... (无 WHERE)
"""

import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Awaitable, Callable, List, Optional, Union

from arh.core.logger import get_logger

logger = get_logger(__name__)


class ApprovalDecision(str, Enum):
    """用户对审批request's决定"""
    DENY = "deny"                   # 本次拒绝
    ALLOW_ONCE = "allow_once"       # 仅本次允许
    ALLOW_ALWAYS = "allow_always"   # 加入规则，同classcommand后续免询问


# 默认白名单command前缀（safe-ish command）
# 注意：is_allowlisted 会先用 _meaningful_segment 拆 cd && 链路，
# 再用 _normalize_token 把 /path/.venv/bin/python → 'python'，
# 所以这里只column裸command前缀，not要写绝对path。
DEFAULT_ALLOWLIST = [
    # 只读 / file查看
    "ls", "cat", "head", "tail", "wc", "less", "more",
    "echo", "printf", "pwd", "whoami", "date", "uptime",
    "find", "locate", "which", "type", "file", "stat", "realpath",
    "tree",
    "diff", "comm", "sort", "uniq", "cut", "awk", "sed", "tr", "tee",
    # search
    "grep", "rg", "ag", "ack", "fzf",
    # git 只读
    "git status", "git log", "git diff", "git show", "git branch",
    "git remote", "git fetch", "git pull", "git stash list",
    "git config --get", "git config --list",
    # python / pytest / pip（开发常用，写权限受 fs_policy 单独控制）
    "python", "python3", "pip", "pip3",
    "python -m pytest", "python -m pip", "python -m unittest",
    "python -m mypy", "python -m black", "python -m ruff",
    "python -m flake8", "python -m pylint", "python -m isort",
    "python -m build", "python -m venv", "python -c",
    "pytest", "unittest", "mypy", "black", "ruff", "flake8", "isort",
    # node / npm / yarn 只读
    "node", "npm", "yarn", "pnpm", "npx",
    "npm test", "npm run", "npm ci", "npm install",
    "yarn test", "yarn run",
    # 构建 / 测试
    "make", "cmake", "go test", "go build", "go run", "go vet", "go fmt",
    "cargo test", "cargo build", "cargo run", "cargo check", "cargo clippy",
    "rustc",
    # system观测
    "ps", "top", "htop", "df", "du", "free", "lsof",
    "uname", "env", "id", "groups",
    # 网络只读（fs SSRF 已有保护）
    "curl", "wget",
    # compress / decompress
    "tar", "gzip", "gunzip", "zip", "unzip", "xz", "bzip2",
    # docker / k8s 只读
    "docker ps", "docker logs", "docker images", "docker inspect",
    "kubectl get", "kubectl describe", "kubectl logs",
    # cachedirectory清理（很常见's dev workflow 一部分）
    # 注：rm -rf __pycache__/.pytest_cache 等已被 _meaningful_segment skip，
    # 这里not需要单独column。但保留 mkdir -p 等辅助command。
    "mkdir -p", "mkdir",
    "touch",  # createNonefile
    # nvm / pyenv / pipenv / poetry / uv（包管理）
    "poetry run", "poetry install", "poetry lock",
    "pipenv run", "pipenv install",
    "uv run", "uv pip install", "uv pip",
    "conda run", "conda activate",
]

# 危险 pattern（无论 mode 都拒绝，除非 force_allow=true）
DANGEROUS_PATTERNS = [
    r"\brm\s+(-[rRfFdvi]+\s+)*(/|--no-preserve-root|/\*)",
    r"\bdd\s+.*\bof=\s*/dev/",
    r"\bmkfs(\.|\s)",
    r"\b(shutdown|reboot|halt|poweroff)\b",
    r":\(\)\s*\{\s*:\|:\&\s*\};\s*:",
    r"\bchmod\s+(-[Rr]+\s+)*777\s+/",
    r">\s*/dev/sd[a-z]",
    r"\bgit\s+push\s+(-+force|.*-+f\b)",
    r"\bgit\s+reset\s+--hard\b",
    r"\bgit\s+clean\s+-[a-z]*f",
    r"\bDROP\s+TABLE\b",
    r"\bDROP\s+DATABASE\b",
    r"\bDELETE\s+FROM\s+\w+\s*;",  # DELETE 无 WHERE
    r"\bTRUNCATE\s+TABLE\b",
]


@dataclass
class ApprovalRequest:
    """需要人工审批's操作"""
    operation: str        # "exec" / "file_write" / etc
    description: str      # 给人看'sdescription
    payload: dict = field(default_factory=dict)
    risk_level: str = "medium"   # low / medium / high
    # 告诉 UI 这次审批可以提供 "always" 选item（针对support指纹's operation）
    allow_always_supported: bool = True


# 审批回调sign：async (req: ApprovalRequest) → ApprovalDecision
# 为保持向后兼容，也允许return bool：True=ALLOW_ONCE, False=DENY
ApprovalCallbackReturn = Union[ApprovalDecision, bool]
ApprovalCallback = Callable[[ApprovalRequest], Awaitable[ApprovalCallbackReturn]]


@dataclass
class SecurityConfig:
    security_mode: str = "allowlist"   # deny / allowlist / full
    ask_mode: str = "on-miss"          # off / on-miss / always
    allowlist: List[str] = field(default_factory=lambda: list(DEFAULT_ALLOWLIST))
    audit_log_path: str = ""   # None → 用 ARH_HOME/data/audit.log

    def __post_init__(self):
        if not self.audit_log_path:
            try:
                from arh.core.paths import get_audit_log_path
                self.audit_log_path = str(get_audit_log_path())
            except Exception:
                self.audit_log_path = "data/audit.log"
        Path(self.audit_log_path).parent.mkdir(parents=True, exist_ok=True)


class ApprovalGate:
    """审批+审计入口"""

    def __init__(self, config: Optional[SecurityConfig] = None):
        self.config = config or SecurityConfig()
        self._callback: Optional[ApprovalCallback] = None

    def set_approval_callback(self, callback: ApprovalCallback) -> None:
        """注册审批回调（由集成方提供 UI）"""
        self._callback = callback

    # ---- 核心check ----

    def is_dangerous(self, command: str) -> Optional[str]:
        """determinecommandisnot危险，return匹配's pattern；None table示安全"""
        for pat in DANGEROUS_PATTERNS:
            if re.search(pat, command, re.IGNORECASE):
                return pat
        return None

    def is_allowlisted(self, command: str) -> bool:
        """commandisnot匹配 allowlist

        策略：
        1. 用 _meaningful_segment 把 'cd && X && Y' 拆出"Truecommand" Y
        2. 对Truecommand做path归一化（/path/.venv/bin/python → 'python'）
        3. with allowlist 前缀逐条比对（前缀匹配，需要None格边界）
        """
        from arh.runtime.allow_rules import _meaningful_segment, _normalize_token
        import shlex as _shlex

        seg = _meaningful_segment(command)
        try:
            toks = _shlex.split(seg)
        except ValueError:
            toks = seg.split()
        if not toks:
            return False
        # skip env VAR=val + sudo + path归一化
        i = 0
        while (i < len(toks)
               and "=" in toks[i]
               and not toks[i].startswith("-")
               and not toks[i].startswith("/")):
            i += 1
        if i < len(toks) and toks[i] == "sudo":
            i += 1
        if i >= len(toks):
            return False
        toks[i] = _normalize_token(toks[i])
        normalized = " ".join(toks[i:])

        for prefix in self.config.allowlist:
            if normalized == prefix or normalized.startswith(prefix + " "):
                return True
        return False

    async def check_exec(
        self,
        command: str,
        workdir: str = "",
        force_allow: bool = False,
        session_id: str = "",
    ) -> tuple[bool, str]:
        """check exec command

        流程 (reference Claude Code + OpenClaw）：
        1. 危险 pattern 拦截（无条件，除非 force_allow=True）
        2. PermissionMode.YOLO → 直接放row
        3. PermissionMode.PLAN → 直接拒绝（由call方转 LLM 友好error）
        4. 命中 AllowRuleStore 规则 → 直接放row
        5. DEFAULT allowlist mode & commandin allowlist 中 → 直接放row
        6. not则走 approval callback（3 选item）；用户选 ALLOW_ALWAYS 则write规则

        Returns:
            (allowed, reason)
        """
        # 1. 危险 pattern 拦截
        if not force_allow:
            dangerous = self.is_dangerous(command)
            if dangerous:
                self._audit("exec", command, workdir, "denied_dangerous", reason=dangerous)
                return False, f"Execution denied: command matches dangerous pattern '{dangerous}'. Manual intervention required if execution is necessary."

        # 2. PermissionMode YOLO → 放row
        try:
            from arh.runtime.permission_mode import get_state, PermissionMode
            if session_id:
                st = get_state(session_id)
                if st.mode == PermissionMode.YOLO:
                    self._audit("exec", command, workdir, "allowed_yolo_mode")
                    return True, "yolo mode"
                if st.mode == PermissionMode.PLAN:
                    self._audit("exec", command, workdir, "denied_plan_mode")
                    return False, (
                        "Currently in Plan mode. Please call exit_plan_mode(summary=...) "
                        "to submit execution plan and wait for user approval."
                    )
        except Exception:
            pass

        # 3. AllowRuleStore 命中（上一次按 'a' 允许ed同classcommand）
        try:
            from arh.runtime.allow_rules import allow_rule_store
            rule = allow_rule_store.find_match(command, operation="exec")
            if rule:
                self._audit(
                    "exec", command, workdir,
                    "allowed_by_rule",
                    rule_fp=rule.fingerprint,
                    rule_scope=rule.scope,
                )
                return True, f"Matched rule {rule.fingerprint} ({rule.scope})"
        except Exception:
            pass

        # 4. security_mode determine
        if self.config.security_mode == "full":
            self._audit("exec", command, workdir, "allowed_full")
            return True, "full mode"

        if self.config.security_mode == "deny":
            return await self._ask_or_deny(command, workdir, "deny mode")

        # allowlist mode
        if self.is_allowlisted(command):
            self._audit("exec", command, workdir, "allowed_allowlist")
            return True, "allowlist match"

        # notin allowlist
        if self.config.ask_mode == "off":
            self._audit("exec", command, workdir, "denied_no_allowlist")
            return False, "Command not in allowlist and ask_mode=off"

        # ask_mode in ('on-miss', 'always')
        return await self._ask_or_deny(command, workdir, "not in allowlist")

    async def _ask_or_deny(self, command: str, workdir: str, reason: str) -> tuple[bool, str]:
        """request审批（3 选item），无回调则拒绝"""
        if self._callback is None:
            self._audit("exec", command, workdir, "denied_no_callback", reason=reason)
            return False, f"Approval required but no callback registered ({reason}). Register via approval_gate.set_approval_callback() in integration layer."

        req = ApprovalRequest(
            operation="exec",
            description=f"executecommand：{command[:300]}",
            payload={"command": command, "workdir": workdir},
            risk_level="medium",
            allow_always_supported=True,
        )
        try:
            ret = await self._callback(req)
        except Exception as e:
            logger.error(f"[ApprovalGate] 审批回调failed: {e}", exc_info=True)
            self._audit("exec", command, workdir, "denied_callback_error", reason=str(e))
            return False, f"Approval callback exception: {e}"

        # 兼容老 callback return bool
        if isinstance(ret, bool):
            decision = ApprovalDecision.ALLOW_ONCE if ret else ApprovalDecision.DENY
        else:
            decision = ret

        if decision == ApprovalDecision.DENY:
            self._audit("exec", command, workdir, "denied_by_user")
            return False, "User denied execution"

        # ALLOW_ALWAYS：write持久化规则
        if decision == ApprovalDecision.ALLOW_ALWAYS:
            try:
                from arh.runtime.allow_rules import allow_rule_store
                rule = allow_rule_store.add_persistent(command, operation="exec", level="family")
                logger.info(f"[ApprovalGate] Added persistent rule: {rule.fingerprint} (cmd={command[:80]!r})")
                self._audit(
                    "exec", command, workdir,
                    "allowed_always",
                    rule_fp=rule.fingerprint,
                )
                return True, f"Allowed and added to rules {rule.fingerprint}"
            except Exception as e:
                logger.warning(f"[ApprovalGate] write规则failed: {e}")
                # 降级为 session 规则
                try:
                    from arh.runtime.allow_rules import allow_rule_store
                    allow_rule_store.add_session(command, operation="exec", level="family")
                except Exception:
                    pass
                self._audit("exec", command, workdir, "allowed_session_fallback")
                return True, "已允许（规则savefailed，降级为 session 级）"

        # ALLOW_ONCE
        self._audit("exec", command, workdir, "allowed_once")
        return True, "approved by user (once)"

    # ---- 审计log ----

    def _audit(self, operation: str, target: str, workdir: str, decision: str, **extra) -> None:
        """write审计log"""
        record = {
            "ts": time.time(),
            "iso": time.strftime("%Y-%m-%d %H:%M:%S"),
            "operation": operation,
            "target": target[:500],
            "workdir": workdir,
            "decision": decision,
            **extra,
        }
        try:
            with open(self.config.audit_log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.warning(f"[ApprovalGate] 审计logwritefailed: {e}")


# globalinstance
approval_gate = ApprovalGate()
