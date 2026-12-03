"""
语义压缩与相似去重

- compress_text: 无 LLM 依赖的抽取式压缩，保留头尾、省略中段；
- TextDeduplicator: 字符 2-gram Jaccard 相似度去重，与已见文本高度
  相似的新文本视为重复，不重复收录。
"""
from __future__ import annotations

from typing import Iterable, List


def compress_text(text: str, max_chars: int = 800) -> str:
    """超长文本保留头尾、省略中段；短文本原样返回"""
    if max_chars < 20:
        raise ValueError("max_chars 必须 >= 20")
    if len(text) <= max_chars:
        return text
    marker = "\n...[中段已省略]...\n"
    head = (max_chars - len(marker)) * 2 // 3
    tail = max_chars - len(marker) - head
    return text[:head] + marker + text[-tail:]


def _bigrams(text: str) -> set:
    if len(text) < 2:
        return {text}
    return {text[i:i + 2] for i in range(len(text) - 1)}


def jaccard_similarity(a: str, b: str) -> float:
    """字符 2-gram Jaccard 相似度，范围 [0, 1]"""
    ba, bb = _bigrams(a), _bigrams(b)
    if not ba and not bb:
        return 1.0
    if not ba or not bb:
        return 0.0
    return len(ba & bb) / len(ba | bb)


class TextDeduplicator:
    """相似度去重：Jaccard >= threshold 视为重复"""

    def __init__(self, threshold: float = 0.85):
        if not 0.0 < threshold <= 1.0:
            raise ValueError("threshold 必须在 (0, 1] 内")
        self.threshold = threshold
        self._seen: List[str] = []

    def is_duplicate(self, text: str) -> bool:
        return any(jaccard_similarity(text, seen) >= self.threshold for seen in self._seen)

    def add(self, text: str) -> bool:
        """收录文本；返回 False 表示与已见文本重复，未收录"""
        if self.is_duplicate(text):
            return False
        self._seen.append(text)
        return True

    def __len__(self) -> int:
        return len(self._seen)


def deduplicate(texts: Iterable[str], threshold: float = 0.85) -> List[str]:
    """流式去重，保留首次出现的文本"""
    dedup = TextDeduplicator(threshold=threshold)
    result: List[str] = []
    for text in texts:
        if dedup.add(text):
            result.append(text)
    return result
