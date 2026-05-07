"""
LLM 响应结构校验

参考 OpenHarness isValidAPIMessage / Claude Code response shape guards，
在 Provider 解析响应前先做结构校验，防止上游代理/网关返回异常 JSON 导致的
NoneType / KeyError 崩溃。

每个 Provider 的响应结构不同，分别提供 validate_openai / validate_anthropic。
校验失败时抛 MalformedResponseError（AgentLoop 会识别并重试）。
"""

from typing import Any, Dict, List, Optional


class MalformedResponseError(RuntimeError):
    """LLM 返回的响应结构无效（通常是上游代理/网关异常）

    AgentLoop._is_retryable_error 会识别此类错误并自动重试。
    """

    def __init__(self, message: str, raw: Any = None):
        super().__init__(message)
        self.raw = raw

    @property
    def raw_preview(self) -> str:
        if self.raw is None:
            return "None"
        try:
            s = repr(self.raw)
            return s[:500]
        except Exception:
            return "<unrepresentable>"


# ---- OpenAI ----

def validate_openai_response(response: Any, model: str = "") -> None:
    """校验 OpenAI ChatCompletion 响应结构

    Raises:
        MalformedResponseError: 结构异常
    """
    if response is None:
        raise MalformedResponseError(
            f"LLM 返回 None (model={model})，可能是上游代理/网关异常",
            raw=response,
        )

    choices = getattr(response, "choices", None)
    if choices is None:
        raise MalformedResponseError(
            f"LLM 响应缺少 choices 字段 (model={model})",
            raw=response,
        )
    if not isinstance(choices, list):
        raise MalformedResponseError(
            f"LLM 响应 choices 非列表: {type(choices).__name__} (model={model})",
            raw=response,
        )
    if len(choices) == 0:
        raise MalformedResponseError(
            f"LLM 响应 choices 为空数组 (model={model})",
            raw=response,
        )

    choice = choices[0]
    message = getattr(choice, "message", None)
    if message is None:
        raise MalformedResponseError(
            f"LLM 响应 choices[0].message 为 None (model={model})",
            raw=response,
        )


# ---- Anthropic ----

def validate_anthropic_response(response: Any, model: str = "") -> None:
    """校验 Anthropic Messages API 响应结构"""
    if response is None:
        raise MalformedResponseError(
            f"Anthropic 返回 None (model={model})",
            raw=response,
        )

    content = getattr(response, "content", None)
    if content is None:
        raise MalformedResponseError(
            f"Anthropic 响应缺少 content 字段 (model={model})",
            raw=response,
        )
    if not isinstance(content, list):
        raise MalformedResponseError(
            f"Anthropic 响应 content 非列表: {type(content).__name__}",
            raw=response,
        )


# ---- Ollama ----

def validate_ollama_response(response: Any, model: str = "") -> None:
    """校验 Ollama 响应结构"""
    if response is None:
        raise MalformedResponseError(
            f"Ollama 返回 None (model={model})",
            raw=response,
        )

    # Ollama 返回是 dict
    if isinstance(response, dict):
        if "message" not in response and "response" not in response:
            raise MalformedResponseError(
                f"Ollama 响应缺少 message/response 字段",
                raw=response,
            )
    else:
        # SDK 对象形式
        has_message = hasattr(response, "message")
        has_response = hasattr(response, "response")
        if not has_message and not has_response:
            raise MalformedResponseError(
                f"Ollama 响应缺少 message/response 字段",
                raw=response,
            )


# ---- 辅助 ----

def safe_getattr_chain(obj: Any, *attrs: str, default: Any = None) -> Any:
    """安全链式 getattr

    例: safe_getattr_chain(response, "usage", "prompt_tokens", default=0)
    等价于 response.usage.prompt_tokens if response and response.usage else 0
    """
    current = obj
    for attr in attrs:
        if current is None:
            return default
        current = getattr(current, attr, None)
    return current if current is not None else default
