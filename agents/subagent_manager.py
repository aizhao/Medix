"""
动态 SubAgent 管理器

运行时按需创建/复用 SubAgent，替代固定 Worker 池：
- register 登记 SubAgent 规格（类、能力标签、配置）；
- match/acquire 按能力标签路由到实例，空闲实例优先复用；
- max_workers 限制实例总数，超出抛 SubAgentPoolExhausted；
- TTL 回收闲置实例，close_all 释放全部。
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from loguru import logger


class SubAgentPoolExhausted(RuntimeError):
    """实例数达到 max_workers 上限"""


@dataclass
class SubAgentSpec:
    name: str
    agent_class: Any  # 构造签名: agent_class(agent_id=..., config=...)
    capabilities: List[str]
    config: Dict[str, Any] = field(default_factory=dict)


class SubAgentManager:
    """按能力动态创建与复用 SubAgent"""

    def __init__(self, max_workers: int = 8, idle_ttl: float = 300.0, now_fn=time.monotonic):
        if max_workers < 1:
            raise ValueError("max_workers 必须 >= 1")
        self.max_workers = max_workers
        self.idle_ttl = idle_ttl
        self.now_fn = now_fn
        self.specs: Dict[str, SubAgentSpec] = {}
        self._instances: Dict[str, Any] = {}  # instance name -> agent
        self._idle_since: Dict[str, float] = {}
        self._active: set = set()
        self._lock = asyncio.Lock()
        self._seq = 0

    def register(
        self,
        name: str,
        agent_class: Any,
        capabilities: List[str],
        config: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.specs[name] = SubAgentSpec(
            name=name, agent_class=agent_class,
            capabilities=list(capabilities), config=dict(config or {}),
        )
        logger.debug(f"Registered SubAgent spec: {name}")

    def match(self, capability: str) -> Optional[str]:
        """返回支持该能力的规格名；无匹配返回 None"""
        for spec in self.specs.values():
            if capability in spec.capabilities:
                return spec.name
        return None

    async def acquire(self, capability: str) -> Any:
        """获取支持该能力的空闲实例，或创建新实例；池满抛 SubAgentPoolExhausted"""
        async with self._lock:
            spec_name = self.match(capability)
            if spec_name is None:
                raise KeyError(f"没有 SubAgent 支持能力: {capability}")
            spec = self.specs[spec_name]

            for name, agent in self._instances.items():
                if name.startswith(f"{spec_name}-") and name not in self._active:
                    self._active.add(name)
                    self._idle_since.pop(name, None)
                    logger.debug(f"复用空闲 SubAgent: {name}")
                    return agent

            if len(self._instances) >= self.max_workers:
                raise SubAgentPoolExhausted(
                    f"SubAgent 池已满（{self.max_workers}），无法创建 {spec_name}"
                )
            self._seq += 1
            name = f"{spec_name}-{self._seq}"
            agent = spec.agent_class(agent_id=name, config=spec.config)
            self._instances[name] = agent
            self._active.add(name)
            logger.debug(f"创建 SubAgent: {name}")
            return agent

    def release(self, agent: Any) -> None:
        """归还实例，供后续复用"""
        for name, candidate in self._instances.items():
            if candidate is agent:
                self._active.discard(name)
                self._idle_since[name] = self.now_fn()
                logger.debug(f"归还 SubAgent: {name}")
                return

    def reap_idle(self) -> int:
        """回收闲置超过 idle_ttl 的实例，返回回收数量"""
        now = self.now_fn()
        expired = [
            name for name, since in self._idle_since.items()
            if name not in self._active and now - since >= self.idle_ttl
        ]
        for name in expired:
            self._instances.pop(name, None)
            self._idle_since.pop(name, None)
            logger.debug(f"回收闲置 SubAgent: {name}")
        return len(expired)

    def close_all(self) -> None:
        self._instances.clear()
        self._idle_since.clear()
        self._active.clear()

    @property
    def total_instances(self) -> int:
        return len(self._instances)

    @property
    def active_count(self) -> int:
        return len(self._active)
