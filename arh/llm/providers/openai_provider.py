"""
OpenAI LLM 提供商（流式聚合版）

support GPT-3.5/4 及兼容interface（如 DeepSeek、通义千问、OpenRouter 等）。
support Function Calling（toolcall）。

timeout策略 (reference OpenHarness）：
- 始终 stream=True（避免非流式's"整包wait"撞上硬 deadline）
- first_chunk_timeout: from发requestto首个 chunk to达's最大waittime（默认 60s）
- idle_timeout: 相邻两个 chunk 之间's最大间隔（默认 45s）
- hard_deadline: 整个request's绝对硬上限（默认 600s = 10 分钟）

这样一来：
- 短回复：几秒内就收to首 chunk，秒级complete
- 长回复（如写 10KB markdown）：只要上游持续吐字，就not会timeout
- True正's断流：in idle_timeout 内触发，走retry链路
"""

import asyncio
import json
import time
from typing import Any, Dict, List, Optional

from arh.llm.base import BaseLLMProvider, LLMResponse, ToolCall
from arh.core.logger import get_logger

logger = get_logger(__name__)


class OpenAIProvider(BaseLLMProvider):
    """OpenAI API 提供商（流式聚合实现）

    对外仍然is chat() -> LLMResponse interface，但内部已经切换to stream=True
    按 chunk 聚合return，避免长response被 90s deadline 杀死。
    """

    provider_name = "openai"

    async def chat(
        self,
        messages: List[Dict[str, Any]],
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> LLMResponse:
        """call OpenAI Chat API（stream=True 内部聚合）"""
        model = model or self.model
        temperature = temperature if temperature is not None else self.temperature
        max_tokens = max_tokens or self.max_tokens

        # timeoutparameter
        first_chunk_timeout = float(self.config.get("first_chunk_timeout", 60))
        idle_timeout = float(self.config.get("idle_timeout", 45))
        hard_deadline = float(self.config.get("hard_deadline", 600))
        http_connect_timeout = float(self.config.get("connect_timeout", 15))

        # isnotenable stream：默认 True（显式关掉才走旧path）
        use_stream = bool(self.config.get("stream", True))

        if not use_stream:
            return await self._chat_nonstream(
                messages=messages, model=model, temperature=temperature,
                max_tokens=max_tokens, tools=tools,
                hard_deadline=hard_deadline,
                http_connect_timeout=http_connect_timeout,
            )

        try:
            return await asyncio.wait_for(
                self._chat_streaming(
                    messages=messages, model=model, temperature=temperature,
                    max_tokens=max_tokens, tools=tools,
                    first_chunk_timeout=first_chunk_timeout,
                    idle_timeout=idle_timeout,
                    connect_timeout=http_connect_timeout,
                ),
                timeout=hard_deadline,
            )
        except TimeoutError:
            # 内层自己raise's TimeoutError（首包/chunk 间timeout）：保留原消息
            raise
        except asyncio.TimeoutError as e:
            logger.error(f"[OpenAI] 超ed硬 deadline ({hard_deadline}s)")
            raise TimeoutError(f"LLM call超ed硬时限 {hard_deadline}s") from e
        except ImportError as e:
            raise ImportError(f"请安装 openai 包: pip install openai（原始error: {e}）")
        except Exception as e:
            error_str = str(e)
            if "401" in error_str or "Authentication" in error_str or "invalid api key" in error_str.lower():
                logger.error(f"[OpenAI] API 认证failed: {e}")
                raise PermissionError(f"LLM API 认证failed，请check API Key isnot正确。error详情: {e}") from e
            logger.error(f"[OpenAI] API callfailed: {type(e).__name__}: {e}")
            raise

    # ---------- 流式主path ----------
    async def _chat_streaming(
        self,
        messages: List[Dict[str, Any]],
        model: str,
        temperature: Optional[float],
        max_tokens: Optional[int],
        tools: Optional[List[Dict[str, Any]]],
        first_chunk_timeout: float,
        idle_timeout: float,
        connect_timeout: float,
    ) -> LLMResponse:
        from openai import AsyncOpenAI
        import httpx

        # httpx 层 read timeout 放宽to idle_timeout + 5s，避免底层提前断
        http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(idle_timeout + 5, connect=connect_timeout),
        )
        client = AsyncOpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
            http_client=http_client,
        )

        kwargs: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
            # 部分 provider（Kimi/MiniMax）in tool_calls 流中对 stream_options 报错
            # 先去掉 usage include 以保兼容；usage 会from最后一个None choices chunk 拿
            kwargs.pop("stream_options", None)

        t_start = time.monotonic()
        t_last_chunk = t_start

        collected_content = ""
        collected_tool_calls: Dict[int, Dict[str, Any]] = {}
        finish_reason: Optional[str] = None
        usage_data = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        resolved_model = model

        # 发起流式request
        stream = await client.chat.completions.create(**kwargs)

        first_chunk_received = False
        try:
            chunk_iter = stream.__aiter__()
            while True:
                # 选timeout阈value：首 chunk 更宽松
                this_timeout = first_chunk_timeout if not first_chunk_received else idle_timeout
                try:
                    chunk = await asyncio.wait_for(chunk_iter.__anext__(), timeout=this_timeout)
                except StopAsyncIteration:
                    break
                except asyncio.TimeoutError:
                    phase = "首包" if not first_chunk_received else "chunk 间"
                    thresh = this_timeout
                    raise TimeoutError(
                        f"LLM 流式{phase}timeout（>{thresh}s 无数据）"
                    )

                first_chunk_received = True
                t_last_chunk = time.monotonic()

                # 一些 provider in尾部会送一个没有 choices 's usage-only chunk
                if not chunk.choices:
                    usage = getattr(chunk, "usage", None)
                    if usage is not None:
                        usage_data = {
                            "prompt_tokens": getattr(usage, "prompt_tokens", 0) or 0,
                            "completion_tokens": getattr(usage, "completion_tokens", 0) or 0,
                            "total_tokens": getattr(usage, "total_tokens", 0) or 0,
                        }
                    if getattr(chunk, "model", None):
                        resolved_model = chunk.model
                    continue

                choice0 = chunk.choices[0]
                if getattr(choice0, "finish_reason", None):
                    finish_reason = choice0.finish_reason

                delta = choice0.delta
                if delta is None:
                    continue

                # 文本增量
                content_piece = getattr(delta, "content", None) or ""
                if content_piece:
                    collected_content += content_piece

                # toolcall增量（按 index 累积 id/name/arguments）
                tc_deltas = getattr(delta, "tool_calls", None) or []
                for tc_delta in tc_deltas:
                    idx = getattr(tc_delta, "index", 0) or 0
                    entry = collected_tool_calls.setdefault(
                        idx, {"id": "", "name": "", "arguments": ""},
                    )
                    if getattr(tc_delta, "id", None):
                        entry["id"] = tc_delta.id
                    fn = getattr(tc_delta, "function", None)
                    if fn is not None:
                        if getattr(fn, "name", None):
                            entry["name"] = fn.name
                        if getattr(fn, "arguments", None):
                            entry["arguments"] += fn.arguments

                # 某些 provider in中间就带 usage
                chunk_usage = getattr(chunk, "usage", None)
                if chunk_usage is not None:
                    usage_data = {
                        "prompt_tokens": getattr(chunk_usage, "prompt_tokens", 0) or 0,
                        "completion_tokens": getattr(chunk_usage, "completion_tokens", 0) or 0,
                        "total_tokens": getattr(chunk_usage, "total_tokens", 0) or 0,
                    }
                if getattr(chunk, "model", None):
                    resolved_model = chunk.model

        finally:
            try:
                await stream.close()  # type: ignore[attr-defined]
            except Exception:
                pass
            try:
                await http_client.aclose()
            except Exception:
                pass

        # 没有拿to任何 chunk 视为 malformed（走retry）
        if not first_chunk_received:
            from arh.llm.response_validator import MalformedResponseError
            raise MalformedResponseError(
                f"[OpenAI] 流式response未收to任何数据 (model={model})", raw=None
            )

        # 组装 ToolCall
        tool_calls: List[ToolCall] = []
        for idx in sorted(collected_tool_calls.keys()):
            tc = collected_tool_calls[idx]
            if not tc.get("name"):
                # skip phantom（None name）tool_call
                logger.warning(f"[OpenAI] skipNone name tool_call: {tc!r}")
                continue
            tool_calls.append(ToolCall(
                id=tc.get("id") or f"call_{idx}",
                name=tc["name"],
                arguments=tc.get("arguments") or "{}",
            ))

        # if total_tokens 没拿to，用 prompt + completion 估算
        if usage_data.get("total_tokens", 0) == 0:
            usage_data["total_tokens"] = (
                usage_data.get("prompt_tokens", 0)
                + usage_data.get("completion_tokens", 0)
            )

        elapsed = time.monotonic() - t_start
        logger.info(
            f"[OpenAI] stream complete: {elapsed:.1f}s, "
            f"content={len(collected_content)}字, tools={len(tool_calls)}, "
            f"tokens={usage_data.get('total_tokens', 0)}"
        )

        return LLMResponse(
            content=collected_content,
            model=resolved_model,
            usage=usage_data,
            finish_reason=finish_reason or "stop",
            tool_calls=tool_calls,
        )

    # ---------- 非流式兜底path（保留兼容） ----------
    async def _chat_nonstream(
        self,
        messages: List[Dict[str, Any]],
        model: str,
        temperature: Optional[float],
        max_tokens: Optional[int],
        tools: Optional[List[Dict[str, Any]]],
        hard_deadline: float,
        http_connect_timeout: float,
    ) -> LLMResponse:
        from openai import AsyncOpenAI
        import httpx

        async def _inner():
            http_client = httpx.AsyncClient(
                timeout=httpx.Timeout(hard_deadline - 5, connect=http_connect_timeout),
            )
            client = AsyncOpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
                http_client=http_client,
            )
            kwargs: Dict[str, Any] = {
                "model": model, "messages": messages,
                "temperature": temperature, "max_tokens": max_tokens,
            }
            if tools:
                kwargs["tools"] = tools
                kwargs["tool_choice"] = "auto"
            try:
                return await client.chat.completions.create(**kwargs)
            finally:
                try:
                    await http_client.aclose()
                except Exception:
                    pass

        response = await asyncio.wait_for(_inner(), timeout=hard_deadline)

        from arh.llm.response_validator import validate_openai_response, safe_getattr_chain
        validate_openai_response(response, model=model)

        choice = response.choices[0]
        message = choice.message
        tool_calls: List[ToolCall] = []
        if getattr(message, "tool_calls", None):
            for tc in message.tool_calls:
                if not (tc and tc.function and tc.function.name):
                    continue
                tool_calls.append(ToolCall(
                    id=tc.id or "",
                    name=tc.function.name,
                    arguments=tc.function.arguments or "{}",
                ))
        return LLMResponse(
            content=message.content or "",
            model=getattr(response, "model", model) or model,
            usage={
                "prompt_tokens": safe_getattr_chain(response, "usage", "prompt_tokens", default=0),
                "completion_tokens": safe_getattr_chain(response, "usage", "completion_tokens", default=0),
                "total_tokens": safe_getattr_chain(response, "usage", "total_tokens", default=0),
            },
            finish_reason=getattr(choice, "finish_reason", None) or "stop",
            tool_calls=tool_calls,
        )
