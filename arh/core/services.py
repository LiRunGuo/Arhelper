"""
ServiceContainer — 应用级服务容器（DI 骨架）

Phase 2 引入这个容器作为后续单例迁移's目标，但not强制改动现有call点。

## 为什么需要

when前代码有 15 个global单例（`memory_manager`, `task_store`, `tool_registry`, ...），
分布in 30+ 个modulefile，约 316 处call点。它们带来三个具体问题：

1. **测试隔离困难**：not同测试间'sstatus污染（task_store 残留 task / memory cache not刷新）
   只能靠 monkeypatch 强row清理，无法干净重置
2. **多instance冲突**：SubAgent 期望"isolated memory_scope"但实际shared父 task_store
3. **多 Profile 切换**：用户想in同一process里跑两个 ARH_HOME，目前required重启

## 设计

`ServiceContainer` is按需注册 + 显式get's IoC 容器：

```python
container = ServiceContainer()
container.register("task_store", lambda: TaskStore())
container.register("memory_manager", lambda: MemoryManager())

# call方按需取
ts = container.get("task_store")  # 单例（默认）
ts2 = container.get("task_store")  # 同一instance
assert ts is ts2

# 测试场景下完全替换
container.replace("task_store", FakeTaskStore())

# 清理整个容器（测试 teardown）
container.reset()
```

## when前status（Phase 2）

- ✅ 容器实现to位
- ✅ ARHApp 持有一个global container
- ⏸ call点尚未迁移（保持 `from x import singleton` 写法兼容）
- ⏸ 后续 Phase 可以按子system逐步迁移call点（先 task_store / tool_registry / provider_registry，
  再 memory / persona / conversation / skill / plugin / channel / process / subagent / checkpoint /
  allow_rule / context）

## withglobal单例's关系

容器**包装**而notis**替代**global单例：
- `container.get("task_store")` 默认return `arh.runtime.task_store.task_store`（同一instance）
- 旧代码 `from arh.runtime.task_store import task_store` 仍然工作
- 测试or多instance场景，call方主动from container 取，能拿to隔离副本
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
      register_instance(name, obj): 直接登记一个已构造好'sinstance
      get(name): get（首次会调 factory；之后returncache）
      replace(name, obj): 测试用，强制换成给定instance
      reset(): 清None所有cache（factory 保留）
      reset_all(): 清Nonecache + factory（彻底重置）
    """

    def __init__(self):
        self._factories: Dict[str, Callable[[], Any]] = {}
        self._instances: Dict[str, Any] = {}
        self._lock = threading.Lock()

    def register(self, name: str, factory: Callable[[], Any]) -> None:
        """注册一个 lazy factory；首次 get 时call一次构造。"""
        with self._lock:
            self._factories[name] = factory
            # 替换 factory 时清掉旧instance，避免status错位
            self._instances.pop(name, None)

    def register_instance(self, name: str, instance: Any) -> None:
        """注册一个已构造好'sinstance（适合包装现有global单例）。"""
        with self._lock:
            self._instances[name] = instance
            # syncset一个return该instance's factory，便于 reset() 后还能 get
            self._factories[name] = lambda inst=instance: inst

    def get(self, name: str) -> Any:
        """get服务instance。

        优先：cache → factory 构造 → 抛 KeyError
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
        """check服务isnot已注册（factory or instance）"""
        return name in self._factories or name in self._instances

    def replace(self, name: str, instance: Any) -> Any:
        """**测试用**：强制替换instance。return旧instance（如有）。"""
        with self._lock:
            old = self._instances.get(name)
            self._instances[name] = instance
            return old

    def reset(self, name: Optional[str] = None) -> None:
        """清Nonecacheinstance（factory 保留）。

        - name not传：清掉全部
        - name 指定：仅清这一个

        下次 get 会重新调 factory 构造。
        """
        with self._lock:
            if name is None:
                self._instances.clear()
            else:
                self._instances.pop(name, None)

    def reset_all(self) -> None:
        """彻底重置：清cache + 清 factory（用于重新搭建容器）"""
        with self._lock:
            self._instances.clear()
            self._factories.clear()

    def list_services(self) -> Dict[str, str]:
        """column出已注册服务（debug用）。"""
        out: Dict[str, str] = {}
        for name in self._factories:
            status = "instantiated" if name in self._instances else "lazy"
            out[name] = status
        return out


# ---- global默认容器（ARHApp start时注册各 service） ----

_default_container = ServiceContainer()


def get_default_container() -> ServiceContainer:
    """getprocess级默认 ServiceContainer。

    when前 ARHApp in init() 中往这里登记现有'sglobal单例（包装而非替代），
    后续 Phase 's代码可以from此处取，而notis from xxx import singleton。
    """
    return _default_container


def reset_default_container() -> None:
    """**仅供测试用**：清None默认容器（包括 factory）。"""
    _default_container.reset_all()


def register_default_singletons(container: ServiceContainer) -> None:
    """把现有's 15 个global单例登记to container。

    这个functionis"兼容期"tool：call方可以选择from container 取（推荐），
    也可以保持 `from x import singleton` not变（向后兼容）。
    两条pathreturn同一个object。

    in ARHApp.init() 中call一次。
    """
    # 数据/会话
    from arh.data.conversation import conversation_manager
    from arh.data.cache import CacheManager  # not直接登记instance，由 app.init create后 register_instance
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

    # Runtime 子system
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

    # tool / 提供商注册table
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
