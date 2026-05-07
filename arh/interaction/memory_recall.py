"""
动态记忆召回 — BM25 关键词匹配

参考 Claude Code 的 memoryScan、OpenHarness 的 memory file scan，
但用纯 Python 实现 BM25，零额外依赖。

工作流：
1. memory_index 建好后（启动时扫一次，定期增量更新）
2. 每轮 LLM 调用前，用当前 user_query 调 recall_relevant() 拿 top_k 条相关记忆
3. 把召回结果作为 <recent_memory> 注入 system prompt
"""

import math
import re
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

from arh.core.logger import get_logger

logger = get_logger(__name__)


# BM25 参数
BM25_K1 = 1.5
BM25_B = 0.75


@dataclass
class RecalledMemory:
    """召回的单条记忆"""
    name: str
    description: str
    content: str
    file_path: str
    score: float
    age_days: float = 0.0
    type: str = ""

    def to_prompt_section(self) -> str:
        """渲染为 system prompt 中的一段文本"""
        freshness = ""
        if self.age_days > 30:
            freshness = f" [⚠️ {int(self.age_days)} 天前]"
        elif self.age_days > 7:
            freshness = f" [{int(self.age_days)} 天前]"
        return f"### {self.name}{freshness}\n{self.description}\n{self.content[:300]}".strip()


def _tokenize(text: str) -> List[str]:
    """简单分词：英文按单词、中文按字符"""
    if not text:
        return []
    # 英文单词
    en_tokens = re.findall(r"[a-zA-Z]+", text.lower())
    # 中文字符（按字）
    cn_tokens = re.findall(r"[\u4e00-\u9fa5]", text)
    return en_tokens + cn_tokens


class BM25Recaller:
    """BM25 检索器

    维护文档列表 + 倒排索引，支持高效的 BM25 排序。
    """

    def __init__(self):
        self._docs: List[Dict[str, Any]] = []  # [{name, description, content, file_path, mtime, type, tokens, len}]
        self._df: Counter = Counter()           # term → 出现的文档数
        self._avg_doc_len: float = 0.0
        self._total_docs: int = 0

    def index_documents(self, docs: List[Dict[str, Any]]) -> None:
        """重建索引

        docs: [{name, description, content, file_path, mtime, type}]
        """
        self._docs = []
        self._df = Counter()

        for d in docs:
            full_text = " ".join([
                d.get("name", ""),
                d.get("description", ""),
                d.get("content", ""),
            ])
            tokens = _tokenize(full_text)
            doc_entry = dict(d)
            doc_entry["tokens"] = tokens
            doc_entry["len"] = len(tokens) or 1
            self._docs.append(doc_entry)
            # df 统计
            for t in set(tokens):
                self._df[t] += 1

        self._total_docs = len(self._docs)
        self._avg_doc_len = (
            sum(d["len"] for d in self._docs) / self._total_docs
            if self._total_docs > 0 else 0
        )
        logger.debug(f"[BM25] 索引 {self._total_docs} 篇文档, avg_len={self._avg_doc_len:.1f}")

    def search(self, query: str, top_k: int = 3, min_score: float = 0.5) -> List[Tuple[Dict[str, Any], float]]:
        """BM25 检索"""
        if self._total_docs == 0:
            return []

        q_tokens = _tokenize(query)
        if not q_tokens:
            return []

        scores: List[Tuple[int, float]] = []
        for idx, doc in enumerate(self._docs):
            score = 0.0
            doc_tokens = doc["tokens"]
            doc_len = doc["len"]
            doc_freq = Counter(doc_tokens)

            for q in q_tokens:
                if q not in doc_freq:
                    continue
                df = self._df.get(q, 0)
                if df == 0:
                    continue
                # IDF（标准 BM25 形式）
                idf = math.log((self._total_docs - df + 0.5) / (df + 0.5) + 1.0)
                tf = doc_freq[q]
                # BM25 项
                norm = 1 - BM25_B + BM25_B * (doc_len / self._avg_doc_len)
                score += idf * (tf * (BM25_K1 + 1)) / (tf + BM25_K1 * norm)

            if score >= min_score:
                scores.append((idx, score))

        # 排序 + freshness boost（最近 7 天 +0.2，最近 30 天 +0.1）
        now = time.time()
        boosted = []
        for idx, base_score in scores:
            doc = self._docs[idx]
            mtime = doc.get("mtime", 0)
            age_days = (now - mtime) / 86400 if mtime else 999
            boost = 0.0
            if age_days < 7:
                boost = 0.2
            elif age_days < 30:
                boost = 0.1
            boosted.append((idx, base_score + boost))

        boosted.sort(key=lambda x: -x[1])
        result = []
        for idx, score in boosted[:top_k]:
            result.append((self._docs[idx], score))
        return result


def recall_relevant(query: str, top_k: int = 3) -> List[RecalledMemory]:
    """从全局 memory_index 召回 top_k 条相关记忆"""
    from arh.interaction.memory_index import memory_index
    recaller = memory_index.get_recaller()
    if recaller is None:
        return []

    hits = recaller.search(query, top_k=top_k)
    now = time.time()
    out = []
    for doc, score in hits:
        mtime = doc.get("mtime", 0)
        age_days = (now - mtime) / 86400 if mtime else 0
        out.append(RecalledMemory(
            name=doc.get("name", ""),
            description=doc.get("description", ""),
            content=doc.get("content", ""),
            file_path=doc.get("file_path", ""),
            score=score,
            age_days=age_days,
            type=doc.get("type", ""),
        ))
    return out
