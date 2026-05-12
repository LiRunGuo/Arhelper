"""
LLM error分class器

参考 OpenClaw provider-error-patterns.ts、OpenHarness api/client.py 's多层分class：

分class策略（优先级由高to低）：
1. exceptionclass型：PermissionError → AUTH；MalformedResponseError → MALFORMED
2. HTTP status码：401/403 → AUTH；429 → RATE_LIMIT；500/502/503 → SERVER_ERROR
3. 上下文溢出：各家not同措辞's关key词
4. timeout/connect：timeout/connection/disconnect
5. 模型not存in：model_not_found
6. 其他：UNKNOWN（默认视作not可retry）

每class有isolated'sretry策略：
- RATE_LIMIT: retry 3 次，长退避 (5s → 15s → 45s)
- SERVER_ERROR: retry 3 次，中等退避
- NETWORK: retry 2 次，短退避 + jitter
- MALFORMED: retry 2 次，短退避
- CONTEXT_OVERFLOW: notretry（需要 compact）
- AUTH: notretry（抛 PermissionError）
- MODEL_NOT_FOUND: notretry
- UNKNOWN: notretry（保守）
"""

import random
import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional


class ErrorKind(str, Enum):
    AUTH = "auth"                       # 401/403
    RATE_LIMIT = "rate_limit"           # 429
    SERVER_ERROR = "server_error"       # 500/502/503
    NETWORK = "network"                 # timeout/connect
    MALFORMED = "malformed"             # response结构exception
    CONTEXT_OVERFLOW = "context_overflow"  # 上下文超长
    MODEL_NOT_FOUND = "model_not_found"
    OVERLOADED = "overloaded"           # ed载
    UNKNOWN = "unknown"


@dataclass
class RetryPolicy:
    """各errorclass型'sretry策略"""
    max_retries: int = 0
    base_delay: float = 1.0
    max_delay: float = 30.0
    use_jitter: bool = True

    @staticmethod
    def default_policies() -> dict:
        return {
            ErrorKind.RATE_LIMIT: RetryPolicy(max_retries=3, base_delay=5.0, max_delay=60.0),
            ErrorKind.OVERLOADED: RetryPolicy(max_retries=3, base_delay=3.0, max_delay=45.0),
            ErrorKind.SERVER_ERROR: RetryPolicy(max_retries=3, base_delay=2.0, max_delay=30.0),
            ErrorKind.NETWORK: RetryPolicy(max_retries=2, base_delay=1.5, max_delay=15.0),
            ErrorKind.MALFORMED: RetryPolicy(max_retries=2, base_delay=1.0, max_delay=10.0),
            # not可retry
            ErrorKind.AUTH: RetryPolicy(max_retries=0),
            ErrorKind.CONTEXT_OVERFLOW: RetryPolicy(max_retries=0),
            ErrorKind.MODEL_NOT_FOUND: RetryPolicy(max_retries=0),
            ErrorKind.UNKNOWN: RetryPolicy(max_retries=0),
        }


# ---- errormode库 (reference OpenClaw provider-error-patterns.ts） ----

_AUTH_PATTERNS = [
    r"\b401\b",
    r"\b403\b",
    r"\bauthentication\b",
    r"\binvalid[\s_-]?api[\s_-]?key\b",
    r"\binvalid[\s_-]?token\b",
    r"\bunauthorized\b",
]

_RATE_LIMIT_PATTERNS = [
    r"\b429\b",
    r"\brate[\s_-]?limit\b",
    r"\bthrottl",
    r"\btoo many requests\b",
    r"\bquota exceeded\b",
]

_OVERLOADED_PATTERNS = [
    r"\b503\b",
    r"\boverload",
    r"\bcapacity\b",
    r"\bmodelnotreadyexception\b",
]

_SERVER_ERROR_PATTERNS = [
    r"\b500\b",
    r"\b502\b",
    r"\binternal server error\b",
    r"\bbad gateway\b",
]

_NETWORK_PATTERNS = [
    r"\btimeout\b",
    r"\btimed out\b",
    r"\bconnection\b",
    r"\bconnect",
    r"\bdisconnect",
    r"\bnetwork\b",
    r"\bdns\b",
    r"\bssl\b",
    r"\bread.?timeout\b",
]

_MALFORMED_PATTERNS = [
    r"\bnonetype.*subscriptable\b",
    r"choices.?(为None|缺失|empty|missing|null)",
    r"\b无效response\b",
    r"\binvalid response\b",
    r"\bmalformed\b",
    r"\bunexpected response\b",
    r"return\s?none",
]

