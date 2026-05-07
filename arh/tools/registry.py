"""
工具注册表

参考 OpenClaw 的 ToolRegistry + ToolPolicy 设计，
实现工具的注册、发现、策略管理和 API schema 生成。

关键设计：
- 统一注册：所有工具通过 register() 注册到全局注册表
- 自动发现：auto_discover() 用 pkgutil 扫描 arh/tools/ 目录
- API schema 生成：to_api_schemas() 支持 provider 归一化和 context 传递
- 工具策略：set_policy() 设置 allow/deny 列表
"""

import importlib
import pkgutil
from typing import Any, Dict, List, Optional, Set, Type

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolInputError, ToolResult

logger = get_logger(__name__)


class ToolRegistry:
    """工具注册表

    管理所有 LLM 可调用的工具，提供注册、发现、策略和 schema 生成。
    """

    def __init__(self):
        self._tools: Dict[str, BaseTool] = {}
        self._allowed_tools: Optional[List[str]] = None  # None=全部允许
        self._denied_tools: Set[str] = set()

    def register(self, tool: BaseTool) -> None:
        """注册工具实例"""
        self._tools[tool.name] = tool
        logger.debug(f"注册工具: {tool.name}")

    def register_class(self, tool_cls: Type[BaseTool]) -> None:
        """注册工具类（自动实例化）"""
        tool = tool_cls()
        self.register(tool)

    def unregister(self, name: str) -> None:
        """注销工具"""
        self._tools.pop(name, None)

    def get_tool(self, name: str) -> Optional[BaseTool]:
        """按名称获取工具实例"""
        return self._tools.get(name)

    def list_tools(self) -> List[str]:
        """列出所有已注册工具名称"""
        return list(self._tools.keys())

    def get_all_tools(self) -> Dict[str, BaseTool]:
        """获取所有工具实例"""
        return dict(self._tools)

    # ---- 策略管理 ----

    def set_policy(
        self,
        allowed: Optional[List[str]] = None,
        denied: Optional[List[str]] = None,
    ) -> None:
        """设置工具访问策略

        Args:
            allowed: 允许的工具列表，None=全部允许
            denied: 拒绝的工具列表
        """
        self._allowed_tools = allowed
        self._denied_tools = set(denied or [])
        logger.info(f"工具策略: allowed={allowed}, denied={denied}")

    def _filter_tools(self, tools_dict: Dict[str, BaseTool]) -> Dict[str, BaseTool]:
        """按策略过滤工具"""
        result = {}
        for name, tool in tools_dict.items():
            if name in self._denied_tools:
                continue
            if self._allowed_tools is not None and name not in self._allowed_tools:
                continue
            result[name] = tool
        return result

    # ---- Schema 生成 ----

    def to_api_schemas(
        self,
        tool_names: Optional[List[str]] = None,
        provider: str = "openai",
        context: Optional[Dict[str, Any]] = None,
    ) -> List[Dict]:
        """批量生成 LLM function calling 格式的工具 schema

        Args:
            tool_names: 指定工具名称列表，None 则生成所有工具的 schema
            provider: LLM 提供者标识，用于 schema 归一化
            context: 运行时上下文，用于动态描述

        Returns:
            function calling 格式列表
        """
        # 应用策略过滤
        filtered = self._filter_tools(self._tools)

        if tool_names is None:
            tools = list(filtered.values())
        else:
            tools = [filtered[n] for n in tool_names if n in filtered]

        return [t.to_api_schema(provider=provider, context=context) for t in tools]

    # ---- 工具执行 ----

    async def execute_tool(self, name: str, **kwargs) -> ToolResult:
        """执行指定工具

        Args:
            name: 工具名称
            **kwargs: 工具参数

        Returns:
            ToolResult 执行结果
        """
        # 策略检查
        if name in self._denied_tools:
            return ToolResult.auth_error(f"工具 '{name}' 被策略禁止")
        if self._allowed_tools is not None and name not in self._allowed_tools:
            return ToolResult.auth_error(f"工具 '{name}' 不在允许列表中")

        tool = self._tools.get(name)
        if not tool:
            return ToolResult.not_found_error(f"工具 '{name}' 未注册")
        try:
            return await tool.execute(**kwargs)
        except ToolInputError as e:
            return ToolResult.input_error(str(e), param=e.param)
        except Exception as e:
            logger.error(f"工具 {name} 执行失败: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))

    # ---- 自动发现 ----

    def auto_discover(self) -> None:
        """自动发现并注册 arh/tools/ 目录下的 BaseTool 子类

        使用 pkgutil 扫描 arh.tools 包下的所有模块，
        查找 BaseTool 的非抽象子类并自动注册。
        """
        try:
            import arh.tools as tools_pkg
            pkg_path = tools_pkg.__path__
        except (ImportError, AttributeError):
            logger.warning("无法导入 arh.tools 包，跳过自动发现")
            return

        for importer, module_name, is_pkg in pkgutil.iter_modules(pkg_path):
            # 跳过内部模块和包
            if module_name.startswith("_") or module_name == "base":
                continue
            # 跳过非工具模块
            if module_name in ("ssrf_guard",):
                continue

            try:
                module = importlib.import_module(f"arh.tools.{module_name}")
                for attr_name in dir(module):
                    attr = getattr(module, attr_name)
                    if (
                        isinstance(attr, type)
                        and issubclass(attr, BaseTool)
                        and attr is not BaseTool
                        and not getattr(attr, "__abstractmethods__", None)
                    ):
                        self.register_class(attr)
            except Exception as e:
                logger.debug(f"工具发现跳过 {module_name}: {e}")


# 全局工具注册表
tool_registry = ToolRegistry()
