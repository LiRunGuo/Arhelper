"""
帮助插件

响应用户的帮助请求，返回功能说明。
"""

from typing import Any, Dict, Optional

from arh.core.plugin import BasePlugin
from arh.core.config import get_config
from arh.core.plugin import plugin_loader


class HelpPlugin(BasePlugin):
    name = "help"
    description = "帮助插件，提供 ARH 功能说明"
    author = "ARH Contributors"
    version = "1.0.0"

    async def on_load(self) -> None:
        from arh.core.logger import get_logger
        logger = get_logger(__name__)
        logger.info(f"帮助插件 v{self.version} 已加载")

    async def on_unload(self) -> None:
        from arh.core.logger import get_logger
        logger = get_logger(__name__)
        logger.info(f"帮助插件 v{self.version} 已卸载")

    async def on_message(self, message: Dict[str, Any]) -> Optional[str]:
        from arh.interaction.nlu import Intent, get_nlu

        nlu = get_nlu()
        parsed = nlu.parse(message.get("content", ""))

        if parsed.intent == Intent.HELP:
            config = get_config()
            prefix = config.command_prefix

            help_lines = [
                f"ARH - AI Research Helper 帮助中心",
                f"指令前缀：{prefix}",
                "",
                "可用指令：",
                f"  {prefix}help         - 显示帮助信息",
                f"  {prefix}搜索 <关键词>  - 搜索论文",
                f"  {prefix}推荐 <领域>    - 推荐论文/资源",
                f"  {prefix}解析 <链接>    - 解析论文",
                f"  {prefix}选题 <方向>    - 选题调研",
                f"  {prefix}趋势 <领域>    - 趋势分析",
                f"  {prefix}推送          - 每日推送",
                f"  {prefix}收藏          - 查看收藏",
                "",
                "你也可以直接用自然语言与我对话！",
            ]

            # 列出已加载插件
            if plugin_loader.plugins:
                help_lines.append("")
                help_lines.append("已加载插件：")
                for plugin in plugin_loader.plugins.values():
                    help_lines.append(f"  - {plugin.name}：{plugin.description}")

            return "\n".join(help_lines)

        return None
