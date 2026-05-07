"""
工具基类与结果类型

参考 OpenClaw 的 AgentTool + ToolInputError 设计模式，
实现工业级工具定义接口。

关键设计：
- ToolErrorCategory：结构化错误分类，LLM 可据此做差异化处理
- ToolInputError：参数验证异常，对应 HTTP 400
- ToolResult：工具执行结果的标准化封装，支持便利工厂方法
- BaseTool ABC：所有工具的基类，内置 ParamReader 参数验证
- to_api_schema()：生成 LLM function calling 兼容的 JSON Schema
- is_read_only()：标记只读工具可并发执行（参考 Claude Code 的分区执行）
"""

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# 错误体系
# ---------------------------------------------------------------------------

class ToolErrorCategory:
    """工具错误分类

    参考 OpenClaw 的 ToolInputError 层次，为工具错误提供结构化分类，
    使 LLM 和上层逻辑可按错误类型做差异化处理。
    """
    INPUT = "input"             # 参数错误 (HTTP 400)
    NETWORK = "network"         # 网络超时/连接失败
    AUTH = "auth"               # 权限不足 (HTTP 403)
    NOT_FOUND = "not_found"     # 资源不存在 (HTTP 404)
    RATE_LIMIT = "rate_limit"   # 限流 (HTTP 429)
    INTERNAL = "internal"       # 内部错误


class ToolInputError(Exception):
    """工具参数错误

    参考 OpenClaw 的 ToolInputError，用于参数验证失败时抛出。
    AgentLoop 会捕获此异常并转为 ToolResult.input_error()。

    Attributes:
        param: 出错的参数名
    """

    def __init__(self, message: str, param: str = ""):
        super().__init__(message)
        self.param = param


# ---------------------------------------------------------------------------
# 工具结果
# ---------------------------------------------------------------------------

@dataclass
class ToolResult:
    """工具执行结果

    统一封装工具执行的输出，支持文本、结构化数据和错误信息。
    """

    output: str = ""
    data: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    is_error: bool = False
    error_category: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        if self.is_error:
            cat = f" [{self.error_category}]" if self.error_category else ""
            return f"Error{cat}: {self.error}"
        if self.data:
            return json.dumps(self.data, ensure_ascii=False, indent=2)
        return self.output

    def to_message_content(self, max_chars: int = 0) -> str:
        """转为 LLM 消息内容格式

        Args:
            max_chars: 最大字符数，0=不限。超出时截断并附加提示。
        """
        if self.is_error:
            cat = f"[{self.error_category}] " if self.error_category else ""
            content = f"工具执行错误: {cat}{self.error}"
        elif self.data:
            content = json.dumps(self.data, ensure_ascii=False)
        else:
            content = self.output

        if max_chars > 0 and len(content) > max_chars:
            content = content[:max_chars] + f"\n...(结果已截断，共 {len(content)} 字符)"
        return content

    # ---- 便利工厂方法 ----

    @staticmethod
    def ok(output: str = "", data: Optional[Dict[str, Any]] = None, **meta) -> "ToolResult":
        """成功结果"""
        return ToolResult(output=output, data=data, metadata=meta)

    @staticmethod
    def input_error(message: str, param: str = "") -> "ToolResult":
        """参数错误 (HTTP 400)"""
        return ToolResult(
            error=message, is_error=True,
            error_category=ToolErrorCategory.INPUT,
            metadata={"param": param} if param else {},
        )

    @staticmethod
    def network_error(message: str) -> "ToolResult":
        """网络错误"""
        return ToolResult(error=message, is_error=True, error_category=ToolErrorCategory.NETWORK)

    @staticmethod
    def auth_error(message: str) -> "ToolResult":
        """权限错误 (HTTP 403)"""
        return ToolResult(error=message, is_error=True, error_category=ToolErrorCategory.AUTH)

    @staticmethod
    def not_found_error(message: str) -> "ToolResult":
        """资源不存在 (HTTP 404)"""
        return ToolResult(error=message, is_error=True, error_category=ToolErrorCategory.NOT_FOUND)

    @staticmethod
    def rate_limit_error(message: str) -> "ToolResult":
        """限流错误 (HTTP 429)"""
        return ToolResult(error=message, is_error=True, error_category=ToolErrorCategory.RATE_LIMIT)

    @staticmethod
    def internal_error(message: str) -> "ToolResult":
        """内部错误"""
        return ToolResult(error=message, is_error=True, error_category=ToolErrorCategory.INTERNAL)


# ---------------------------------------------------------------------------
# 工具基类
# ---------------------------------------------------------------------------

