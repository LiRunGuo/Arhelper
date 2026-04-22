"""
WakingCheckStage — 唤醒检查

参考 AstrBot 的 WakingCheck Stage，判断消息是否需要机器人响应。

唤醒条件（优先级从高到低）：
1. @机器人 被提及时
2. 消息以 wake_prefix（如 /）开头
3. 回复机器人的消息
4. 私聊自动唤醒（默认开启）
5. 插件命令匹配（如有插件 handler 命中，视为唤醒）

配置项（InteractionConfig）：
- wake_prefix: List[str] = ["/"]  — 唤醒前缀
- friend_auto_wake: bool = True   — 私聊自动唤醒
- ignore_at_all: bool = False     — 忽略@全体
"""

from arh.core.logger import get_logger
from arh.core.pipeline import BaseStage, PipelineEvent
from arh.gateway.base import UnifiedMessage

logger = get_logger(__name__)


class WakingCheckStage(BaseStage):
    """唤醒检查 Stage

    判断消息是否满足唤醒条件，设置 event.is_wake 标记。
    未被唤醒的消息将被中断传播（跳过后续处理）。
    """

    def __init__(
        self,
        wake_prefix: list = None,
        friend_auto_wake: bool = True,
        ignore_at_all: bool = False,
        bot_user_id: str = "",
    ):
        self.wake_prefix = wake_prefix or ["/"]
        self.friend_auto_wake = friend_auto_wake
        self.ignore_at_all = ignore_at_all
        self.bot_user_id = bot_user_id

    async def process(self, event: PipelineEvent) -> bool:
        msg = event.message
        is_wake = False
        wake_reason = ""

        # 1. @机器人 被提及时
        if msg.at_user_ids and self.bot_user_id:
            if self.ignore_at_all and "all" in msg.at_user_ids:
                # 忽略@全体
                pass
            elif self.bot_user_id in msg.at_user_ids:
                is_wake = True
                wake_reason = "at_mention"

        # 2. 消息以 wake_prefix 开头
        if not is_wake:
            for prefix in self.wake_prefix:
                if msg.content.startswith(prefix):
                    is_wake = True
                    wake_reason = "wake_prefix"
                    msg.wake_prefix = prefix
                    break

        # 3. 回复机器人的消息
        if not is_wake and msg.is_reply_to_bot:
            is_wake = True
            wake_reason = "reply_to_bot"

        # 4. 私聊自动唤醒
        if not is_wake and self.friend_auto_wake and not msg.is_group:
            is_wake = True
            wake_reason = "dm_auto_wake"

        event.is_wake = is_wake
        if is_wake:
            logger.debug(f"消息唤醒: 原因={wake_reason}, 来源={msg.unified_msg_origin}")
            # 如果是通过唤醒前缀唤醒，剥离前缀内容
            if wake_reason == "wake_prefix" and msg.wake_prefix:
                stripped = msg.content[len(msg.wake_prefix):].lstrip()
                event.metadata["original_content"] = msg.content
                event.metadata["stripped_content"] = stripped
        else:
            logger.debug(f"消息未唤醒，跳过处理: {msg.unified_msg_origin}")
            event.stop_propagation = True
            return False

        return True
