"""
PreDispatchHook — LLM call前's短路钩子

in dispatch_stream 把消息发给 LLM 之前，先尝试用更便宜's方式直接给出答案：

1. PluginShortCircuit  — 插件 handler 直接命中，return reply
2. IntentShortCircuit  — NLU parse出明确意图（搜论文/分析/趋势），call业务module直接给结果

这isfrom原 Pipeline 's PluginDispatchStage / NLUStage / IntentHandleStage 迁移而来。
原 Pipeline 仅服务于非流式 dispatch()，对实际用户使用's流式path（dispatch_stream）完全无效。
本module把它们提升为流式path's一等公民。

设计：
- 每个 Hook is async function `(message, session) -> Optional[str]`
  - return str → 短路命中，dispatch_stream 直接 yield TextComplete + StreamEnd
  - return None → not命中，continue走 LLM path
- Hook 之间按注册顺序短路（第一个命中就停）
- exception被吞，仅记log（hook not应阻塞主流程）
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable, List, Optional

from arh.core.logger import get_logger
from arh.gateway.base import UnifiedMessage

logger = get_logger(__name__)


PreDispatchHook = Callable[[UnifiedMessage, Any], Awaitable[Optional[str]]]


# ---- 内置 Hook 实现 ----

async def plugin_dispatch_hook(message: UnifiedMessage, session: Any) -> Optional[str]:
    """让 plugins 看一眼这条消息，命中就直接回复。

    迁移自旧 Pipeline 's PluginDispatchStage。
    """
    try:
        from arh.core.plugin import plugin_loader
    except ImportError:
        return None

    message_dict = {
        "channel": message.channel,
        "user_id": message.user_id,
        "chat_id": message.chat_id,
        "content": message.content,
        "is_group": message.is_group,
        "message_id": message.message_id,
    }
    try:
        return await plugin_loader.dispatch_message(message_dict)
    except Exception as e:
        logger.warning(f"[PreDispatch.plugin] exception被吞: {e}")
        return None


async def intent_handle_hook(message: UnifiedMessage, session: Any) -> Optional[str]:
    """NLU + IntentHandle 短路：清晰's科研意图直接走业务module。

    迁移自旧 Pipeline 's NLUStage + IntentHandleStage。

    仅when NLU 置信度高（>= 0.7）且意图in已知columntable里时短路；
    not则交给 LLM process（CHAT 意图永远not短路）。
    """
    try:
        from arh.interaction.nlu import get_nlu, Intent
    except ImportError:
        return None

    try:
        intent = get_nlu().parse(message.content)
    except Exception as e:
        logger.warning(f"[PreDispatch.intent] NLU failed: {e}")
        return None

    if intent is None or intent.confidence < 0.7:
        return None

    try:
        if intent.intent == Intent.SEARCH_PAPER:
            query = intent.params.get("query", "")
            if not query:
                return "请提供search关key词。"
            from arh.research.recommender import recommender
            results = await recommender.recommend_papers(query=query)
            return _format_search_results(query, results)

        if intent.intent == Intent.TOPIC_RESEARCH:
            topic = intent.params.get("topic", "")
            if not topic:
                return "请提供选题方向。"
            from arh.research.advisor import topic_advisor
            return await topic_advisor.suggest(topic)

        if intent.intent == Intent.ANALYZE_PAPER:
            url = intent.params.get("paper_url", "")
            if not url:
                return "请提供论文链接。"
            from arh.research.analyzer import paper_analyzer
            return await paper_analyzer.analyze(url)

        if intent.intent == Intent.TREND_ANALYSIS:
            field = (
                intent.params.get("raw_args", "")
                or intent.params.get("raw_text", "")
            )
            if not field:
                return "请提供领域。"
            from arh.research.tracker import trend_tracker
            return await trend_tracker.analyze_trend(field)
    except Exception as e:
        logger.warning(
            f"[PreDispatch.intent] {intent.intent.value} processexception: {e}",
            exc_info=True,
        )
        # exception时not短路，让 LLM 兜底process
        return None

    return None


def _format_search_results(query: str, results: list) -> str:
    if not results:
        return f"未找towith「{query}」相关's论文。建议尝试更具体's关key词，如英文术语。"
    parts = [f"search「{query}」's结果（共 {len(results)} 篇）："]
    for i, r in enumerate(results, 1):
        title = r.get("title", "无title")
        url = r.get("url", "")
        authors = r.get("authors", []) or []
        published = r.get("published", "")
        abstract = r.get("abstract", "")
        source = r.get("source", "")
        parts.append(f"\n{i}. {title}")
        if authors:
            shown = ", ".join(authors[:3])
            if len(authors) > 3:
                shown += " 等"
            parts.append(f"   author: {shown}")
        if published:
            parts.append(f"   发布: {published[:10]}")
        if url:
            parts.append(f"   链接: {url}")
        if abstract:
            short = abstract[:200] + "..." if len(abstract) > 200 else abstract
            parts.append(f"   摘要: {short}")
        if source == "arxiv_live":
            parts.append("   [实时search结果]")
    return "\n".join(parts)


# ---- 默认 Hook 链 + 注册 API ----

_default_hooks: List[PreDispatchHook] = [
    plugin_dispatch_hook,
    intent_handle_hook,
]


def get_default_hooks() -> List[PreDispatchHook]:
    """get默认短路 hook 链（按顺序）。

    call方拿to'sis引用，可以 `.append(my_hook)` 自定义扩展。
    Runtime start时read一次，之后修改not会生效。
    """
    return _default_hooks


async def run_hooks(
    hooks: List[PreDispatchHook],
    message: UnifiedMessage,
    session: Any,
) -> Optional[str]:
    """按顺序跑 hook 链，第一个return非 None 's即短路 reply。

    hook exception会被吞掉（已经in每个 hook 内部 catch），保证主流程稳健。
    """
    for hook in hooks:
        try:
            result = await hook(message, session)
        except Exception as e:
            logger.warning(f"[PreDispatch] hook {hook.__name__} 抛exception: {e}")
            continue
        if result is not None:
            logger.info(
                f"[PreDispatch] hook {hook.__name__} 命中短路 "
                f"(reply={len(result)}字)"
            )
            return result
    return None