class BaseTool(ABC):
    """工具基类

    所有 LLM 可调用的工具必须继承此类。

    子类需要实现：
    - name: 工具唯一标识符
    - description: 工具功能描述（LLM 根据此描述决定何时调用）
    - input_schema: 输入参数的 JSON Schema
    - execute(): 异步执行方法

    可选覆盖：
    - is_read_only(): 只读工具标记（只读工具可并发执行）
    - is_concurrency_safe(): 并发安全标记
    - get_timeout(): 工具执行超时秒数
    - get_max_result_chars(): 返回给 LLM 的最大字符数
    - get_description(context): 动态描述
    - get_display_summary(): UI 显示摘要
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """工具唯一标识符"""
        pass

    @property
    def description(self) -> str:
        """工具功能描述，供 LLM 理解工具用途

        默认调用 get_description()，子类可覆盖 get_description() 实现动态描述。
        """
        return self.get_description()

    @property
    @abstractmethod
    def input_schema(self) -> Dict[str, Any]:
        """输入参数的 JSON Schema"""
        pass

    @abstractmethod
    async def execute(self, **kwargs) -> ToolResult:
        """执行工具

        Args:
            **kwargs: 与 input_schema 匹配的参数

        Returns:
            ToolResult 执行结果
        """
        pass

    # ---- 可选覆盖 ----

    def is_read_only(self) -> bool:
        """是否为只读工具

        只读工具不修改任何状态，可安全并发执行。
        """
        return True

    def is_concurrency_safe(self) -> bool:
        """是否并发安全"""
        return self.is_read_only()

    def requires_plan(self) -> bool:
        """是否需要先经过 PlanMode 审批才能调用

        写入性工具（write_file/edit_file/exec/crawl）应返回 True。
        Agent 在 plan 模式下调用此类工具会被 PlanGate 拦截，
        必须先调 exit_plan_mode 工具申请进入执行模式。
        """
        return False

    # ---- 并发分级（Phase N） ----
    # 子类可覆盖此属性标注工具的并发安全级别：
    #   "read_only"     — 纯读取（read_file/grep/glob），可完全并发
    #   "parallel_safe" — 无副作用调外部（search_paper/web_fetch/web_search），可并发
    #   "exclusive"     — 有副作用（write_file/edit_file/exec），必须串行
    # 未覆盖时由 concurrency.get_tool_concurrency_class 根据 is_read_only 推断
    concurrency_class: str = ""

    def get_timeout(self) -> float:
        """工具执行超时秒数，0=不限"""
        return 0

    def get_max_result_chars(self) -> int:
        """工具返回给 LLM 的最大字符数"""
        return 8000

    def get_description(self, context: Optional[Dict[str, Any]] = None) -> str:
        """动态描述，子类可覆盖以根据上下文调整

        Args:
            context: 运行时上下文（如已注册爬虫列表等）
        """
        # 默认实现：子类如果覆盖了 description property 则此处返回之
        # 由于 description property 调用本方法，不能再用 self.description 避免递归
        # 子类应直接覆盖本方法返回静态描述，或在 description property 中定义
        return ""

    def get_display_summary(self) -> str:
        """UI 显示的一行摘要"""
        desc = self.get_description()
        return desc.split("。")[0].split(".")[0][:60]

    # ---- ParamReader 参数验证工具 ----

    def _require_str(self, kwargs: Dict[str, Any], key: str, label: str = "") -> str:
        """必填字符串参数，空/缺失抛 ToolInputError

        Args:
            kwargs: 工具参数字典
            key: 参数名
            label: 错误提示中的参数标签

        Returns:
            去除首尾空白的字符串值
        """
        val = kwargs.get(key, "")
        if not val or (isinstance(val, str) and not val.strip()):
            raise ToolInputError(f"缺少必填参数: {label or key}", param=key)
        return val.strip() if isinstance(val, str) else str(val).strip()

    def _optional_str(self, kwargs: Dict[str, Any], key: str, default: str = "") -> str:
        """可选字符串参数"""
        val = kwargs.get(key, default)
        if isinstance(val, str) and val:
            return val.strip()
        return default

    def _optional_int(
        self,
        kwargs: Dict[str, Any],
        key: str,
        default: int = 0,
        min_val: Optional[int] = None,
        max_val: Optional[int] = None,
    ) -> int:
        """可选整数参数，支持范围约束"""
        val = kwargs.get(key, default)
        if not isinstance(val, int):
            try:
                val = int(val)
            except (ValueError, TypeError):
                return default
        if min_val is not None:
            val = max(val, min_val)
        if max_val is not None:
            val = min(val, max_val)
        return val

    # ---- Schema 生成 ----

    def to_api_schema(
        self,
        provider: str = "openai",
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """生成 LLM function calling 兼容的 API schema

        Args:
            provider: LLM 提供者 ("openai", "anthropic", "gemini")
            context: 运行时上下文，用于动态描述

        Returns:
            function calling 格式的字典
        """
        schema = {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.get_description(context),
                "parameters": self.input_schema,
            },
        }
        return normalize_tool_schema(schema, provider)


# ---------------------------------------------------------------------------
# Schema 归一化
# ---------------------------------------------------------------------------

def normalize_tool_schema(schema: Dict[str, Any], provider: str = "openai") -> Dict[str, Any]:
    """按 LLM 提供者归一化工具 schema

    不同 LLM 提供者对 JSON Schema 的支持不同，需要针对性处理：
    - Anthropic: 不支持 additionalProperties，需递归移除
    - OpenAI: 严格模式需 additionalProperties: false
    - Gemini: 不支持 $defs

    Args:
        schema: OpenAI function calling 格式的工具 schema
        provider: LLM 提供者标识

    Returns:
        归一化后的 schema
    """
    if provider in ("anthropic", "claude"):
        _strip_additional_properties(schema)
    elif provider in ("gemini",):
        _strip_defs(schema)
    return schema


def _strip_additional_properties(obj: Any) -> None:
    """递归移除 additionalProperties 字段（Anthropic 不支持）"""
    if isinstance(obj, dict):
        obj.pop("additionalProperties", None)
        for v in obj.values():
            _strip_additional_properties(v)
    elif isinstance(obj, list):
        for item in obj:
            _strip_additional_properties(item)


def _strip_defs(obj: Any) -> None:
    """递归移除 $defs 字段（Gemini 不支持）"""
    if isinstance(obj, dict):
        obj.pop("$defs", None)
        for v in obj.values():
            _strip_defs(v)
    elif isinstance(obj, list):
        for item in obj:
            _strip_defs(item)
