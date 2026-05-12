"""Tool base classes and result types

References OpenClaw's AgentTool + ToolInputError design pattern,
implements industrial-grade tool definition interface.

Key design:
- ToolErrorCategory: structured error classification, enabling LLM to handle errors differently
- ToolInputError: parameter validation exception, corresponds to HTTP 400
- ToolResult: standardized wrapper for tool execution results, with convenience factory methods
- BaseTool ABC: base class for all tools, built-in ParamReader parameter validation
- to_api_schema(): generates LLM function calling compatible JSON Schema
- is_read_only(): marks read-only tools for concurrent execution (referencing Claude Code's partitioned execution)
"""

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# Error hierarchy
# ---------------------------------------------------------------------------

class ToolErrorCategory:
    """Tool error categories

    References OpenClaw's ToolInputError hierarchy, provides structured classification for tool errors,
    enabling LLM and upper-layer logic to handle errors differently by type.
    """
    INPUT = "input"             # Parameter error (HTTP 400)
    NETWORK = "network"         # Network timeout/connection failure
    AUTH = "auth"               # Permission denied (HTTP 403)
    NOT_FOUND = "not_found"     # Resource not found (HTTP 404)
    RATE_LIMIT = "rate_limit"   # Rate limited (HTTP 429)
    INTERNAL = "internal"       # Internal error


class ToolInputError(Exception):
    """Tool parameter error

    References OpenClaw's ToolInputError, raised for parameter validation failures.
    AgentLoop will catch this exception and convert to ToolResult.input_error().

    Attributes:
        param: The name of the parameter that caused the error
    """

    def __init__(self, message: str, param: str = ""):
        super().__init__(message)
        self.param = param


# ---------------------------------------------------------------------------
# Tool Results
# ---------------------------------------------------------------------------

