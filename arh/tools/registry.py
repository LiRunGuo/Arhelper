"""
tool注册table

参考 OpenClaw 's ToolRegistry + ToolPolicy 设计，
实现tool's注册、发现、策略管理and API schema generate。

关key设计：
- 统一注册：所有tool通ed register() 注册toglobal注册table
- 自动发现：auto_discover() 用 pkgutil 扫描 arh/tools/ directory
- API schema generate：to_api_schemas() support provider 归一化and context 传递
- tool策略：set_policy() set allow/deny columntable
"""

import importlib
import pkgutil
from typing import Any, Dict, List, Optional, Set, Type

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolInputError, ToolResult

logger = get_logger(__name__)


class ToolRegistry:
    """tool注册table

    管理所有 LLM 可call'stool，提供注册、发现、策略and schema generate。
    """

    def __init__(self):
        self._tools: Dict[str, BaseTool] = {}
        self._allowed_tools: Optional[List[str]] = None  # None=全部允许
        self._denied_tools: Set[str] = set()

    def register(self, tool: BaseTool) -> None:
        """注册toolinstance"""
        self._tools[tool.name] = tool
        logger.debug(f"注册tool: {tool.name}")

    def register_class(self, tool_cls: Type[BaseTool]) -> None:
        """注册toolclass（自动instance化）"""
        tool = tool_cls()
        self.register(tool)

    def unregister(self, name: str) -> None:
        """注销tool"""
        self._tools.pop(name, None)

    def get_tool(self, name: str) -> Optional[BaseTool]:
        """按namegettoolinstance"""
        return self._tools.get(name)

    def list_tools(self) -> List[str]:
        """column出所有已注册toolname"""
        return list(self._tools.keys())

    def get_all_tools(self) -> Dict[str, BaseTool]:
        """get所有toolinstance"""
        return dict(self._tools)

    # ---- 策略管理 ----

    def set_policy(
        self,
        allowed: Optional[List[str]] = None,
        denied: Optional[List[str]] = None,
    ) -> None:
        """settool访问策略

        Args:
            allowed: 允许'stoolcolumntable，None=全部允许
            denied: 拒绝'stoolcolumntable
        """
        self._allowed_tools = allowed
        self._denied_tools = set(denied or [])
        logger.info(f"tool策略: allowed={allowed}, denied={denied}")

    def _filter_tools(self, tools_dict: Dict[str, BaseTool]) -> Dict[str, BaseTool]:
        """按策略filtertool"""
        result = {}
        for name, tool in tools_dict.items():
            if name in self._denied_tools:
                continue
            if self._allowed_tools is not None and name not in self._allowed_tools:
                continue
            result[name] = tool
        return result

    # ---- Schema generate ----

    def to_api_schemas(
        self,
        tool_names: Optional[List[str]] = None,
        provider: str = "openai",
        context: Optional[Dict[str, Any]] = None,
    ) -> List[Dict]:
        """批量generate LLM function calling format'stool schema

        Args:
            tool_names: 指定toolnamecolumntable，None 则generate所有tool's schema
            provider: LLM 提供者标识，用于 schema 归一化
            context: run时上下文，用于dynamicdescription

        Returns:
            function calling formatcolumntable
        """
        # 应用策略filter
        filtered = self._filter_tools(self._tools)

        if tool_names is None:
            tools = list(filtered.values())
        else:
            tools = [filtered[n] for n in tool_names if n in filtered]

        return [t.to_api_schema(provider=provider, context=context) for t in tools]

    # ---- toolexecute ----

    async def execute_tool(self, name: str, **kwargs) -> ToolResult:
        """execute指定tool

        Args:
            name: toolname
            **kwargs: toolparameter

        Returns:
            ToolResult execute结果
        """
        # 策略check
        if name in self._denied_tools:
            return ToolResult.auth_error(f"tool '{name}' 被策略禁止")
        if self._allowed_tools is not None and name not in self._allowed_tools:
            return ToolResult.auth_error(f"tool '{name}' notin允许columntable中")

        tool = self._tools.get(name)
        if not tool:
            return ToolResult.not_found_error(f"tool '{name}' 未注册")
        try:
            return await tool.execute(**kwargs)
        except ToolInputError as e:
            return ToolResult.input_error(str(e), param=e.param)
        except Exception as e:
            logger.error(f"tool {name} executefailed: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))

    # ---- 自动发现 ----

    def auto_discover(self) -> None:
        """自动发现并注册 arh/tools/ directory下's BaseTool 子class

        使用 pkgutil 扫描 arh.tools 包下's所有module，
        find BaseTool 's非抽象子class并自动注册。
        """
        try:
            import arh.tools as tools_pkg
            pkg_path = tools_pkg.__path__
        except (ImportError, AttributeError):
            logger.warning("无法导入 arh.tools 包，skip自动发现")
            return

        for importer, module_name, is_pkg in pkgutil.iter_modules(pkg_path):
            # skip内部moduleand包
            if module_name.startswith("_") or module_name == "base":
                continue
            # skip非toolmodule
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
                logger.debug(f"tool发现skip {module_name}: {e}")


# globaltool注册table
tool_registry = ToolRegistry()
