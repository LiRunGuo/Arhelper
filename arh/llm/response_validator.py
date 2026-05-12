"""
LLM response结构校验

参考 OpenHarness isValidAPIMessage / Claude Code response shape guards，
in Provider parseresponse前先做结构校验，防止上游代理/网关returnexception JSON 导致's
NoneType / KeyError 崩溃。

每个 Provider 'sresponse结构not同，分别提供 validate_openai / validate_anthropic。
校验failed时抛 MalformedResponseError（AgentLoop 会识别并retry）。
"""

from typing import Any, Dict, List, Optional


class MalformedResponseError(RuntimeError):
    """LLM return'sresponse结构无效（通常is上游代理/网关exception）

    AgentLoop._is_retryable_error 会识别此classerror并自动retry。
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
    """校验 OpenAI ChatCompletion response结构

    Raises:
        MalformedResponseError: 结构exception
    """
    if response is None:
        raise MalformedResponseError(
            f"LLM return None (model={model})，可能is上游代理/网关exception",
            raw=response,
        )

    choices = getattr(response, "choices", None)
    if choices is None:
        raise MalformedResponseError(
            f"LLM response缺少 choices field (model={model})",
            raw=response,
        )
    if not isinstance(choices, list):
        raise MalformedResponseError(
            f"LLM response choices 非columntable: {type(choices).__name__} (model={model})",
            raw=response,
        )
    if len(choices) == 0:
        raise MalformedResponseError(
            f"LLM response choices 为Nonearray (model={model})",
            raw=response,
        )

    choice = choices[0]
    message = getattr(choice, "message", None)
    if message is None:
        raise MalformedResponseError(
            f"LLM response choices[0].message 为 None (model={model})",
            raw=response,
        )


# ---- Anthropic ----

def validate_anthropic_response(response: Any, model: str = "") -> None:
    """校验 Anthropic Messages API response结构"""
    if response is None:
        raise MalformedResponseError(
            f"Anthropic return None (model={model})",
            raw=response,
        )

    content = getattr(response, "content", None)
    if content is None:
        raise MalformedResponseError(
            f"Anthropic response缺少 content field (model={model})",
            raw=response,
        )
    if not isinstance(content, list):
        raise MalformedResponseError(
            f"Anthropic response content 非columntable: {type(content).__name__}",
            raw=response,
        )


# ---- Ollama ----

def validate_ollama_response(response: Any, model: str = "") -> None:
    """校验 Ollama response结构"""
    if response is None:
        raise MalformedResponseError(
            f"Ollama return None (model={model})",
            raw=response,
        )

    # Ollama returnis dict
    if isinstance(response, dict):
        if "message" not in response and "response" not in response:
            raise MalformedResponseError(
                f"Ollama response缺少 message/response field",
                raw=response,
            )
    else:
        # SDK object形式
        has_message = hasattr(response, "message")
        has_response = hasattr(response, "response")
        if not has_message and not has_response:
            raise MalformedResponseError(
                f"Ollama response缺少 message/response field",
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
