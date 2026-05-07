"""
研究推荐工具

提供选题建议、趋势分析和研究空白点识别。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = "提供科研选题建议、趋势分析和研究空白点识别。当用户需要选题指导、研究方向建议或了解某个领域的研究空白时使用。"


class RecommendTool(BaseTool):
    concurrency_class = "parallel_safe"

    """研究推荐工具

    提供选题建议、趋势分析和研究空白点识别。
    """

    @property
    def name(self) -> str:
        return "research_recommend"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "操作类型：suggest（选题建议）、trend（趋势分析）、gap（空白点识别）、report（调研报告）",
                    "enum": ["suggest", "trend", "gap", "report"],
                },
                "topic": {
                    "type": "string",
                    "description": "研究方向或选题",
                },
                "field": {
                    "type": "string",
                    "description": "细分领域（可选）",
                },
            },
            "required": ["action", "topic"],
        }

    def get_timeout(self) -> float:
        return 90.0

    def get_display_summary(self) -> str:
        return "科研选题/趋势/空白点分析"

    async def execute(self, **kwargs) -> ToolResult:
        action = self._require_str(kwargs, "action", "操作类型")
        topic = self._require_str(kwargs, "topic", "研究方向")
        field = self._optional_str(kwargs, "field")

        valid_actions = {"suggest", "trend", "gap", "report"}
        if action not in valid_actions:
            return ToolResult.input_error(
                f"不支持的操作类型: {action}，可选: {', '.join(sorted(valid_actions))}",
                param="action",
            )

        try:
            from arh.research.advisor import topic_advisor
            from arh.research.tracker import trend_tracker

            if action == "suggest":
                result = await topic_advisor.suggest(topic)
            elif action == "trend":
                result = await trend_tracker.analyze_trend(topic)
            elif action == "gap":
                result = await topic_advisor.identify_gaps(field or topic)
            elif action == "report":
                result = await topic_advisor.generate_report(topic)

            return ToolResult.ok(output=result)
        except Exception as e:
            logger.error(f"研究推荐工具执行失败: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))
