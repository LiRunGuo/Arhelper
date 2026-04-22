"""
自然语言理解/指令解析模块

解析用户输入，识别意图和提取参数，
支持指令模式和自然语言模式。
"""

import re
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from arh.core.config import get_config
from arh.core.logger import get_logger

logger = get_logger(__name__)


class Intent(str, Enum):
    """用户意图枚举"""
    UNKNOWN = "unknown"
    HELP = "help"
    SEARCH_PAPER = "search_paper"
    RECOMMEND_PAPER = "recommend_paper"
    ANALYZE_PAPER = "analyze_paper"
    TOPIC_RESEARCH = "topic_research"
    TREND_ANALYSIS = "trend_analysis"
    DAILY_PUSH = "daily_push"
    FAVORITE = "favorite"
    SET_CONFIG = "set_config"
    CHAT = "chat"  # 通用对话


class ParsedIntent:
    """解析后的意图"""

    def __init__(
        self,
        intent: Intent,
        params: Optional[Dict[str, Any]] = None,
        confidence: float = 1.0,
    ):
        self.intent = intent
        self.params = params or {}
        self.confidence = confidence


class NLU:
    """自然语言理解引擎

    支持两种解析模式：
    1. 指令模式：以指令前缀开头（如 /help, /search NLP）
    2. 自然语言模式：通过关键词匹配和 LLM 辅助识别意图
    """

    # 指令映射表
    COMMAND_MAP = {
        "help": Intent.HELP,
        "搜索": Intent.SEARCH_PAPER,
        "search": Intent.SEARCH_PAPER,
        "推荐": Intent.RECOMMEND_PAPER,
        "recommend": Intent.RECOMMEND_PAPER,
        "解析": Intent.ANALYZE_PAPER,
        "analyze": Intent.ANALYZE_PAPER,
        "选题": Intent.TOPIC_RESEARCH,
        "topic": Intent.TOPIC_RESEARCH,
        "趋势": Intent.TREND_ANALYSIS,
        "trend": Intent.TREND_ANALYSIS,
        "推送": Intent.DAILY_PUSH,
        "daily": Intent.DAILY_PUSH,
        "收藏": Intent.FAVORITE,
        "favorite": Intent.FAVORITE,
        "配置": Intent.SET_CONFIG,
        "config": Intent.SET_CONFIG,
    }

    def __init__(self):
        self.command_prefix = get_config().command_prefix

    def parse(self, text: str) -> ParsedIntent:
        """解析用户输入

        Args:
            text: 用户输入文本

        Returns:
            ParsedIntent 对象
        """
        text = text.strip()
        if not text:
            return ParsedIntent(Intent.UNKNOWN)

        # 指令模式
        if text.startswith(self.command_prefix):
            return self._parse_command(text[len(self.command_prefix):])

        # 自然语言模式
        return self._parse_natural_language(text)

    def _parse_command(self, text: str) -> ParsedIntent:
        """解析指令"""
        parts = text.split(maxsplit=1)
        cmd = parts[0].lower()
        args = parts[1] if len(parts) > 1 else ""

        intent = self.COMMAND_MAP.get(cmd, Intent.UNKNOWN)
        params = {"raw_args": args}

        # 参数提取
        if intent == Intent.SEARCH_PAPER:
            params["query"] = args
        elif intent == Intent.ANALYZE_PAPER:
            params["paper_url"] = args
        elif intent == Intent.TOPIC_RESEARCH:
            params["topic"] = args

        return ParsedIntent(intent=intent, params=params)

    def _parse_natural_language(self, text: str) -> ParsedIntent:
        """自然语言意图识别（基于关键词匹配）"""
        text_lower = text.lower()

        # 关键词 -> 意图映射
        patterns = [
            (r"(推荐|recommend).*(论文|paper)", Intent.RECOMMEND_PAPER),
            (r"(搜索|搜索|查找|find|search).*(论文|paper|文章)", Intent.SEARCH_PAPER),
            (r"(解析|分析|解读|analyze).*(论文|paper)", Intent.ANALYZE_PAPER),
            (r"(选题|研究方向|topic)", Intent.TOPIC_RESEARCH),
            (r"(趋势|热点|动态|trend)", Intent.TREND_ANALYSIS),
            (r"(推送|每日|daily|日报)", Intent.DAILY_PUSH),
            (r"(收藏|favorite|保存)", Intent.FAVORITE),
            (r"(帮助|help|怎么用|功能)", Intent.HELP),
        ]

        for pattern, intent in patterns:
            if re.search(pattern, text_lower):
                params = {"raw_text": text}
                if intent == Intent.TOPIC_RESEARCH:
                    # 尝试提取选题方向
                    params["topic"] = text
                elif intent == Intent.SEARCH_PAPER:
                    params["query"] = text
                return ParsedIntent(intent=intent, params=params, confidence=0.8)

        # 未匹配到特定意图，作为通用对话处理
        return ParsedIntent(intent=Intent.CHAT, params={"raw_text": text}, confidence=0.5)


# 全局 NLU 实例
_nlu: Optional[NLU] = None


def get_nlu() -> NLU:
    """获取 NLU 实例"""
    global _nlu
    if _nlu is None:
        _nlu = NLU()
    return _nlu
