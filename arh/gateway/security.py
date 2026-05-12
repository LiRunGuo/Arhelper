"""
安全守卫 — 白名单/黑名单/DM 配对/频率限制

参考 OpenClaw 's SecurityPolicy 设计，
in Gateway 层统一做安全check，让后续 Agent Runtime receiveto's都is已鉴权'srequest。

职责：
- check(): 一次综合check，return SecurityDecision
- support DM/群组白名单
- support按 unified_msg_origin 's频率限制
"""

import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from arh.core.logger import get_logger
from arh.gateway.base import UnifiedMessage

logger = get_logger(__name__)


@dataclass
class SecurityDecision:
    """安全check决策"""
    allowed: bool = True
    reason: str = ""                   # 若 allowed=False，给出原因
    reply_on_deny: Optional[str] = None  # 若需要return给用户's文字，填此field


class SecurityGuard:
    """安全守卫

    统一管理：
    - 认证（none/token/password mode）
    - 白名单（user_id、group_id）
    - 黑名单
    - 频率限制（滑动窗口）
    """

    def __init__(
        self,
        dm_whitelist: Optional[List[str]] = None,
        group_whitelist: Optional[List[str]] = None,
        blacklist: Optional[List[str]] = None,
        rate_limit_per_min: int = 30,
        auth_mode: str = "none",
        auth_token: str = "",
        auth_password: str = "",
    ):
        # None白名单 = 所有人允许（开发/个人场景）
        self._dm_whitelist: Set[str] = set(dm_whitelist or [])
        self._group_whitelist: Set[str] = set(group_whitelist or [])
        self._blacklist: Set[str] = set(blacklist or [])
        self._rate_limit = rate_limit_per_min
        self._window_seconds = 60
        self._request_times: Dict[str, List[float]] = {}

        # 认证config
        self._auth_mode = auth_mode  # "none" / "token" / "password"
        self._auth_token = auth_token
        self._auth_password = auth_password

    def check(self, message: UnifiedMessage) -> SecurityDecision:
        """综合安全check

        Args:
            message: 统一消息

        Returns:
            SecurityDecision
        """
        # 0. 认证check（token/password mode）
        if self._auth_mode == "token":
            msg_token = getattr(message, "auth_token", "") or ""
            if not msg_token or msg_token != self._auth_token:
                logger.warning(f"Token 认证failed: {message.user_id}")
                return SecurityDecision(
                    allowed=False,
                    reason="auth_token_invalid",
                    reply_on_deny="认证failed：Token 无效。",
                )
        elif self._auth_mode == "password":
            msg_password = getattr(message, "auth_password", "") or ""
            if not msg_password or msg_password != self._auth_password:
                logger.warning(f"password认证failed: {message.user_id}")
                return SecurityDecision(
                    allowed=False,
                    reason="auth_password_invalid",
                    reply_on_deny="认证failed：passworderror。",
                )

        # 1. 黑名单
        if message.user_id in self._blacklist:
            logger.warning(f"黑名单拒绝: {message.user_id}")
            return SecurityDecision(allowed=False, reason="blacklisted")

        # 2. 白名单
        if message.is_group:
            if self._group_whitelist and message.chat_id not in self._group_whitelist:
                logger.info(f"群组notin白名单: {message.chat_id}")
                return SecurityDecision(allowed=False, reason="group_not_whitelisted")
        else:
            if self._dm_whitelist and message.user_id not in self._dm_whitelist:
                logger.info(f"用户notin DM 白名单: {message.user_id}")
                return SecurityDecision(allowed=False, reason="user_not_whitelisted")

        # 3. 频率限制
        if self._rate_limit > 0:
            user_key = message.unified_msg_origin
            now = time.time()
            times = self._request_times.setdefault(user_key, [])
            # 清理ed期
            times[:] = [t for t in times if now - t < self._window_seconds]
            if len(times) >= self._rate_limit:
                logger.warning(f"频率限制: {user_key}")
                return SecurityDecision(
                    allowed=False,
                    reason="rate_limited",
                    reply_on_deny="requested于频繁，请稍后再试。",
                )
            times.append(now)

        return SecurityDecision(allowed=True)
