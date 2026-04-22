"""
消息处理 Pipeline — 洋葱模型

参考 AstrBot 的洋葱模型 Pipeline（9 个 Stage 顺序执行），
实现消息从接收到回复的完整处理流程。

核心改造：
- Pipeline.execute() 使用递归 + AsyncGenerator 实现洋葱模型
- BaseStage.process() 支持返回 bool 或 AsyncGenerator
- AsyncGenerator 类型的 Stage：yield 前为前置处理，yield 后为后置处理
- 普通 bool 返回的 Stage：保持原有线性执行（向后兼容）

Pipeline Stage 顺序（10 阶段，对标 AstrBot）：
1. WakingCheckStage        - 唤醒检查
2. WhitelistCheckStage     - 白名单/权限检查
3. RateLimitStage          - 频率限制
4. NLUStage                - 自然语言理解/指令解析
5. PluginDispatchStage     - 插件消息分发
6. IntentHandleStage       - 意图处理
7. MemoryInjectStage       - 记忆注入
8. LLMChatStage            - LLM 对话（支持流式）
9. ResultDecorateStage     - 结果装饰（洋葱模型）
10. RespondStage           - 发送回复

Stage 可通过设置 event.stop_propagation = True 中断传播。
"""

from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Union

from arh.core.logger import get_logger
from arh.gateway.base import UnifiedMessage
from arh.gateway.message_components import MessageChain

logger = get_logger(__name__)


@dataclass
class PipelineEvent:
    """Pipeline 事件，贯穿所有 Stage"""
    message: UnifiedMessage
    intent: Optional[Any] = None           # NLU 解析结果
    reply: Optional[str] = None            # 最终回复（纯文本）
    reply_chain: Optional[MessageChain] = None  # 回复消息链（富文本）
    stop_propagation: bool = False         # 是否中断传播
    is_wake: bool = False                  # 是否被唤醒
    result_content_type: str = "text"      # "text" | "streaming" | "streaming_finish"
    metadata: Dict[str, Any] = field(default_factory=dict)  # Stage 间传递数据

    @property
    def reply_text(self) -> str:
        """获取回复文本（优先从 reply_chain 提取，回退到 reply）"""
        if self.reply_chain and not self.reply_chain.is_empty():
            return self.reply_chain.to_plain_text()
        return self.reply or ""

    def set_reply(self, text: str) -> None:
        """设置纯文本回复"""
        self.reply = text
        self.reply_chain = None

    def set_reply_chain(self, chain: MessageChain) -> None:
        """设置消息链回复"""
        self.reply_chain = chain
        self.reply = chain.to_plain_text()


class BaseStage(ABC):
    """Pipeline Stage 基类

    每个 Stage 实现 process 方法，支持两种返回类型：

    1. 返回 bool（向后兼容）：
       - True 继续执行下一个 Stage
       - False 中断传播

    2. 返回 AsyncGenerator（洋葱模型）：
       - yield 前的代码为前置处理
       - yield 为暂停点，执行后续 Stage
       - yield 后的代码为后置处理（后续 Stage 执行完毕后）
       - 可通过 event.stop_propagation 控制是否继续传播
    """

    @property
    def name(self) -> str:
        return self.__class__.__name__

    @abstractmethod
    async def process(self, event: PipelineEvent) -> Union[bool, AsyncGenerator[None, None]]:
        """处理事件

        Args:
            event: Pipeline 事件

        Returns:
            bool: True 继续执行，False 中断传播
            AsyncGenerator: 洋葱模型，yield 前为前置处理，yield 后为后置处理
        """
        pass


