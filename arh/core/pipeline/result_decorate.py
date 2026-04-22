"""
ResultDecorateStage — 结果装饰（洋葱模型）

参考 AstrBot 的 ResultDecorateStage，使用 AsyncGenerator yield 实现洋葱模型：
- 前置处理（yield 前）：触发 on_decorating_result 事件钩子
- 后置处理（yield 后）：添加回复前缀、@提及、引用回复

功能列表：
- 回复前缀 (reply_prefix)
- @提及回复 (reply_with_mention)
- 引用回复 (reply_with_quote)
- 分段回复 (segmented_reply)：按标点拆分长文本，每段间隔发送
- TTS 钩子（预留接口，可由插件实现）
"""

import asyncio
import re
from collections.abc import AsyncGenerator
from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger
from arh.core.pipeline import BaseStage, PipelineEvent
from arh.gateway.message_components import MessageChain

logger = get_logger(__name__)


class ResultDecorateStage(BaseStage):
    """结果装饰 Stage（洋葱模型）

    在 yield 前触发装饰事件钩子，在 yield 后执行实际的回复装饰。
    这样后续 Stage（如 RespondStage）可以在装饰前和装饰后分别介入。
    """

    def __init__(
        self,
        reply_prefix: str = "",
        reply_with_mention: bool = False,
        reply_with_quote: bool = False,
        segmented_reply_enabled: bool = False,
        segmented_reply_words_threshold: int = 150,
        segmented_reply_interval: List[float] = None,
    ):
        self.reply_prefix = reply_prefix
        self.reply_with_mention = reply_with_mention
        self.reply_with_quote = reply_with_quote
        self.segmented_reply_enabled = segmented_reply_enabled
        self.segmented_reply_words_threshold = segmented_reply_words_threshold
        self.segmented_reply_interval = segmented_reply_interval or [1.5, 3.5]

    async def process(self, event: PipelineEvent) -> AsyncGenerator[None, None]:
        """洋葱模型处理：前置 → yield → 后置"""

        # === 前置处理 ===
        # 触发 on_decorating_result 事件钩子（可供插件监听和修改回复）
        event.metadata["on_decorating_result"] = True
        logger.debug("ResultDecorateStage: 前置处理 — 触发装饰事件钩子")

        # yield 暂停点：让后续 Stage 执行
        yield

        # === 后置处理 ===
        # 所有后续 Stage 执行完毕后，对回复进行装饰
        logger.debug("ResultDecorateStage: 后置处理 — 执行回复装饰")

        reply_text = event.reply_text
        if not reply_text:
            return

        # 1. 回复前缀
        if self.reply_prefix:
            reply_text = f"{self.reply_prefix}{reply_text}"

        # 2. @提及回复
        if self.reply_with_mention and event.message.at_user_ids:
            # 回复时 @发送者（而非机器人自己）
            sender = event.message.user_id
            reply_text = f"@{sender} {reply_text}"

        # 3. 引用回复
        if self.reply_with_quote and event.message.reply_to:
            event.metadata["reply_to_message_id"] = event.message.reply_to

        # 4. 分段回复（默认关闭，科研场景下论文摘要不宜被拆散）
        if self.segmented_reply_enabled and len(reply_text) > self.segmented_reply_words_threshold:
            segments = self._split_reply(reply_text)
            event.metadata["segmented_reply"] = segments
            event.metadata["segmented_reply_interval"] = self.segmented_reply_interval

        # 更新回复
        event.set_reply(reply_text)

    def _split_reply(self, text: str) -> List[str]:
        """将长文本按标点分段

        按中文句号、问号、感叹号、英文句号等标点拆分，
        每段尽量不超过 threshold 字数。
        """
        # 按句末标点拆分
        sentences = re.split(r'(?<=[。！？.!?\n])', text)
        sentences = [s for s in sentences if s.strip()]

        if not sentences:
            return [text]

        # 合并短句
        segments = []
        current = ""
        for sent in sentences:
            if len(current) + len(sent) > self.segmented_reply_words_threshold and current:
                segments.append(current)
                current = sent
            else:
                current += sent

        if current:
            segments.append(current)

        return segments if len(segments) > 1 else [text]