@dataclass
class ToolResult:
    """Tool execution result

    Unified wrapper for tool execution output, supporting text, structured data, and error information.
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
        """Convert to LLM message content format

        Args:
            max_chars: Maximum characters, 0=unlimited. Truncated with appended hint when exceeded.
        """
        if self.is_error:
            cat = f"[{self.error_category}] " if self.error_category else ""
            content = f"Tool execution error: {cat}{self.error}"
        elif self.data:
            content = json.dumps(self.data, ensure_ascii=False)
        else:
            content = self.output

        if max_chars > 0 and len(content) > max_chars:
            content = content[:max_chars] + f"\n...(result truncated, total {len(content)} chars)"
        return content

    # ---- Convenience factory methods ----

    @staticmethod
    def ok(output: str = "", data: Optional[Dict[str, Any]] = None, **meta) -> "ToolResult":
        """Successful result"""
        return ToolResult(output=output, data=data, metadata=meta)

    @staticmethod
    def input_error(message: str, param: str = "") -> "ToolResult":
        """Parameter error (HTTP 400)"""
        return ToolResult(
            error=message, is_error=True,
            error_category=ToolErrorCategory.INPUT,
            metadata={"param": param} if param else {},
        )

    @staticmethod
    def network_error(message: str) -> "ToolResult":
        """Network error"""
        return ToolResult(error=message, is_error=True, error_category=ToolErrorCategory.NETWORK)

    @staticmethod
    def auth_error(message: str) -> "ToolResult":
        """Permission error (HTTP 403)"""
        return ToolResult(error=message, is_error=True, error_category=ToolErrorCategory.AUTH)

    @staticmethod
    def not_found_error(message: str) -> "ToolResult":
        """Resource not found (HTTP 404)"""
        return ToolResult(error=message, is_error=True, error_category=ToolErrorCategory.NOT_FOUND)

    @staticmethod
    def rate_limit_error(message: str) -> "ToolResult":
        """Rate limit error (HTTP 429)"""
        return ToolResult(error=message, is_error=True, error_category=ToolErrorCategory.RATE_LIMIT)

    @staticmethod
    def internal_error(message: str) -> "ToolResult":
        """Internal error"""
        return ToolResult(error=message, is_error=True, error_category=ToolErrorCategory.INTERNAL)


# ---------------------------------------------------------------------------
# Tool Base Class
# ---------------------------------------------------------------------------

class BaseTool(ABC):
    """Tool Base Class

    All LLM-callable tools must inherit from this class.

    Subclasses must implement:
    - name: Tool unique identifier
    - description: Tool function description (LLM decides when to call based on this)
    - input_schema: JSON Schema for input parameters
    - execute(): Async execution method

    Optional overrides:
    - is_read_only(): Read-only tool flag (read-only tools can execute concurrently)
    - is_concurrency_safe(): Concurrency safety flag
    - get_timeout(): Tool execution timeout in seconds
    - get_max_result_chars(): Max characters returned to LLM
    - get_description(context): Dynamic description
    - get_display_summary(): UI display summary
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Tool unique identifier"""
        pass

    @property
    def description(self) -> str:
        """Tool function description for LLM to understand tool purpose

        Default calls get_description(), subclasses can override get_description() for dynamic descriptions.
        """
        return self.get_description()

    @property
    @abstractmethod
    def input_schema(self) -> Dict[str, Any]:
        """Input parameters JSON Schema"""
        pass

    @abstractmethod
    async def execute(self, **kwargs) -> ToolResult:
        """Execute tool

        Args:
            **kwargs: Parameters matching input_schema

        Returns:
            ToolResult execution result
        """
        pass

    # ---- optional覆盖 ----

    def is_read_only(self) -> bool:
        """Whether this tool is read-only (does not modify any state)

        Read-only tools can safely execute concurrently.
        Default is False (safe default - tools must explicitly opt-in to read-only).
        """
        return False

    def is_concurrency_safe(self) -> bool:
        """isnotconcurrent安全"""
        return self.is_read_only()

    def requires_plan(self) -> bool:
        """isnot需要先经ed PlanMode 审批才能call

        write性tool（write_file/edit_file/exec/crawl）应return True。
        Agent in plan mode下call此classtool会被 PlanGate 拦截，
        required先调 exit_plan_mode tool申请进入executemode。
        """
        return False

    # ---- concurrent分级（Phase N） ----
    # 子class可覆盖此attribute标注tool'sconcurrent安全level：
    #   "read_only"     — 纯read（read_file/grep/glob），可完全concurrent
    #   "parallel_safe" — 无副作用调外部（search_paper/web_fetch/web_search），可concurrent
    #   "exclusive"     — 有副作用（write_file/edit_file/exec），requiredserial
    # 未覆盖时由 concurrency.get_tool_concurrency_class 根据 is_read_only 推断
    concurrency_class: str = ""

    def get_timeout(self) -> float:
        """toolexecutetimeout秒数，0=not限"""
        return 0

    def get_max_result_chars(self) -> int:
        """Maximum characters returned to LLM in tool result"""
        return 20000

    def get_description(self, context: Optional[Dict[str, Any]] = None) -> str:
        """dynamicdescription，子class可覆盖以根据上下文调整

        Args:
            context: run时上下文（如已注册爬虫columntable等）
        """
        # 默认实现：子classif覆盖 description property 则此处return之
        # 由于 description property call本method，not能再用 self.description 避免递归
        # 子class应直接覆盖本methodreturnstaticdescription，orin description property 中定义
        return ""

    def get_display_summary(self) -> str:
        """UI display's一row摘要"""
        desc = self.get_description()
        return desc.split("。")[0].split(".")[0][:60]

    # ---- ParamReader parameterverifytool ----

    def _require_str(self, kwargs: Dict[str, Any], key: str, label: str = "") -> str:
        """Required string parameter, None/missing raises ToolInputError with helpful message

        Args:
            kwargs: tool parameter dict
            key: parameter name
            label: parameter label for error messages

        Returns:
            Trimmed string value
        """
        val = kwargs.get(key, "")
        if not val or (isinstance(val, str) and not val.strip()):
            provided_keys = [k for k in kwargs.keys() if kwargs.get(k) not in (None, "")]
            provided_summary = ", ".join(f"{k}=..." for k in provided_keys[:5]) if provided_keys else "(none)"
            schema_props = self.input_schema.get("properties", {})
            required_params = self.input_schema.get("required", [])
            param_desc = schema_props.get(key, {}).get("description", "")
            example = f' Example: {{"{key}": "/path/to/file", ...}}' if key == "path" or key == "filepath" or key == "file_path" else ""
            raise ToolInputError(
                f"Missing required parameter '{label or key}'. "
                f"You provided: {{{provided_summary}}}. "
                f"Required parameters: {required_params}. "
                f"'{label or key}': {param_desc or 'string (required)'}{example}",
                param=key,
            )
        return val.strip() if isinstance(val, str) else str(val).strip()

    def _optional_str(self, kwargs: Dict[str, Any], key: str, default: str = "") -> str:
        """optionalstringparameter"""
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
        """optionalintegerparameter，support范围约束"""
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

    # ---- Schema generate ----

    def to_api_schema(
        self,
        provider: str = "openai",
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """generate LLM function calling 兼容's API schema

        Args:
            provider: LLM 提供者 ("openai", "anthropic", "gemini")
            context: run时上下文，用于dynamicdescription

        Returns:
            function calling format'sdict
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
    """Normalize tool schema by LLM provider

    Different LLM providers have different JSON Schema support requirements:
    - Anthropic: does not support additionalProperties, must recursively remove
    - OpenAI: strict mode requires additionalProperties: false
    - Gemini: does not support $defs

    Args:
        schema: OpenAI function calling format tool schema
        provider: LLM provider identifier

    Returns:
        Normalized schema (deep copy — original is not modified)
    """
    import copy
    schema = copy.deepcopy(schema)
    if provider in ("anthropic", "claude"):
        _strip_additional_properties(schema)
    elif provider in ("gemini",):
        _strip_defs(schema)
    return schema


def _strip_additional_properties(obj: Any) -> None:
    """递归remove additionalProperties field（Anthropic notsupport）"""
    if isinstance(obj, dict):
        obj.pop("additionalProperties", None)
        for v in obj.values():
            _strip_additional_properties(v)
    elif isinstance(obj, list):
        for item in obj:
            _strip_additional_properties(item)


def _strip_defs(obj: Any) -> None:
    """递归remove $defs field（Gemini notsupport）"""
    if isinstance(obj, dict):
        obj.pop("$defs", None)
        for v in obj.values():
            _strip_defs(v)
    elif isinstance(obj, list):
        for item in obj:
            _strip_defs(item)