class Pipeline:
    """消息处理 Pipeline — 洋葱模型

    参考 AstrBot 的 PipelineScheduler._process_stages()：
    - 使用递归 + AsyncGenerator 实现洋葱模型
    - 普通 bool 返回的 Stage 线性执行
    - AsyncGenerator 返回的 Stage 支持前置/后置处理
    """

    def __init__(self):
        self._stages: List[BaseStage] = []

    def add_stage(self, stage: BaseStage) -> "Pipeline":
        """添加 Stage"""
        self._stages.append(stage)
        return self

    def insert_stage(self, index: int, stage: BaseStage) -> "Pipeline":
        """在指定位置插入 Stage"""
        self._stages.insert(index, stage)
        return self

    @property
    def stages(self) -> List[BaseStage]:
        """获取所有 Stage"""
        return list(self._stages)

    async def _process_stages(self, event: PipelineEvent, from_stage: int = 0) -> None:
        """递归执行 Stage（洋葱模型核心）

        参考 AstrBot 的 PipelineScheduler._process_stages()：
        - 遍历从 from_stage 开始的所有 Stage
        - 如果 Stage 返回 AsyncGenerator，在 yield 处暂停，递归执行后续 Stage
        - 如果 Stage 返回普通协程，直接 await 后继续
        - 通过 event.stop_propagation 控制传播中断
        """
        for i in range(from_stage, len(self._stages)):
            stage = self._stages[i]

            if event.stop_propagation:
                logger.debug(f"Pipeline 中断于 {stage.name}（stop_propagation）")
                break

            try:
                coroutine = stage.process(event)

                if isinstance(coroutine, AsyncGenerator):
                    # 洋葱模型：yield 前是前置处理，yield 后是后置处理
                    async for _ in coroutine:
                        # yield 暂停点：前置处理完成，执行后续 Stage
                        if event.stop_propagation:
                            logger.debug(f"阶段 {stage.name} 在 yield 前终止传播")
                            break

                        # 递归处理后续 Stage
                        await self._process_stages(event, i + 1)

                        # 后续 Stage 执行完毕，回到当前 Stage 的后置处理
                        if event.stop_propagation:
                            logger.debug(f"阶段 {stage.name} 在 yield 后终止传播")
                            break
                else:
                    # 普通协程：直接 await
                    result = await coroutine
                    if result is False:
                        event.stop_propagation = True
                        break

            except Exception as e:
                logger.error(f"Stage {stage.name} 执行失败: {e}", exc_info=True)
                event.metadata["error"] = str(e)
                event.metadata["error_stage"] = stage.name
                break

    async def execute(self, event: PipelineEvent) -> PipelineEvent:
        """执行 Pipeline"""
        try:
            await self._process_stages(event)
            logger.debug("Pipeline 执行完毕")
        except Exception as e:
            logger.error(f"Pipeline 执行异常: {e}", exc_info=True)
            event.metadata["error"] = str(e)
        return event


# ---- 内置 Stage 实现 ----

class WhitelistCheckStage(BaseStage):
    """白名单/权限检查 Stage"""

    async def process(self, event: PipelineEvent) -> bool:
        # TODO: 从配置和数据库加载白名单
        user_id = event.message.user_id
        channel = event.message.channel
        logger.debug(f"白名单检查: {channel}/{user_id}")
        return True


