"""
AbortScope — 任务中止控制（参考 Claude Code AbortController 层级）

设计：
- 每次 dispatch 创建 root scope
- spawn_subagent 创建 child scope（父 abort 时级联取消子）
- 工具执行中周期性检查 is_aborted()
- Ctrl+C 触发当前 scope abort，不影响全局事件循环
"""

import asyncio
import contextvars
import weakref
from dataclasses import dataclass, field
from typing import List, Optional


class AbortScope:
    """中止作用域

    用法：
        scope = AbortScope(name="dispatch-123")
        try:
            # 执行逻辑
            while not scope.is_aborted():
                ...
        except asyncio.CancelledError:
            ...
    """

    def __init__(self, name: str = "", parent: Optional["AbortScope"] = None):
        self.name = name or "scope"
        self._aborted: bool = False
        self._reason: str = ""
        self._children: List[weakref.ref] = []
        self._event = asyncio.Event()  # 可供 wait_for_abort

        if parent is not None:
            # 向父注册自己（弱引用，避免循环）
            parent._children.append(weakref.ref(self))

    @property
    def is_aborted(self) -> bool:
        return self._aborted

    @property
    def reason(self) -> str:
        return self._reason

    def abort(self, reason: str = "aborted") -> None:
        """本 scope 及所有子 scope 一起中止"""
        if self._aborted:
            return
        self._aborted = True
        self._reason = reason
        self._event.set()
        # 级联子 scope
        for child_ref in self._children:
            child = child_ref()
            if child is not None:
                child.abort(reason=f"(parent aborted) {reason}")

    async def wait_for_abort(self, timeout: Optional[float] = None) -> bool:
        """等待被 abort（返回 True），timeout 返回 False"""
        try:
            if timeout is None:
                await self._event.wait()
            else:
                await asyncio.wait_for(self._event.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False

    def child(self, name: str = "") -> "AbortScope":
        """创建子 scope"""
        return AbortScope(name=name or f"{self.name}.child", parent=self)


# 当前 scope 的 contextvar
_current_scope: contextvars.ContextVar[Optional[AbortScope]] = \
    contextvars.ContextVar("arh_abort_scope", default=None)


def set_current_scope(scope: AbortScope):
    return _current_scope.set(scope)


def reset_current_scope(token) -> None:
    try:
        _current_scope.reset(token)
    except (ValueError, LookupError, TypeError, AttributeError):
        try:
            _current_scope.set(None)
        except Exception:
            pass


def get_current_scope() -> Optional[AbortScope]:
    return _current_scope.get()
