"""
信息自动分类模块

对爬取的信息进行一级分类（类型）和二级分类（AI细分领域）。
"""

from typing import Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


class Classifier:
    """信息分类器

    一级分类：按信息类型（paper / model / project / trend）
    二级分类：按 AI 细分领域（NLP / CV / 强化学习 / 大语言模型 / 语音识别 / 多模态 / 其他）
    """

    # 领域关键词映射
    DOMAIN_KEYWORDS: Dict[str, List[str]] = {
        "NLP": [
            "nlp", "natural language", "text", "bert", "gpt", "transformer",
            "tokeniz", "sentiment", "ner", "machine translation", "问答",
            "文本分类", "语言模型", "对话",
        ],
        "CV": [
            "cv", "computer vision", "image", "video", "yolo", "resnet",
            "object detection", "segmentation", "recognition", "视觉",
            "目标检测", "图像分类", "人脸",
        ],
        "大语言模型": [
            "llm", "large language model", "gpt-4", "chatgpt", "llama",
            "大模型", "大语言", "语言模型", "instruction tuning",
            "rlhf", "alignment",
        ],
        "强化学习": [
            "reinforcement learning", "rl", "reward", "policy", "q-learning",
            "强化学习", "策略梯度", "ppo", "dqn",
        ],
        "语音识别": [
            "speech", "asr", "tts", "voice", "audio", "whisper",
            "语音识别", "语音合成", "说话人",
        ],
        "多模态": [
            "multimodal", "vision-language", "clip", "vlm",
            "多模态", "视觉语言", "图文",
        ],
    }

    def classify_domain(self, title: str, abstract: str = "") -> str:
        """对信息进行二级领域分类

        Args:
            title: 标题
            abstract: 摘要

        Returns:
            领域名称
        """
        text = f"{title} {abstract}".lower()
        scores: Dict[str, int] = {}

        for domain, keywords in self.DOMAIN_KEYWORDS.items():
            score = sum(1 for kw in keywords if kw.lower() in text)
            if score > 0:
                scores[domain] = score

        if not scores:
            return "其他"

        return max(scores, key=scores.get)  # type: ignore


# 全局分类器实例
classifier = Classifier()
