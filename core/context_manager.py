"""
上下文管理：token 预算内的消息组装

ContextManager 负责在 token 预算内组装发给 LLM 的消息：
- system 与最新一条 user 消息始终保留；
- 超预算时按"可丢弃 -> 低优先级 -> 最旧"顺序裁剪中间消息；
- 被裁剪的工具结果进入 offload_store，可事后取回（2.3 offloading）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from loguru import logger

from .offloading import OffloadStore


@dataclass
class ContextMessage:
    role: str
    content: str
    priority: int = 0  # 越大越优先保留
    discardable: bool = False  # 超预算时最先被移出
    key: Optional[str] = None  # 用于 offload_store 取回


class ContextManager:
    """按预算与优先级组装 LLM 上下文"""

    def __init__(self, max_tokens: int = 6000, system_prompt: str = ""):
        if max_tokens < 1:
            raise ValueError("max_tokens 必须 >= 1")
        self.max_tokens = max_tokens
        self.system_prompt = system_prompt
        self.messages: List[ContextMessage] = []
        self.offload_store = OffloadStore()

    @staticmethod
    def estimate_tokens(text: str) -> int:
        """粗略 token 估计：中文按字符数，英文按 4 字符/词近似"""
        cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
        other = len(text) - cjk
        return cjk + (other + 3) // 4

    def append(
        self,
        role: str,
        content: str,
        priority: int = 0,
        discardable: bool = False,
        key: Optional[str] = None,
    ) -> None:
        self.messages.append(
            ContextMessage(role=role, content=content, priority=priority,
                           discardable=discardable, key=key)
        )

    def offload(self, message: ContextMessage) -> None:
        if message.key:
            self.offload_store.put(message.key, message.content)

    def build(self) -> List[Dict[str, str]]:
        """组装消息列表：system 必留，其余在预算内按优先级保留"""
        if not self.messages:
            parts: List[Dict[str, str]] = []
            if self.system_prompt:
                parts.append({"role": "system", "content": self.system_prompt})
            return parts

        total = self.estimate_tokens(self.system_prompt) if self.system_prompt else 0
        kept: List[ContextMessage] = []
        budget = self.max_tokens

        # 最新一条 user 消息固定保留
        candidates = list(self.messages)
        last_user_idx = max(
            (i for i, m in enumerate(candidates) if m.role == "user"), default=-1
        )
        pinned = candidates[last_user_idx] if last_user_idx >= 0 else None
        if pinned is not None:
            del candidates[last_user_idx]

        # 从旧到新逐条尝试纳入；放不下时按策略裁掉中间消息
        order = sorted(
            range(len(candidates)),
            key=lambda i: (
                candidates[i].discardable,  # 可丢弃的最先淘汰
                -candidates[i].priority,    # 高优先级后淘汰
                i,                          # 最旧的先淘汰
            ),
        )
        selected = set()
        for idx in order:
            message = candidates[idx]
            cost = self.estimate_tokens(message.content)
            if total + cost > budget:
                self.offload(message)
                continue
            selected.add(idx)
            total += cost

        for i, message in enumerate(candidates):
            if i in selected:
                kept.append(message)

        if pinned is not None:
            cost = self.estimate_tokens(pinned.content)
            while kept and total + cost > budget:
                victim = kept[0]
                self.offload(victim)
                kept.pop(0)
                total -= self.estimate_tokens(victim.content)
            kept.append(pinned)
            total += cost

        parts = []
        if self.system_prompt:
            parts.append({"role": "system", "content": self.system_prompt})
        parts.extend({"role": m.role, "content": m.content} for m in kept)
        logger.debug(
            f"ContextManager 组装 {len(parts)} 条消息，估计 {total} tokens / 预算 {self.max_tokens}"
        )
        return parts

    def restore(self, key: str) -> Optional[str]:
        """从 offload_store 取回被卸载的内容（取回即移除）"""
        return self.offload_store.get(key)

    def reset(self) -> None:
        self.messages.clear()
        self.offload_store.clear()