_CONTEXT_OVERFLOW_PATTERNS = [
    r"\bcontext[\s_-]?length.*exceed",
    r"\binput.*exceeds? (?:the )?max",
    r"\bcontext window\b",
    r"\bmax[\s_-]?tokens? exceeded\b",
    r"\btotal tokens? (?:exceeds?|greater than)\b",
    r"\btoken limit\b",
]

_MODEL_NOT_FOUND_PATTERNS = [
    r"\bmodel not found\b",
    r"\bmodel[\s_-]?is[\s_-]?deactivated\b",
    r"\bno such model\b",
    r"\b404\b.*model",
]


def _match_any(text: str, patterns: list) -> bool:
    for pat in patterns:
        if re.search(pat, text, re.IGNORECASE):
            return True
    return False


def classify_error(error: Exception) -> ErrorKind:
    """分classerror

    Args:
        error: exceptionobject

    Returns:
        ErrorKind 枚举
    """
    # 1. exceptionclass型优先
    if isinstance(error, PermissionError):
        return ErrorKind.AUTH

    # MalformedResponseError is我们自己'sclass型
    try:
        from arh.llm.response_validator import MalformedResponseError
        if isinstance(error, MalformedResponseError):
            return ErrorKind.MALFORMED
    except ImportError:
        pass

    error_str = str(error)
    error_type = type(error).__name__

    # 2. 按mode库匹配（注意先后顺序 — 优先级高's先determine）
    if _match_any(error_str, _AUTH_PATTERNS):
        return ErrorKind.AUTH
    if _match_any(error_str, _MODEL_NOT_FOUND_PATTERNS):
        return ErrorKind.MODEL_NOT_FOUND
    if _match_any(error_str, _CONTEXT_OVERFLOW_PATTERNS):
        return ErrorKind.CONTEXT_OVERFLOW
    if _match_any(error_str, _RATE_LIMIT_PATTERNS):
        return ErrorKind.RATE_LIMIT
    if _match_any(error_str, _OVERLOADED_PATTERNS):
        return ErrorKind.OVERLOADED
    if _match_any(error_str, _MALFORMED_PATTERNS):
        return ErrorKind.MALFORMED
    if _match_any(error_str, _SERVER_ERROR_PATTERNS):
        return ErrorKind.SERVER_ERROR
    if _match_any(error_str, _NETWORK_PATTERNS):
        return ErrorKind.NETWORK
    # exceptionclass型本身包含 timeout/connect
    if any(kw in error_type.lower() for kw in ("timeout", "connect", "network")):
        return ErrorKind.NETWORK

    return ErrorKind.UNKNOWN


def is_retryable(kind: ErrorKind) -> bool:
    """某种errorclass型isnot可retry"""
    policies = RetryPolicy.default_policies()
    policy = policies.get(kind, RetryPolicy(max_retries=0))
    return policy.max_retries > 0


def get_retry_delay(
    kind: ErrorKind,
    attempt: int,
    retry_after_seconds: Optional[float] = None,
) -> float:
    """calculateretry延迟（指数退避 + jitter + Retry-After）

    Args:
        kind: errorclass型
        attempt: 第几次retry（from 0 start）
        retry_after_seconds: 上游 HTTP response's Retry-After header value

    Returns:
        延迟秒数
    """
    policies = RetryPolicy.default_policies()
    policy = policies.get(kind, RetryPolicy(max_retries=0))

    # 优先遵循 Retry-After
    if retry_after_seconds is not None and retry_after_seconds > 0:
        return min(retry_after_seconds, policy.max_delay)

    # 指数退避：base_delay * 2^attempt
    delay = min(policy.base_delay * (2 ** attempt), policy.max_delay)

    # Jitter: 加 0~25% random抖动
    if policy.use_jitter:
        delay += random.uniform(0, delay * 0.25)

    return delay


def extract_retry_after(error: Exception) -> Optional[float]:
    """fromexception中提取 Retry-After（秒）

    openai.APIStatusError 通常有 .response.headers
    """
    try:
        # openai SDK APIStatusError
        resp = getattr(error, "response", None)
        if resp is not None:
            headers = getattr(resp, "headers", None)
            if headers and hasattr(headers, "get"):
                retry_after = headers.get("retry-after") or headers.get("Retry-After")
                if retry_after:
                    try:
                        return float(retry_after)
                    except (ValueError, TypeError):
                        pass
    except Exception:
        pass
    return None
