"""
ServiceContainer — 应用级服务容器（DI 骨架）

Phase 2 引入这个容器作为后续单例迁移的目标，但不强制改动现有调用点。

## 为什么需要

当前代码有 15 个全局单例（`memory_manager`, `task_store`, `tool_registry`, ...），
分布在 30+ 个模块文件，约 316 处调用点。它们带来三个具体问题：

1. **测试隔离困难**：不同测试间的状态污染（task_store 残留 task / memory cache 不刷新）
   只能靠 monkeypatch 强行清理，无法干净重置
2. **多实例冲突**：SubAgent 期望"isolated memory_scope"但实际共享父 task_store
3. **多 Profile 切换**：用户想在同一进程里跑两个 ARH_HOME，目前必须重启

## 设计

`ServiceContainer` 是按需注册 + 显式获取的 IoC 容器：

```python
container = ServiceContainer()
container.register("task_store", lambda: TaskStore())
container.register("memory_manager", lambda: MemoryManager())

# 调用方按需取
ts = container.get("task_store")  # 单例（默认）
ts2 = container.get("task_store")  # 同一实例
assert ts is ts2

# 测试场景下完全替换
container.replace("task_store", FakeTaskStore())

# 清理整个容器（测试 teardown）
container.reset()
```

## 当前状态（Phase 2）

- ✅ 容器实现到位
- ✅ ARHApp 持有一个全局 container
- ⏸ 调用点尚未迁移（保持 `from x import singleton` 写法兼容）
- ⏸ 后续 Phase 可以按子系统逐步迁移调用点（先 task_store / tool_registry / provider_registry，
  再 memory / persona / conversation / skill / plugin / channel / process / subagent / checkpoint /
  allow_rule / context）

## 与全局单例的关系

容器**包装**而不是**替代**全局单例：
- `container.get("task_store")` 默认返回 `arh.runtime.task_store.task_store`（同一实例）
- 旧代码 `from arh.runtime.task_store import task_store` 仍然工作
- 测试或多实例场景，调用方主动从 container 取，能拿到隔离副本
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Dict, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


class ServiceContainer:
    """轻量级 IoC 容器。

    用法：
      register(name, factory): 登记一个服务工厂（lazy 构造）
      register_instance(name, obj): 直接登记一个已构造好的实例
      get(name): 获取（首次会调 factory；之后返回缓存）
      replace(name, obj): 测试用，强制换成给定实例
      reset(): 清空所有缓存（factory 保留）
      reset_all(): 清空缓存 + factory（彻底重置）
    """

    def __init__(self):
        self._factories: Dict[str, Callable[[], Any]] = {}
        self._instances: Dict[str, Any] = {}
        self._lock = threading.Lock()

    def register(self, name: str, factory: Callable[[], Any]) -> None:
        """注册一个 lazy factory；首次 get 时调用一次构造。"""
        with self._lock:
            self._factories[name] = factory
            # 替换 factory 时清掉旧实例，避免状态错位
            self._instances.pop(name, None)

    def register_instance(self, name: str, instance: Any) -> None:
        """注册一个已构造好的实例（适合包装现有全局单例）。"""
        with self._lock:
            self._instances[name] = instance
            # 同步设置一个返回该实例的 factory，便于 reset() 后还能 get
            self._factories[name] = lambda inst=instance: inst

    def get(self, name: str) -> Any:
        """获取服务实例。

        优先：缓存 → factory 构造 → 抛 KeyError
        """
        cached = self._instances.get(name)
        if cached is not None:
            return cached
        with self._lock:
            cached = self._instances.get(name)
            if cached is not None:
                return cached
            factory = self._factories.get(name)
            if factory is None:
                raise KeyError(
                    f"ServiceContainer: 服务 '{name}' 未注册。"
                    f"已注册：{sorted(self._factories.keys())}"
                )
            instance = factory()
            self._instances[name] = instance
            return instance

    def has(self, name: str) -> bool:
        """检查服务是否已注册（factory 或 instance）"""
        return name in self._factories or name in self._instances

    def replace(self, name: str, instance: Any) -> Any:
        """**测试用**：强制替换实例。返回旧实例（如有）。"""
        with self._lock:
            old = self._instances.get(name)
            self._instances[name] = instance
            return old

    def reset(self, name: Optional[str] = None) -> None:
        """清空缓存实例（factory 保留）。

        - name 不传：清掉全部
        - name 指定：仅清这一个

        下次 get 会重新调 factory 构造。
        """
        with self._lock:
            if name is None:
                self._instances.clear()
            else:
                self._instances.pop(name, None)

    def reset_all(self) -> None:
        """彻底重置：清缓存 + 清 factory（用于重新搭建容器）"""
        with self._lock:
            self._instances.clear()
            self._factories.clear()

    def list_services(self) -> Dict[str, str]:
        """列出已注册服务（调试用）。"""
        out: Dict[str, str] = {}
        for name in self._factories:
            status = "instantiated" if name in self._instances else "lazy"
            out[name] = status
        return out


# ---- 全局默认容器（ARHApp 启动时注册各 service） ----

_default_container = ServiceContainer()


def get_default_container() -> ServiceContainer:
    """获取进程级默认 ServiceContainer。

    当前 ARHApp 在 init() 中往这里登记现有的全局单例（包装而非替代），
    后续 Phase 的代码可以从此处取，而不是 from xxx import singleton。
    """
    return _default_container


def reset_default_container() -> None:
    """**仅供测试用**：清空默认容器（包括 factory）。"""
    _default_container.reset_all()


def register_default_singletons(container: ServiceContainer) -> None:
    """把现有的 15 个全局单例登记到 container。

    这个函数是"兼容期"工具：调用方可以选择从 container 取（推荐），
    也可以保持 `from x import singleton` 不变（向后兼容）。
    两条路径返回同一个对象。

    在 ARHApp.init() 中调用一次。
    """
    # 数据/会话
    from arh.data.conversation import conversation_manager
    from arh.data.cache import CacheManager  # 不直接登记实例，由 app.init 创建后 register_instance
    container.register_instance("conversation_manager", conversation_manager)

    # 交互
    from arh.interaction.memory import memory_manager
    from arh.interaction.persona import persona_manager
    from arh.interaction.context import context_manager
    container.register_instance("memory_manager", memory_manager)
    container.register_instance("persona_manager", persona_manager)
    container.register_instance("context_manager", context_manager)

    # Skill / Plugin
    from arh.skills.loader import skill_loader
    from arh.core.plugin import plugin_loader
    container.register_instance("skill_loader", skill_loader)
    container.register_instance("plugin_loader", plugin_loader)

    # Runtime 子系统
    from arh.runtime.task_store import task_store
    from arh.runtime.checkpoint import checkpoint_store
    from arh.runtime.process_manager import process_manager
    from arh.runtime.subagent import subagent_manager
    from arh.runtime.allow_rules import allow_rule_store
    container.register_instance("task_store", task_store)
    container.register_instance("checkpoint_store", checkpoint_store)
    container.register_instance("process_manager", process_manager)
    container.register_instance("subagent_manager", subagent_manager)
    container.register_instance("allow_rule_store", allow_rule_store)

    # 工具 / 提供商注册表
    from arh.tools.registry import tool_registry
    from arh.llm.registry import llm_registry
    from arh.llm.provider_registry import provider_registry
    container.register_instance("tool_registry", tool_registry)
    container.register_instance("llm_registry", llm_registry)
    container.register_instance("provider_registry", provider_registry)

    # 通道
    from arh.gateway.registry import channel_registry
    container.register_instance("channel_registry", channel_registry)

    logger.info(
        f"ServiceContainer: 已登记 {len(container._instances)} 个核心服务"
    )
