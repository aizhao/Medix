"""
工具结果卸载（Offloading）

大型工具结果不应长期占据上下文。OffloadStore 以 LRU 方式保存被
卸载的内容，支持容量上限、只读查看与取回（取回即移除），供
ContextManager 裁剪超预算消息时调用。
"""
from __future__ import annotations

from collections import OrderedDict
from typing import Optional


class OffloadStore:
    """容量受限的 LRU 卸载存储"""

    def __init__(self, capacity: int = 200):
        if capacity < 1:
            raise ValueError("capacity 必须 >= 1")
        self.capacity = capacity
        self._items: "OrderedDict[str, str]" = OrderedDict()

    def put(self, key: str, content: str) -> None:
        if key in self._items:
            del self._items[key]
        elif len(self._items) >= self.capacity:
            self._items.popitem(last=False)
        self._items[key] = content

    def get(self, key: str) -> Optional[str]:
        """取回内容（取回即移除）；不存在返回 None"""
        return self._items.pop(key, None)

    def peek(self, key: str) -> Optional[str]:
        """只读查看，不移除"""
        return self._items.get(key)

    def __len__(self) -> int:
        return len(self._items)

    def clear(self) -> None:
        self._items.clear()

    def keys(self):
        return list(self._items.keys())