class RateLimitStage(BaseStage):
    """频率限制 Stage"""

    def __init__(self, max_requests: int = 30, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._request_times: Dict[str, List[float]] = {}

    async def process(self, event: PipelineEvent) -> bool:
        import time
        user_key = event.message.unified_msg_origin
        now = time.time()

        if user_key not in self._request_times:
            self._request_times[user_key] = []

        # 清理过期记录
        self._request_times[user_key] = [
            t for t in self._request_times[user_key]
            if now - t < self.window_seconds
        ]

        if len(self._request_times[user_key]) >= self.max_requests:
            event.set_reply("请求过于频繁，请稍后再试。")
            event.stop_propagation = True
            logger.warning(f"频率限制: {user_key}")
            return False

        self._request_times[user_key].append(now)
        return True


class NLUStage(BaseStage):
    """自然语言理解 Stage"""

    async def process(self, event: PipelineEvent) -> bool:
        from arh.interaction.nlu import get_nlu
        nlu = get_nlu()
        event.intent = nlu.parse(event.message.content)
        event.metadata["intent"] = event.intent.intent.value
        event.metadata["confidence"] = event.intent.confidence
        logger.debug(f"意图解析: {event.intent.intent}, 置信度: {event.intent.confidence}")
        return True


class PluginDispatchStage(BaseStage):
    """插件消息分发 Stage"""

    async def process(self, event: PipelineEvent) -> bool:
        from arh.core.plugin import plugin_loader
        message_dict = {
            "channel": event.message.channel,
            "user_id": event.message.user_id,
            "chat_id": event.message.chat_id,
            "content": event.message.content,
            "is_group": event.message.is_group,
            "message_id": event.message.message_id,
        }
        reply = await plugin_loader.dispatch_message(message_dict)
        if reply is not None:
            event.set_reply(reply)
            event.stop_propagation = True
            return False
        return True


class IntentHandleStage(BaseStage):
    """意图处理 Stage

    根据 NLU 解析的意图调用对应功能模块。
    """

    async def process(self, event: PipelineEvent) -> bool:
        from arh.interaction.nlu import Intent
        intent = event.intent
        if intent is None:
            return True

        if intent.intent == Intent.HELP:
            return True  # 由插件处理
        elif intent.intent == Intent.SEARCH_PAPER:
            query = intent.params.get("query", "")
            if query:
                from arh.research.recommender import recommender
                results = await recommender.recommend_papers(query=query)
                if results:
                    event.set_reply(f"搜索「{query}」的结果：\n功能完善中...")
                else:
                    event.set_reply(f"未找到与「{query}」相关的论文。")
            else:
                event.set_reply("请提供搜索关键词。")
            event.stop_propagation = True
            return False

        elif intent.intent == Intent.TOPIC_RESEARCH:
            topic = intent.params.get("topic", "")
            if topic:
                from arh.research.advisor import topic_advisor
                event.set_reply(await topic_advisor.suggest(topic))
            else:
                event.set_reply("请提供选题方向。")
            event.stop_propagation = True
            return False

        elif intent.intent == Intent.ANALYZE_PAPER:
            url = intent.params.get("paper_url", "")
            if url:
                from arh.research.analyzer import paper_analyzer
                event.set_reply(await paper_analyzer.analyze(url))
            else:
                event.set_reply("请提供论文链接。")
            event.stop_propagation = True
            return False

        elif intent.intent == Intent.TREND_ANALYSIS:
            field = intent.params.get("raw_args", "") or intent.params.get("raw_text", "")
            if field:
                from arh.research.tracker import trend_tracker
                event.set_reply(await trend_tracker.analyze_trend(field))
            else:
                event.set_reply("请提供领域。")
            event.stop_propagation = True
            return False

        # 其他意图继续传递
        return True


class LLMChatStage(BaseStage):
    """LLM 对话 Stage（兜底处理）

    支持流式输出：对于实现了 StreamingMixin 的适配器，
    使用 AsyncGenerator yield 实现流式回复。

    注意：因为 Python 不允许在同一个函数中混用 return value 和 yield，
    流式和非流式路径通过 _process_streaming 和 _process_normal 分离。
    """

    async def process(self, event: PipelineEvent) -> Union[bool, AsyncGenerator[None, None]]:
        from arh.interaction.nlu import Intent
        if event.intent and event.intent.intent != Intent.CHAT and event.intent.confidence > 0.7:
            # 非 CHAT 意图且置信度较高，跳过 LLM 对话
            return True

        # 检查适配器是否支持流式
        can_stream = event.metadata.get("can_stream", False)

        if can_stream:
            return self._process_streaming(event)
        else:
            return await self._process_normal(event)

    async def _process_normal(self, event: PipelineEvent) -> bool:
        """非流式处理路径"""
        from arh.llm.prompt import PromptTemplates
        from arh.llm.registry import llm_registry
        from arh.interaction.context import context_manager
        from arh.core.config import get_config

        try:
            config = get_config()
            provider_cls = llm_registry.get(config.llm.provider)
            if not provider_cls:
                event.set_reply("对话功能需要配置 LLM 后使用。")
                return True

            provider = provider_cls(config.llm.model_dump())
            history = self._get_history(event)
            system_prompt = self._build_system_prompt(event)

            messages = [{"role": "system", "content": system_prompt}]
            messages.extend(history)
            messages.append({"role": "user", "content": event.message.content})

            response = await provider.chat(messages)
            event.set_reply(response.content)
            event.stop_propagation = True

            self._save_context(event, response.content)
            return False

        except Exception as e:
            logger.error(f"LLM 对话失败: {e}", exc_info=True)
            event.set_reply("对话功能需要配置 LLM 后使用。")
            return True

    async def _process_streaming(self, event: PipelineEvent) -> AsyncGenerator[None, None]:
        """流式处理路径（洋葱模型）"""
        # 前置处理
        event.result_content_type = "streaming"
        yield  # 暂停点：前置处理完成，后续 Stage 可介入

        # 后置处理：流式完成
        event.result_content_type = "streaming_finish"
        self._save_context(event, event.reply)

    def _get_history(self, event: PipelineEvent) -> list:
        """获取对话历史"""
        conv_id = event.metadata.get("conversation_id")
        if conv_id:
            from arh.data.conversation import conversation_manager
            return conversation_manager.get_history(conv_id, max_turns=5)
        else:
            from arh.interaction.context import context_manager
            ctx = context_manager.get_or_create(
                event.message.user_id,
                event.message.chat_id,
                event.message.channel,
            )
            return ctx.get_messages(max_turns=5)

    def _build_system_prompt(self, event: PipelineEvent) -> str:
        """构建 system prompt"""
        from arh.llm.prompt import PromptTemplates
        system_prompt = event.metadata.get("system_prompt", PromptTemplates.SYSTEM_PROMPT)
        memory_context = event.metadata.get("memory_context", "")
        if memory_context:
            system_prompt = f"{system_prompt}\n\n{memory_context}"
        return system_prompt

    def _save_context(self, event: PipelineEvent, reply_content: str) -> None:
        """保存上下文"""
        conv_id = event.metadata.get("conversation_id")
        if conv_id:
            from arh.data.conversation import conversation_manager
            conversation_manager.add_message(conv_id, "user", event.message.content)
            if reply_content:
                conversation_manager.add_message(conv_id, "assistant", reply_content)
        else:
            from arh.interaction.context import context_manager
            ctx = context_manager.get_or_create(
                event.message.user_id,
                event.message.chat_id,
                event.message.channel,
            )
            ctx.add_message("user", event.message.content)
            if reply_content:
                ctx.add_message("assistant", reply_content)


class FormatStage(BaseStage):
    """回复格式化 Stage"""

    async def process(self, event: PipelineEvent) -> bool:
        if event.reply is None and (event.reply_chain is None or event.reply_chain.is_empty()):
            event.set_reply("抱歉，我无法处理你的请求。输入 /help 查看可用指令。")
        return True


class RespondStage(BaseStage):
    """发送回复 Stage

    支持分段回复：如果 metadata 中包含 segmented_reply，
    则按分段间隔逐段发送。
    """

    def __init__(self, adapters: Dict[str, Any] = None):
        self._adapters = adapters or {}

    def set_adapters(self, adapters: Dict[str, Any]) -> None:
        self._adapters = adapters

    async def process(self, event: PipelineEvent) -> bool:
        reply_text = event.reply_text
        if not reply_text or event.message.channel not in self._adapters:
            return True

        import asyncio
        import random
        from arh.gateway.base import OutboundMixin, StreamingMixin

        adapter = self._adapters[event.message.channel]

        if event.result_content_type == "streaming" and isinstance(adapter, StreamingMixin):
            # 流式回复由 LLMChatStage + StreamingMixin 直接处理
            pass
        elif isinstance(adapter, OutboundMixin):
            # 分段回复
            segments = event.metadata.get("segmented_reply")
            if segments and len(segments) > 1:
                interval = event.metadata.get(
                    "segmented_reply_interval", [1.5, 3.5]
                )
                for i, segment in enumerate(segments):
                    await adapter.send_message(event.message.chat_id, segment)
                    if i < len(segments) - 1:
                        delay = random.uniform(interval[0], interval[1])
                        await asyncio.sleep(delay)
            else:
                await adapter.send_message(event.message.chat_id, reply_text)
        return True


def create_default_pipeline() -> Pipeline:
    """创建默认 Pipeline（8 阶段，保持向后兼容）

    完整 10 阶段 Pipeline 在各模块就绪后通过 create_full_pipeline() 创建。
    """
    pipeline = Pipeline()
    pipeline.add_stage(WhitelistCheckStage())
    pipeline.add_stage(RateLimitStage())
    pipeline.add_stage(NLUStage())
    pipeline.add_stage(PluginDispatchStage())
    pipeline.add_stage(IntentHandleStage())
    pipeline.add_stage(LLMChatStage())
    pipeline.add_stage(FormatStage())
    pipeline.add_stage(RespondStage())
    return pipeline


def create_full_pipeline(
    adapters: Dict[str, Any] = None,
    interaction_config: Any = None,
    bot_user_id: str = "",
) -> Pipeline:
    """创建完整 10 阶段 Pipeline

    对标 AstrBot 的 9 阶段 + 新增 MemoryInject：

    1. WakingCheckStage        - 唤醒检查
    2. WhitelistCheckStage     - 白名单检查
    3. RateLimitStage          - 频率限制
    4. NLUStage                - 自然语言理解
    5. PluginDispatchStage     - 插件消息分发
    6. IntentHandleStage       - 意图处理
    7. MemoryInjectStage       - 记忆注入
    8. LLMChatStage            - LLM 对话
    9. ResultDecorateStage     - 结果装饰
    10. RespondStage           - 发送回复
    """
    from arh.core.pipeline.waking_check import WakingCheckStage
    from arh.core.pipeline.result_decorate import ResultDecorateStage

    pipeline = Pipeline()

    # 1. WakingCheck
    wake_prefix = ["/"]
    friend_auto_wake = True
    if interaction_config:
        wake_prefix = getattr(interaction_config, "wake_prefix", ["/"])
        friend_auto_wake = getattr(interaction_config, "friend_auto_wake", True)
    pipeline.add_stage(WakingCheckStage(
        wake_prefix=wake_prefix,
        friend_auto_wake=friend_auto_wake,
        bot_user_id=bot_user_id,
    ))

    # 2. WhitelistCheck
    pipeline.add_stage(WhitelistCheckStage())

    # 3. RateLimit
    pipeline.add_stage(RateLimitStage())

    # 4. NLU
    pipeline.add_stage(NLUStage())

    # 5. PluginDispatch
    pipeline.add_stage(PluginDispatchStage())

    # 6. IntentHandle
    pipeline.add_stage(IntentHandleStage())

    # 7. MemoryInject
    from arh.core.pipeline.memory_inject import MemoryInjectStage
    pipeline.add_stage(MemoryInjectStage())

    # 8. LLMChat
    pipeline.add_stage(LLMChatStage())

    # 9. ResultDecorate
    reply_prefix = ""
    reply_with_mention = False
    reply_with_quote = False
    segmented_reply_enabled = False
    segmented_reply_words_threshold = 150
    segmented_reply_interval = [1.5, 3.5]
    if interaction_config:
        reply_prefix = getattr(interaction_config, "reply_prefix", "")
        reply_with_mention = getattr(interaction_config, "reply_with_mention", False)
        reply_with_quote = getattr(interaction_config, "reply_with_quote", False)
        segmented_reply_enabled = getattr(interaction_config, "segmented_reply_enabled", False)
        segmented_reply_words_threshold = getattr(interaction_config, "segmented_reply_words_threshold", 150)
        segmented_reply_interval = getattr(interaction_config, "segmented_reply_interval", [1.5, 3.5])
    pipeline.add_stage(ResultDecorateStage(
        reply_prefix=reply_prefix,
        reply_with_mention=reply_with_mention,
        reply_with_quote=reply_with_quote,
        segmented_reply_enabled=segmented_reply_enabled,
        segmented_reply_words_threshold=segmented_reply_words_threshold,
        segmented_reply_interval=segmented_reply_interval,
    ))

    # 10. Respond
    pipeline.add_stage(RespondStage(adapters=adapters))

    return pipeline
