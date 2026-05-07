"""
AutoMemoryExtractor — 自动记忆提取

每 N 轮对话自动提取值得记忆的信息，保存到 PersistentMemory。

提取规则（两层）：
1. Regex 快速匹配：检测"我喜欢..."、"我偏好..."等明确表达（实时，每条消息）
2. LLM 语义提取：间隔 N 轮后，让 LLM 判断近期对话中哪些信息值得长期记住

触发条件：
- Regex：每条用户消息实时匹配
- LLM：每隔 N 轮对话检查一次（默认 10 轮），且 provider 可用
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

    def __init__(self, check_interval: int = 5, llm_interval: int = 10):
        self.check_interval = check_interval
        self.llm_interval = llm_interval  # LLM 语义提取的间隔（更稀疏）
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
        # 先尝试 regex 快速提取（无论是否到间隔）
        memories = self.extract_from_message(user_message)

        if memories:
            # 有明确触发，立即保存
            return self.save_memories(user_id, memories)

        # 没有明确触发，只在间隔时做更宽泛的提取
        self.should_check(session_id)
        return 0

    async def extract_with_llm(
        self,
        recent_messages: List[Dict[str, str]],
        provider,
    ) -> List[ExtractedMemory]:
        """用 LLM 做语义级别的记忆提取

        当 regex 规则无法覆盖时，让 LLM 判断近期对话中哪些信息值得长期记住。
        例如：用户多次提到某个概念、隐式表达偏好、做出重要选择等。

        Args:
            recent_messages: 近期对话（[{role, content}]，最多 10 条）
            provider: LLM provider

        Returns:
            提取到的记忆列表
        """
        if provider is None or not recent_messages:
            return []

        # 构造对话摘要（控制长度）
        lines = []
        for msg in recent_messages[-10:]:
            role = msg.get("role", "user")
            content = msg.get("content", "")[:300]
            if role == "user" and content:
                lines.append(f"用户: {content}")
            elif role == "assistant" and content:
                lines.append(f"助手: {content[:200]}")
        if not lines:
            return []

        conversation_text = "\n".join(lines)

        system_prompt = (
            "你是一个记忆提取器。分析以下对话片段，提取出值得长期记住的信息。\n"
            "只提取用户相关的信息（偏好、研究方向、项目、重要决策、身份等）。\n"
            "如果没有值得记住的信息，返回空列表。\n\n"
            "输出格式（每行一条，JSON 数组）：\n"
            '[{"category": "preference|research|project|decision|identity", "content": "具体内容"}]\n\n'
            "严格要求：\n"
            "1. 只输出 JSON 数组，不要任何解释\n"
            "2. 如果没有值得记住的，输出 []\n"
            "3. 每条内容简洁（≤50字），不要复述对话\n"
            "4. 不要提取助手说的话或常识性信息"
        )

        user_prompt = f"对话片段：\n{conversation_text}"

        try:
            import json as _json
            response = await provider.chat(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.1,
            )
            raw = (response.content or "").strip()
            # 去掉 markdown 代码块
            raw = re.sub(r"^```(?:json)?\s*\n?", "", raw)
            raw = re.sub(r"\n?```\s*$", "", raw).strip()

            items = _json.loads(raw)
            if not isinstance(items, list):
                return []

            memories = []
            for item in items[:5]:  # 最多 5 条
                if not isinstance(item, dict):
                    continue
                cat = item.get("category", "preference")
                content = item.get("content", "")
                if content and len(content) >= 2:
                    memories.append(ExtractedMemory(
                        category=cat if cat in ("preference", "research", "project", "decision", "identity") else "preference",
                        content=content,
                        source_message="(LLM语义提取)",
                        confidence=0.6,  # LLM 提取的置信度低于 regex
                    ))
            return memories
        except Exception as e:
            logger.debug(f"LLM 语义记忆提取失败: {e}")
            return []

    async def process_turn_with_llm(
        self,
        session_id: str,
        user_id: str,
        user_message: str,
        recent_messages: Optional[List[Dict[str, str]]] = None,
        provider=None,
    ) -> int:
        """处理一轮对话，先 regex 快速匹配，间隔到了再做 LLM 语义提取

        Args:
            session_id: 会话 ID
            user_id: 用户 ID
            user_message: 用户消息
            recent_messages: 近期对话（用于 LLM 提取）
            provider: LLM provider（用于语义提取，可选）

        Returns:
            本轮保存的记忆数量
        """
        # 1. Regex 快速匹配
        saved = self.process_turn(session_id, user_id, user_message)
        if saved > 0:
            return saved

        # 2. 间隔到了且 provider 可用 → LLM 语义提取
        count = self._turn_counter.get(session_id, 0)
        if (count % self.llm_interval == 0
                and provider is not None
                and recent_messages):
            llm_memories = await self.extract_with_llm(recent_messages, provider)
            if llm_memories:
                return self.save_memories(user_id, llm_memories)

        return 0


# 全局单例
auto_memory_extractor = AutoMemoryExtractor()
