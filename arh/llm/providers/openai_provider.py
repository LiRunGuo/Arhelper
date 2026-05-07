"""
OpenAI LLM 提供商（流式聚合版）

支持 GPT-3.5/4 及兼容接口（如 DeepSeek、通义千问、OpenRouter 等）。
支持 Function Calling（工具调用）。

超时策略（参考 OpenHarness）：
- 始终 stream=True（避免非流式的"整包等待"撞上硬 deadline）
- first_chunk_timeout: 从发请求到首个 chunk 到达的最大等待时间（默认 60s）
- idle_timeout: 相邻两个 chunk 之间的最大间隔（默认 45s）
- hard_deadline: 整个请求的绝对硬上限（默认 600s = 10 分钟）

这样一来：
- 短回复：几秒内就收到首 chunk，秒级完成
- 长回复（如写 10KB markdown）：只要上游持续吐字，就不会超时
- 真正的断流：在 idle_timeout 内触发，走重试链路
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

    对外仍然是 chat() -> LLMResponse 接口，但内部已经切换到 stream=True
    按 chunk 聚合返回，避免长响应被 90s deadline 杀死。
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
        """调用 OpenAI Chat API（stream=True 内部聚合）"""
        model = model or self.model
        temperature = temperature if temperature is not None else self.temperature
        max_tokens = max_tokens or self.max_tokens

        # 超时参数
        first_chunk_timeout = float(self.config.get("first_chunk_timeout", 60))
        idle_timeout = float(self.config.get("idle_timeout", 45))
        hard_deadline = float(self.config.get("hard_deadline", 600))
        http_connect_timeout = float(self.config.get("connect_timeout", 15))

        # 是否启用 stream：默认 True（显式关掉才走旧路径）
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
            # 内层自己抛出的 TimeoutError（首包/chunk 间超时）：保留原消息
            raise
        except asyncio.TimeoutError as e:
            logger.error(f"[OpenAI] 超过硬 deadline ({hard_deadline}s)")
            raise TimeoutError(f"LLM 调用超过硬时限 {hard_deadline}s") from e
        except ImportError as e:
            raise ImportError(f"请安装 openai 包: pip install openai（原始错误: {e}）")
        except Exception as e:
            error_str = str(e)
            if "401" in error_str or "Authentication" in error_str or "invalid api key" in error_str.lower():
                logger.error(f"[OpenAI] API 认证失败: {e}")
                raise PermissionError(f"LLM API 认证失败，请检查 API Key 是否正确。错误详情: {e}") from e
            logger.error(f"[OpenAI] API 调用失败: {type(e).__name__}: {e}")
            raise

    # ---------- 流式主路径 ----------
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

        # httpx 层 read timeout 放宽到 idle_timeout + 5s，避免底层提前断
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
            # 部分 provider（Kimi/MiniMax）在 tool_calls 流中对 stream_options 报错
            # 先去掉 usage include 以保兼容；usage 会从最后一个空 choices chunk 拿
            kwargs.pop("stream_options", None)

        t_start = time.monotonic()
        t_last_chunk = t_start

        collected_content = ""
        collected_tool_calls: Dict[int, Dict[str, Any]] = {}
        finish_reason: Optional[str] = None
        usage_data = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        resolved_model = model

        # 发起流式请求
        stream = await client.chat.completions.create(**kwargs)

        first_chunk_received = False
        try:
            chunk_iter = stream.__aiter__()
            while True:
                # 选超时阈值：首 chunk 更宽松
                this_timeout = first_chunk_timeout if not first_chunk_received else idle_timeout
                try:
                    chunk = await asyncio.wait_for(chunk_iter.__anext__(), timeout=this_timeout)
                except StopAsyncIteration:
                    break
                except asyncio.TimeoutError:
                    phase = "首包" if not first_chunk_received else "chunk 间"
                    thresh = this_timeout
                    raise TimeoutError(
                        f"LLM 流式{phase}超时（>{thresh}s 无数据）"
                    )

                first_chunk_received = True
                t_last_chunk = time.monotonic()

                # 一些 provider 在尾部会送一个没有 choices 的 usage-only chunk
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

                # 工具调用增量（按 index 累积 id/name/arguments）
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

                # 某些 provider 在中间就带 usage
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

        # 没有拿到任何 chunk 视为 malformed（走重试）
        if not first_chunk_received:
            from arh.llm.response_validator import MalformedResponseError
            raise MalformedResponseError(
                f"[OpenAI] 流式响应未收到任何数据 (model={model})", raw=None
            )

        # 组装 ToolCall
        tool_calls: List[ToolCall] = []
        for idx in sorted(collected_tool_calls.keys()):
            tc = collected_tool_calls[idx]
            if not tc.get("name"):
                # 跳过 phantom（空 name）tool_call
                logger.warning(f"[OpenAI] 跳过空 name tool_call: {tc!r}")
                continue
            tool_calls.append(ToolCall(
                id=tc.get("id") or f"call_{idx}",
                name=tc["name"],
                arguments=tc.get("arguments") or "{}",
            ))

        # 如果 total_tokens 没拿到，用 prompt + completion 估算
        if usage_data.get("total_tokens", 0) == 0:
            usage_data["total_tokens"] = (
                usage_data.get("prompt_tokens", 0)
                + usage_data.get("completion_tokens", 0)
            )

        elapsed = time.monotonic() - t_start
        logger.info(
            f"[OpenAI] stream 完成: {elapsed:.1f}s, "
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

    # ---------- 非流式兜底路径（保留兼容） ----------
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
