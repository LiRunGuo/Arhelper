"""
Prompt 模板管理

提供科研助手场景的 Prompt 模板，支持变量替换。
"""

from typing import Dict


class PromptTemplates:
    """Prompt 模板集合"""

    SYSTEM_PROMPT = (
        "你是 AI Research Helper（ARH），一个专业的 AI 科研助手。"
        "你可以帮助学者进行前沿追踪、选题调研、论文推荐、论文解析等工作。"
        "请用简洁专业的中文回答用户的问题。"
    )

    PAPER_SUMMARY = (
        "请对以下论文摘要进行精简摘要（100字以内），提炼：研究目的、核心方法、主要成果。\n\n"
        "标题：{title}\n摘要：{abstract}"
    )

    TOPIC_RESEARCH = (
        "请分析以下研究方向的研究现状、研究空白和热点难点，给出选题优化建议：\n\n"
        "选题方向：{topic}\n"
        "相关文献信息：{references}"
    )

    RESEARCH_REPORT = (
        "请基于以下信息，生成一份简易调研报告，包含：研究背景、现有成果、存在问题、未来方向。\n\n"
        "选题方向：{topic}\n"
        "相关论文：{papers}\n"
        "相关模型：{models}\n"
        "相关项目：{projects}"
    )

    PAPER_ANALYSIS = (
        "请解析以下论文的核心内容，包含：研究方法、实验设计、实验结果、结论，用通俗易懂的中文表述。\n\n"
        "标题：{title}\n摘要：{abstract}\n正文：{content}"
    )

    TREND_ANALYSIS = (
        "请基于以下近期的论文和项目信息，分析{field}领域的发展趋势，"
        "指出研究热点和技术突破方向。\n\n"
        "近期信息：{data}"
    )

    CLASSIFICATION = (
        "请判断以下内容属于哪个 AI 细分领域，可选项："
        "NLP、CV、强化学习、大语言模型、语音识别、多模态、其他。\n\n"
        "标题：{title}\n描述：{description}"
    )

    @classmethod
    def render(cls, template: str, **kwargs: str) -> str:
        """渲染模板，替换变量"""
        return template.format(**kwargs)
