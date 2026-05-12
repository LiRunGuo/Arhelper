"""
研究推荐tool

提供选题建议、趋势分析and研究None白点识别。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)


_DESC = (
    "Provide research topic suggestions, trend analysis and research gap identification.\n"
    "Use when user needs topic guidance, research direction suggestions, or understanding research gaps in a field.\n"
)


class RecommendTool(BaseTool):
    concurrency_class = "parallel_safe"

    """研究推荐tool

    提供选题建议、趋势分析and研究None白点识别。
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
                    "description": "Operation type: suggest (topic suggestion), trend (trend analysis), gap (gap identification), report (survey report)",
                    "enum": ["suggest", "trend", "gap", "report"],
                },
                "topic": {
                    "type": "string",
                    "description": "Research direction or topic",
                },
                "field": {
                    "type": "string",
                    "description": "Subfield (optional)",
                },
            },
            "required": ["action", "topic"],
        }

    def get_timeout(self) -> float:
        return 90.0

    def get_display_summary(self) -> str:
        return "科研选题/趋势/None白点分析"

    async def execute(self, **kwargs) -> ToolResult:
        action = self._require_str(kwargs, "action", "action")
        topic = self._require_str(kwargs, "topic", "topic")
        field = self._optional_str(kwargs, "field")

        valid_actions = {"suggest", "trend", "gap", "report"}
        if action not in valid_actions:
            return ToolResult.input_error(
                f"Unsupported action: '{action}'. Valid actions: {', '.join(sorted(valid_actions))}",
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
            logger.error(f"研究推荐toolexecutefailed: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))
