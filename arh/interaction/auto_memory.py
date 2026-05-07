"""
AutoMemoryExtractor — 自动记忆提取

每 N 轮对话自动提取值得记忆的信息，保存到 PersistentMemory。

提取规则：
1. 用户偏好：检测"我喜欢..."、"我偏好..."等表达
2. 研究方向：检测"我研究..."、"我的领域是..."等表达
3. 项目信息：检测"我在做..."、"我的项目..."等表达
4. 重要决策：检测"我决定..."、"以后请..."等表达

触发条件：
- 每隔 N 轮对话检查一次（默认 5 轮）
- 或当检测到明确的记忆触发词时立即提取
"""

import re
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from arh.core.logger import get_logger

logger = get_logger(__name__)

# 记忆触发模式
MEMORY_PATTERNS = [
    # (category, pattern, template)
    ("preference", r"我(?:喜欢|偏好|倾向于|更喜欢|偏好于)(.+?)(?:[。，！？\n]|$)", "偏好: {0}"),
    ("preference", r"我(?:不喜欢|讨厌|不想要)(.+?)(?:[。，！？\n]|$)", "不喜欢: {0}"),
    ("research", r"我(?:研究|专注于|从事|做)(?:的领域(?:是|为)?)?(.+?)(?:[。，！？\n]|$)", "研究方向: {0}"),
    ("research", r"我的(?:研究方向|领域|专业)(?:是|为)(.+?)(?:[。，！？\n]|$)", "研究领域: {0}"),
    ("project", r"我(?:在做|正在做|正在开发|在做)(.+?)(?:[。，！？\n]|$)", "当前项目: {0}"),
    ("project", r"我的(?:项目|工作)(?:是|叫)(.+?)(?:[。，！？\n]|$)", "项目: {0}"),
    ("decision", r"我(?:决定|以后请|请以后|以后都)(.+?)(?:[。，！？\n]|$)", "决策: {0}"),
    ("identity", r"我(?:是|是一名|作为一个)(.+?)(?:[。，！？\n]|$)", "身份: {0}"),
]


@dataclass
class ExtractedMemory:
    """提取的记忆条目"""
    category: str
    content: str
    source_message: str
    confidence: float = 1.0


class AutoMemoryExtractor:
    """自动记忆提取器

    从对话中自动提取值得记忆的信息。
    """

    def __init__(self, check_interval: int = 5):
        self.check_interval = check_interval
        self._turn_counter: Dict[str, int] = {}  # session_id → turn count

    def should_check(self, session_id: str) -> bool:
        """是否应该检查记忆提取"""
        count = self._turn_counter.get(session_id, 0) + 1
        self._turn_counter[session_id] = count

        if count % self.check_interval == 0:
            return True

        # 即使未到间隔，也检查是否有明确的记忆触发词
        return False  # 明确触发在 extract_from_message 中处理

    def extract_from_message(self, message: str) -> List[ExtractedMemory]:
        """从用户消息中提取记忆

        Args:
            message: 用户消息文本

        Returns:
            提取到的记忆列表
        """
        memories = []

        for category, pattern, template in MEMORY_PATTERNS:
            matches = re.finditer(pattern, message)
            for match in matches:
                extracted = match.group(1).strip()
                if extracted and len(extracted) >= 2:
                    content = template.format(extracted)
                    memories.append(ExtractedMemory(
                        category=category,
                        content=content,
                        source_message=message[:100],
                        confidence=0.8,
                    ))

        return memories

    def save_memories(self, user_id: str, memories: List[ExtractedMemory]) -> int:
        """保存提取的记忆到 PersistentMemory

        Args:
            user_id: 用户 ID
            memories: 提取的记忆列表

        Returns:
            保存的记忆数量
        """
        if not memories:
            return 0

        from arh.interaction.memory import MemoryEntry, MemoryType, memory_manager

        saved = 0
        for mem in memories:
            try:
                user_memory = memory_manager.get_user_memory(user_id)
                category_map = {
                    "preference": MemoryType.FEEDBACK,
                    "research": MemoryType.PROJECT,
                    "project": MemoryType.PROJECT,
                    "decision": MemoryType.FEEDBACK,
                    "identity": MemoryType.USER,
                }
                entry = MemoryEntry(
                    name=f"{mem.category}_{int(time.time())}",
                    description=mem.content[:100],
                    type=category_map.get(mem.category, MemoryType.USER),
                    content=mem.content,
                )
                user_memory.save(entry)
                saved += 1
                logger.debug(f"自动记忆保存: [{mem.category}] {mem.content}")
            except Exception as e:
                logger.warning(f"保存记忆失败: {e}")

        return saved

    def process_turn(self, session_id: str, user_id: str, user_message: str) -> int:
        """处理一轮对话，检查并提取记忆

        Args:
            session_id: 会话 ID
            user_id: 用户 ID
            user_message: 用户消息

        Returns:
            本轮保存的记忆数量
        """
        # 先尝试提取（无论是否到间隔）
        memories = self.extract_from_message(user_message)

        if not memories:
            # 没有明确触发，只在间隔时做更宽泛的提取
            self.should_check(session_id)
            return 0

        # 有明确触发，立即保存
        return self.save_memories(user_id, memories)


# 全局单例
auto_memory_extractor = AutoMemoryExtractor()
