"""
InteractionBuffer — 高级交互缓冲

参考 hermes-agent 的 /queue / /steer / /btw 三种交互模式。

三种模式：
- queue:  排队消息（不打断当前 turn，等当前完成后自动作为新 prompt 发起 dispatch）
- steer:  工具调用之间注入 system 消息（指导 LLM 调整方向）
- btw:    旁支问题（当场 fork 一个独立 dispatch，不污染主 conversation 历史）

存储按 session_id 隔离。
"""

from __future__ import annotations

import asyncio
import contextvars
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class _SessionInteraction:
    queued_prompts: List[str] = field(default_factory=list)
    steer_messages: List[str] = field(default_factory=list)


# session_id -> _SessionInteraction
_BUFFER: Dict[str, _SessionInteraction] = {}


def _get(session_id: str) -> _SessionInteraction:
    if session_id not in _BUFFER:
        _BUFFER[session_id] = _SessionInteraction()
    return _BUFFER[session_id]


# ---- /queue ----

def push_queued(session_id: str, prompt: str) -> int:
    """把 prompt 加入队列；返回当前队列长度"""
    sb = _get(session_id)
    sb.queued_prompts.append(prompt)
    return len(sb.queued_prompts)


def pop_queued(session_id: str) -> Optional[str]:
    """取下一个排队 prompt"""
    sb = _get(session_id)
    if not sb.queued_prompts:
        return None
    return sb.queued_prompts.pop(0)


def peek_queued(session_id: str) -> List[str]:
    return list(_get(session_id).queued_prompts)


# ---- /steer ----

def push_steer(session_id: str, msg: str) -> int:
    sb = _get(session_id)
    sb.steer_messages.append(msg)
    return len(sb.steer_messages)


def consume_steer(session_id: str) -> List[str]:
    """取出所有 steer 消息并清空（在 AgentLoop 每 turn 间调用）"""
    sb = _get(session_id)
    out = list(sb.steer_messages)
    sb.steer_messages.clear()
    return out


def peek_steer(session_id: str) -> List[str]:
    return list(_get(session_id).steer_messages)


# ---- 清理 ----

def clear(session_id: str) -> None:
    _BUFFER.pop(session_id, None)
