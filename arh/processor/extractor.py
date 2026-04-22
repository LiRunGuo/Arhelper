"""
关键词提取模块

基于 LLM 和规则的关键词提取。
"""

from typing import List

from arh.core.logger import get_logger

logger = get_logger(__name__)


class KeywordExtractor:
    """关键词提取器"""

    # AI 领域常见关键词（用于规则匹配）
    AI_KEYWORDS = {
        "deep learning", "machine learning", "neural network",
        "transformer", "attention", "bert", "gpt", "cnn", "rnn",
        "gan", "diffusion", "reinforcement learning", "nlp",
        "computer vision", "representation learning", "self-supervised",
        "contrastive learning", "knowledge distillation", "pruning",
        "quantization", "fine-tuning", "pre-training", "zero-shot",
        "few-shot", "prompt", "chain-of-thought", "rag",
        "深度学习", "机器学习", "神经网络", "注意力机制",
        "预训练", "微调", "零样本", "少样本",
    }

    async def extract(self, text: str, top_k: int = 5) -> List[str]:
        """从文本中提取关键词

        优先使用 LLM，不可用时降级为规则匹配。

        Args:
            text: 输入文本
            top_k: 提取数量

        Returns:
            关键词列表
        """
        # 规则匹配（快速）
        text_lower = text.lower()
        matched = [kw for kw in self.AI_KEYWORDS if kw in text_lower]

        if len(matched) >= top_k:
            return matched[:top_k]

        # 尝试 LLM 提取
        try:
            from arh.llm.registry import llm_registry
            from arh.core.config import get_config

            config = get_config()
            provider_cls = llm_registry.get(config.llm.provider)
            if provider_cls:
                provider = provider_cls(config.llm.model_dump())
                return await provider.extract_keywords(text, top_k)
        except Exception as e:
            logger.debug(f"LLM 关键词提取失败，使用规则匹配: {e}")

        return matched


# 全局实例
keyword_extractor = KeywordExtractor()
