"""
Chinese-English Academic Term Translator

Automatically replaces Chinese academic terms in queries with English equivalents,
improving recall rate for English search APIs like S2/OpenAlex/DBLP.
"""

from typing import Dict, List, Tuple

# Chinese to English academic term mapping (50+ terms)
CHINESE_ENGLISH_TERMS: Dict[str, str] = {
    # AI Core Areas
    "大语言模型": "large language model",
    "大模型": "foundation model",
    "语言模型": "language model",
    "生成式AI": "generative AI",
    "生成式人工智能": "generative AI",
    "人工智能": "artificial intelligence",
    "机器学习": "machine learning",
    "深度学习": "deep learning",
    "强化学习": "reinforcement learning",
    "联邦学习": "federated learning",
    "迁移学习": "transfer learning",
    "对比学习": "contrastive learning",
    "自监督学习": "self-supervised learning",
    "半监督学习": "semi-supervised learning",
    "主动学习": "active learning",
    "在线学习": "online learning",
    "元学习": "meta-learning",
    "小样本学习": "few-shot learning",
    "零样本学习": "zero-shot learning",
    "多模态": "multimodal",
    "多模态学习": "multimodal learning",
    "提示学习": "prompt learning",
    "思维链": "chain-of-thought",
    "检索增强生成": "retrieval-augmented generation",
    "知识蒸馏": "knowledge distillation",
    "模型压缩": "model compression",
    "模型量化": "model quantization",
    "微调": "fine-tuning",
    "指令微调": "instruction tuning",
    "对齐": "alignment",
    "人类反馈强化学习": "reinforcement learning from human feedback",

    # NLP
    "自然语言处理": "natural language processing",
    "文本生成": "text generation",
    "文本分类": "text classification",
    "命名实体识别": "named entity recognition",
    "机器翻译": "machine translation",
    "情感分析": "sentiment analysis",
    "问答系统": "question answering",
    "对话系统": "dialogue system",
    "信息抽取": "information extraction",
    "语义分割": "semantic segmentation",
    "词嵌入": "word embedding",

    # CV
    "计算机视觉": "computer vision",
    "目标检测": "object detection",
    "图像分割": "image segmentation",
    "图像生成": "image generation",
    "图像识别": "image recognition",
    "人脸识别": "face recognition",
    "视觉问答": "visual question answering",
    "视觉语言模型": "vision-language model",
    "图像描述": "image captioning",
    "姿态估计": "pose estimation",
    "目标跟踪": "object tracking",
    "三维重建": "3D reconstruction",
    "点云": "point cloud",
    "扩散模型": "diffusion model",
    "生成对抗网络": "generative adversarial network",

    # Systems/Networks
    "分布式系统": "distributed systems",
    "图神经网络": "graph neural network",
    "知识图谱": "knowledge graph",
    "推荐系统": "recommendation system",
    "搜索引擎": "search engine",
    "云计算": "cloud computing",
    "边缘计算": "edge computing",
    "物联网": "Internet of Things",
    "区块链": "blockchain",

    # Security/Privacy
    "对抗攻击": "adversarial attack",
    "差分隐私": "differential privacy",
    "联邦隐私": "federated privacy",
    "模型安全": "model security",
    "后门攻击": "backdoor attack",

    # Robotics
    "机器人": "robotics",
    "自动驾驶": "autonomous driving",
    "路径规划": "path planning",
    "强化学习智能体": "reinforcement learning agent",

    # Theory
    "优化算法": "optimization algorithm",
    "凸优化": "convex optimization",
    "概率图模型": "probabilistic graphical model",
    "贝叶斯": "Bayesian",
    "因果推断": "causal inference",
    "统计学习": "statistical learning",

    # Data
    "数据增强": "data augmentation",
    "数据挖掘": "data mining",
    "特征工程": "feature engineering",
    "异常检测": "anomaly detection",
    "时间序列": "time series",
}


def translate_chinese_keywords(query: str) -> str:
    """Translate Chinese academic terms in a query to English

    Preserve original Chinese, append English terms. Example:
    "大语言模型推理优化" -> "大语言模型推理优化 large language model"
    Automatic deduplication: if "大语言模型" already matched, don't append "语言模型" translation.
    """
    # Sort by Chinese keyword length descending, prioritize matching longer terms
    sorted_terms = sorted(CHINESE_ENGLISH_TERMS.items(), key=lambda x: len(x[0]), reverse=True)

    extra_terms = []
    matched_cn = set()  # Already matched Chinese terms

    for cn, en in sorted_terms:
        if cn in query and en not in query:
            # Check if already included by a longer Chinese term
            if any(cn != longer and cn in longer and longer in query for longer in matched_cn):
                continue
            extra_terms.append(en)
            matched_cn.add(cn)

    if extra_terms:
        return f"{query} {' '.join(extra_terms)}"
    return query


def extract_bilingual_keywords(query: str) -> Tuple[str, str]:
    """Extract bilingual keywords

    Returns:
        (chinese_part, english_part) — Chinese and English keywords respectively
    """
    chinese_terms = []
    english_terms = []

    for cn, en in CHINESE_ENGLISH_TERMS.items():
        if cn in query:
            chinese_terms.append(cn)
            english_terms.append(en)

    return " ".join(chinese_terms), " ".join(english_terms)
