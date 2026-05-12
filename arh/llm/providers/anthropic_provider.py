"""
Anthropic Claude LLM 提供商（transport="anthropic_messages"）

基于 Anthropic Python SDK 实现 Claude 模型接入。
support：
- Function Calling toolcall（Anthropic 原生 tool_use format）
- 流式response（stream=True，参考 OpenAIProvider 'stimeout策略）
- 自定义 base_url（OpenRouter 等 Anthropic 兼容端点）
- 完整's消息format转换（OpenAI → Anthropic）
"""

import asyncio
import json
import time
from typing import Any, AsyncGenerator, Dict, List, Optional

from arh.llm.base import BaseLLMProvider, LLMResponse, ToolCall
from arh.core.logger import get_logger

logger = get_logger(__name__)


class AnthropicProvider(BaseLLMProvider):
    """Anthropic Claude API 提供商

    support Claude 3.5/4 系column模型，原生 Function Calling。
    support base_url 自定义（OpenRouter 等 Anthropic 兼容端点）。
    """

    provider_name = "anthropic"

    async def chat(
        self,
        messages: List[Dict[str, Any]],
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> LLMResponse:
        """call Anthropic Messages API（stream=True 内部聚合）"""
        model = model or self.model or "claude-sonnet-4-20250514"
        temperature = temperature if temperature is not None else self.temperature
        max_tokens = max_tokens or self.max_tokens or 4096

        # timeoutparameter
        first_chunk_timeout = float(self.config.get("first_chunk_timeout", 60))
        idle_timeout = float(self.config.get("idle_timeout", 45))
        hard_deadline = float(self.config.get("hard_deadline", 600))
        connect_timeout = float(self.config.get("connect_timeout", 15))

        # isnotenable stream
        use_stream = bool(self.config.get("stream", True))

        if not use_stream:
            return await self._chat_nonstream(
                messages=messages, model=model, temperature=temperature,
                max_tokens=max_tokens, tools=tools,
                hard_deadline=hard_deadline,
                connect_timeout=connect_timeout,
            )

        try:
            return await asyncio.wait_for(
                self._chat_streaming(
                    messages=messages, model=model, temperature=temperature,
                    max_tokens=max_tokens, tools=tools,
                    first_chunk_timeout=first_chunk_timeout,
                    idle_timeout=idle_timeout,
                    connect_timeout=connect_timeout,
                ),
                timeout=hard_deadline,
            )
        except TimeoutError:
            raise
        except asyncio.TimeoutError as e:
            logger.error(f"[Anthropic] 超ed硬 deadline ({hard_deadline}s)")
            raise TimeoutError(f"Anthropic call超ed硬时限 {hard_deadline}s") from e
        except ImportError as e:
            raise ImportError(f"请安装 anthropic 包: pip install anthropic（原始error: {e}）")
        except Exception as e:
            error_str = str(e)
            if "401" in error_str or "authentication" in error_str.lower():
                logger.error(f"Anthropic API 认证failed: {e}")
                raise PermissionError(f"Anthropic API 认证failed，请check API Key。error详情: {e}") from e
            logger.error(f"Anthropic API callfailed: {type(e).__name__}: {e}")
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
        from anthropic import AsyncAnthropic
        import httpx

        http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(idle_timeout + 5, connect=connect_timeout),
        )
        client_kwargs: Dict[str, Any] = {
            "api_key": self.api_key,
            "http_client": http_client,
        }
        # 自定义 base_url（如 OpenRouter Anthropic 端点）
        if self.base_url:
            client_kwargs["base_url"] = self.base_url

        client = AsyncAnthropic(**client_kwargs)

        # 转换消息format
        system_prompt, api_messages = self._convert_messages(messages)

        kwargs: Dict[str, Any] = {
            "model": model,
            "messages": api_messages,
            "max_tokens": max_tokens,
        }

        if system_prompt:
            kwargs["system"] = system_prompt

        if temperature is not None:
            kwargs["temperature"] = temperature

        # 转换toolformat
        if tools:
            anthropic_tools = self._convert_tools(tools)
            if anthropic_tools:
                kwargs["tools"] = anthropic_tools

        t_start = time.monotonic()

        collected_content = ""
        collected_tool_calls: Dict[int, Dict[str, Any]] = {}
        finish_reason: Optional[str] = None
        usage_data = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        resolved_model = model

        # 发起流式request
        stream = await client.messages.create(**kwargs, stream=True)

        first_chunk_received = False
        try:
            chunk_iter = stream.__aiter__()
            while True:
                this_timeout = first_chunk_timeout if not first_chunk_received else idle_timeout
                try:
                    event = await asyncio.wait_for(chunk_iter.__anext__(), timeout=this_timeout)
                except StopAsyncIteration:
                    break
                except asyncio.TimeoutError:
                    phase = "首包" if not first_chunk_received else "chunk 间"
                    raise TimeoutError(f"Anthropic 流式{phase}timeout（>{this_timeout}s 无数据）")

                first_chunk_received = True

                # process事件class型
                event_type = getattr(event, "type", "")

                if event_type == "message_start":
                    # 包含 model and初始 usage
                    msg = getattr(event, "message", None)
                    if msg:
                        resolved_model = getattr(msg, "model", model) or model
                        usage = getattr(msg, "usage", None)
                        if usage:
                            usage_data["prompt_tokens"] = getattr(usage, "input_tokens", 0) or 0

                elif event_type == "content_block_start":
                    idx = getattr(event, "index", 0) or 0
                    content_block = getattr(event, "content_block", None)
                    if content_block:
                        block_type = getattr(content_block, "type", "")
                        if block_type == "tool_use":
                            collected_tool_calls.setdefault(idx, {
                                "id": getattr(content_block, "id", ""),
                                "name": getattr(content_block, "name", ""),
                                "arguments": "",
                            })

                elif event_type == "content_block_delta":
                    delta = getattr(event, "delta", None)
                    if delta:
                        delta_type = getattr(delta, "type", "")
                        if delta_type == "text_delta":
                            text = getattr(delta, "text", "") or ""
                            if text:
                                collected_content += text
                        elif delta_type == "input_json_delta":
                            partial_json = getattr(delta, "partial_json", "") or ""
                            # 找towhen前 tool call block index
                            idx = getattr(event, "index", 0) or 0
                            entry = collected_tool_calls.setdefault(idx, {
                                "id": "", "name": "", "arguments": "",
                            })
                            entry["arguments"] += partial_json

                elif event_type == "message_delta":
                    delta = getattr(event, "delta", None)
                    if delta:
                        stop_reason = getattr(delta, "stop_reason", None)
                        if stop_reason:
                            finish_reason = self._map_stop_reason(stop_reason)
                    # usage in message_delta 's usage field
                    usage_delta = getattr(event, "usage", None)
                    if usage_delta:
                        usage_data["completion_tokens"] = getattr(usage_delta, "output_tokens", 0) or 0
                        usage_data["total_tokens"] = usage_data["prompt_tokens"] + usage_data["completion_tokens"]

        finally:
            try:
                await stream.close()
            except Exception:
                pass
            try:
                await http_client.aclose()
            except Exception:
                pass

        # 没有收to任何 chunk
        if not first_chunk_received:
            from arh.llm.response_validator import MalformedResponseError
            raise MalformedResponseError(
                f"[Anthropic] 流式response未收to任何数据 (model={model})", raw=None
            )

        # 组装 ToolCall
        tool_calls: List[ToolCall] = []
        for idx in sorted(collected_tool_calls.keys()):
            tc = collected_tool_calls[idx]
            if not tc.get("name"):
                continue
            tool_calls.append(ToolCall(
                id=tc.get("id") or f"tool_{idx}",
                name=tc["name"],
                arguments=tc.get("arguments") or "{}",
            ))

        elapsed = time.monotonic() - t_start
        logger.info(
            f"[Anthropic] stream complete: {elapsed:.1f}s, "
            f"content={len(collected_content)}字, tools={len(tool_calls)}, "
            f"tokens={usage_data.get('total_tokens', 0)}"
        )

        return LLMResponse(
            content=collected_content,
            model=resolved_model,
            usage=usage_data,
            finish_reason=finish_reason or "end_turn",
            tool_calls=tool_calls,
        )

    # ---------- 非流式path ----------

    async def _chat_nonstream(
        self,
        messages: List[Dict[str, Any]],
        model: str,
        temperature: Optional[float],
        max_tokens: Optional[int],
        tools: Optional[List[Dict[str, Any]]],
        hard_deadline: float,
        connect_timeout: float,
    ) -> LLMResponse:
        from anthropic import AsyncAnthropic
        import httpx

        async def _inner():
            http_client = httpx.AsyncClient(
                timeout=httpx.Timeout(hard_deadline - 5, connect=connect_timeout),
            )
            client_kwargs: Dict[str, Any] = {
                "api_key": self.api_key,
                "http_client": http_client,
            }
            if self.base_url:
                client_kwargs["base_url"] = self.base_url

            client = AsyncAnthropic(**client_kwargs)

            system_prompt, api_messages = self._convert_messages(messages)

            kwargs: Dict[str, Any] = {
                "model": model,
                "messages": api_messages,
                "max_tokens": max_tokens,
            }
            if system_prompt:
                kwargs["system"] = system_prompt
            if temperature is not None:
                kwargs["temperature"] = temperature
            if tools:
                anthropic_tools = self._convert_tools(tools)
                if anthropic_tools:
                    kwargs["tools"] = anthropic_tools

            try:
                return await client.messages.create(**kwargs)
            finally:
                try:
                    await http_client.aclose()
                except Exception:
                    pass

        response = await asyncio.wait_for(_inner(), timeout=hard_deadline)

        # parseresponse
        content_text = ""
        tool_calls: List[ToolCall] = []

        for block in response.content:
            if block.type == "text":
                content_text += block.text
            elif block.type == "tool_use":
                tool_calls.append(ToolCall(
                    id=block.id,
                    name=block.name,
                    arguments=json.dumps(block.input, ensure_ascii=False),
                ))

        return LLMResponse(
            content=content_text,
            model=response.model,
            usage={
                "prompt_tokens": response.usage.input_tokens if response.usage else 0,
                "completion_tokens": response.usage.output_tokens if response.usage else 0,
                "total_tokens": (
                    (response.usage.input_tokens + response.usage.output_tokens)
                    if response.usage else 0
                ),
            },
            finish_reason=self._map_stop_reason(response.stop_reason) if response.stop_reason else "end_turn",
            tool_calls=tool_calls,
        )

    # ---------- 消息format转换 ----------

    def _convert_messages(
        self,
        messages: List[Dict[str, Any]],
    ) -> tuple:
        """将 OpenAI format消息转换为 Anthropic format

        Returns:
            (system_prompt, anthropic_messages)
            system_prompt 可以is str or list（含 cache_control）
        """
        system_parts: List[str] = []
        result: List[Dict[str, Any]] = []

        for m in messages:
            role = m.get("role", "user")
            content = m.get("content", "")

            # System 消息提取为isolatedparameter
            if role == "system":
                if isinstance(content, str):
                    system_parts.append(content)
                elif isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict) and part.get("type") == "text":
                            system_parts.append(part.get("text", ""))
                        elif isinstance(part, str):
                            system_parts.append(part)
                continue

            # Assistant 消息
            if role == "assistant":
                blocks: List[Dict[str, Any]] = []
                if content:
                    if isinstance(content, str):
                        blocks.append({"type": "text", "text": content})
                    elif isinstance(content, list):
                        for part in content:
                            if isinstance(part, dict) and part.get("type") == "text":
                                blocks.append({"type": "text", "text": part.get("text", "")})
                            elif isinstance(part, str):
                                blocks.append({"type": "text", "text": part})

                # Tool calls → tool_use blocks
                for tc in m.get("tool_calls", []):
                    if not tc or not isinstance(tc, dict):
                        continue
                    fn = tc.get("function", {})
                    args = fn.get("arguments", "{}")
                    try:
                        parsed_args = json.loads(args) if isinstance(args, str) else args
                    except (json.JSONDecodeError, ValueError):
                        parsed_args = {}
                    blocks.append({
                        "type": "tool_use",
                        "id": self._sanitize_tool_id(tc.get("id", "")),
                        "name": fn.get("name", ""),
                        "input": parsed_args,
                    })

                # Anthropic 拒绝None content
                if not blocks:
                    blocks = [{"type": "text", "text": "(empty)"}]

                result.append({"role": "assistant", "content": blocks})
                continue

            # Tool result → user message with tool_result block
            if role == "tool":
                result_content = content if isinstance(content, str) else json.dumps(content)
                if not result_content:
                    result_content = "(no output)"
                tool_result = {
                    "type": "tool_result",
                    "tool_use_id": self._sanitize_tool_id(m.get("tool_call_id", "")),
                    "content": result_content,
                }
                # merge连续 tool_result to同一 user 消息
                if (
                    result
                    and result[-1]["role"] == "user"
                    and isinstance(result[-1]["content"], list)
                    and result[-1]["content"]
                    and result[-1]["content"][0].get("type") == "tool_result"
                ):
                    result[-1]["content"].append(tool_result)
                else:
                    result.append({"role": "user", "content": [tool_result]})
                continue

            # 普通 user 消息
            if isinstance(content, list):
                converted = []
                for part in content:
                    if isinstance(part, dict):
                        if part.get("type") == "text":
                            converted.append({"type": "text", "text": part.get("text", "")})
                        elif part.get("type") in ("image_url", "input_image"):
                            # 简化：暂notprocess图像
                            pass
                    elif isinstance(part, str):
                        converted.append({"type": "text", "text": part})
                if not converted or all(
                    b.get("text", "").strip() == "" for b in converted if isinstance(b, dict)
                ):
                    converted = [{"type": "text", "text": "(empty message)"}]
                result.append({"role": "user", "content": converted})
            else:
                text = str(content) if content else "(empty message)"
                if not text.strip():
                    text = "(empty message)"
                result.append({"role": "user", "content": text})

        # 清理孤立's tool_use / tool_result
        result = self._strip_orphaned_blocks(result)

        # 强制角色交替（Anthropic 要求 user/assistant 严格交替）
        result = self._enforce_role_alternation(result)

        system_prompt = "\n".join(system_parts).strip() if system_parts else ""
        return (system_prompt, result)

    def _strip_orphaned_blocks(self, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """remove没有配对's tool_use / tool_result 块（Anthropic 400 拒绝）"""
        # 收集所有 tool_use id
        tool_use_ids = set()
        for m in messages:
            if m["role"] == "assistant" and isinstance(m["content"], list):
                for block in m["content"]:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        tool_use_ids.add(block.get("id"))

        # 收集所有 tool_result 对应's tool_use_id
        tool_result_ids = set()
        for m in messages:
            if m["role"] == "user" and isinstance(m["content"], list):
                for block in m["content"]:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        tool_result_ids.add(block.get("tool_use_id"))

        # 清理孤立's tool_use（没有对应's tool_result）
        for m in messages:
            if m["role"] == "assistant" and isinstance(m["content"], list):
                m["content"] = [
                    b for b in m["content"]
                    if b.get("type") != "tool_use" or b.get("id") in tool_result_ids
                ]
                if not m["content"]:
                    m["content"] = [{"type": "text", "text": "(tool call removed)"}]

        # 清理孤立's tool_result（没有对应's tool_use）
        for m in messages:
            if m["role"] == "user" and isinstance(m["content"], list):
                m["content"] = [
                    b for b in m["content"]
                    if b.get("type") != "tool_result" or b.get("tool_use_id") in tool_use_ids
                ]
                if not m["content"]:
                    m["content"] = [{"type": "text", "text": "(tool result removed)"}]

        return messages

    def _enforce_role_alternation(self, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """强制 user/assistant 严格交替（merge连续同角色消息）"""
        if not messages:
            return messages

        fixed: List[Dict[str, Any]] = []
        for m in messages:
            if fixed and fixed[-1]["role"] == m["role"]:
                # merge同角色消息
                prev = fixed[-1]
                if m["role"] == "user":
                    if isinstance(prev["content"], str) and isinstance(m["content"], str):
                        prev["content"] = prev["content"] + "\n" + m["content"]
                    elif isinstance(prev["content"], list) and isinstance(m["content"], list):
                        prev["content"] = prev["content"] + m["content"]
                    else:
                        # 混合class型 → 统一为 list
                        p = prev["content"]
                        c = m["content"]
                        if isinstance(p, str):
                            p = [{"type": "text", "text": p}]
                        if isinstance(c, str):
                            c = [{"type": "text", "text": c}]
                        prev["content"] = p + c
                elif m["role"] == "assistant":
                    if isinstance(prev["content"], list) and isinstance(m["content"], list):
                        prev["content"] = prev["content"] + m["content"]
                    else:
                        if isinstance(prev["content"], str):
                            prev["content"] = [{"type": "text", "text": prev["content"]}]
                        if isinstance(m["content"], str):
                            prev["content"] = prev["content"] + [{"type": "text", "text": m["content"]}]
                        else:
                            prev["content"] = prev["content"] + m["content"]
            else:
                fixed.append(m)
        return fixed

    # ---------- tool转换 ----------

    def _convert_tools(self, openai_tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """将 OpenAI formattool转为 Anthropic format

        OpenAI: {"type": "function", "function": {"name": ..., "description": ..., "parameters": ...}}
        Anthropic: {"name": ..., "description": ..., "input_schema": ...}
        """
        anthropic_tools = []
        for tool in openai_tools:
            if tool.get("type") == "function":
                func = tool.get("function", {})
                anthropic_tools.append({
                    "name": func.get("name", ""),
                    "description": func.get("description", ""),
                    "input_schema": func.get("parameters", {"type": "object", "properties": {}}),
                })
        return anthropic_tools

    # ---------- 辅助method ----------

    @staticmethod
    def _sanitize_tool_id(tool_id: str) -> str:
        """清理 tool ID 使其符合 Anthropic 'sformat要求

        Anthropic 要求 tool_use_id 只包含 [a-zA-Z0-9_-]
        """
        import re
        if not tool_id:
            return "tool_0"
        return re.sub(r"[^a-zA-Z0-9_-]", "_", tool_id) or "tool_0"

    @staticmethod
    def _map_stop_reason(stop_reason: str) -> str:
        """将 Anthropic stop_reason mapto OpenAI finish_reason"""
        mapping = {
            "end_turn": "stop",
            "tool_use": "tool_calls",
            "max_tokens": "length",
            "stop_sequence": "stop",
            "refusal": "content_filter",
        }
        return mapping.get(stop_reason, stop_reason or "stop")
