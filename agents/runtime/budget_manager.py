"""
Deep Agent Runtime - 联合预算管理器

统一跟踪 token、工具调用与时间三类预算：
- 消费记录来自 LLM 调用统计、工具执行与运行时长；
- 使用量越过 warn_ratio 时触发一次警告回调；
- 任一预算耗尽即置 exhausted，执行器据此中止剩余步骤。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional

from loguru import logger


@dataclass
class Budget:
    """单类预算：limit 为 None 表示不限制"""
    name: str
    limit: Optional[float] = None
    used: float = 0.0

    @property
    def remaining(self) -> Optional[float]:
        return None if self.limit is None else max(0.0, self.limit - self.used)

    @property
    def exhausted(self) -> bool:
        return self.limit is not None and self.used >= self.limit

    @property
    def ratio(self) -> float:
        return 1.0 if self.limit in (None, 0) else self.used / self.limit

    def consume(self, amount: float) -> float:
        """计入用量，返回本次实际可消费的量（超限时截断为 0）"""
        if self.limit is None:
            self.used += amount
            return amount
        granted = max(0.0, min(amount, self.limit - self.used))
        self.used += granted
        return granted


class BudgetManager:
    """统一管理 token / 工具调用 / 时间预算"""

    def __init__(
        self,
        token_limit: Optional[int] = None,
        tool_call_limit: Optional[int] = None,
        time_limit_seconds: Optional[float] = None,
        warn_ratio: float = 0.8,
    ):
        self.budgets: Dict[str, Budget] = {
            "tokens": Budget("tokens", token_limit),
            "tool_calls": Budget("tool_calls", tool_call_limit),
            "time": Budget("time", time_limit_seconds),
        }
        self.warn_ratio = warn_ratio
        self._warned: set = set()
        self._started = time.monotonic()
        self.on_warning: Optional[Callable[[str, str], None]] = None

    def record_tokens(self, prompt: int = 0, completion: int = 0) -> None:
        self.budgets["tokens"].consume(prompt + completion)
        self._check_warnings()

    def record_tool_call(self) -> None:
        self.budgets["tool_calls"].consume(1)
        self._check_warnings()

    def elapsed(self) -> float:
        return time.monotonic() - self._started

    def refresh_time(self) -> None:
        """把已流逝时间计入 time 预算（供执行循环定期调用）"""
        elapsed = self.elapsed()
        budget = self.budgets["time"]
        self._started = time.monotonic()
        budget.consume(elapsed)
        self._check_warnings()

    @property
    def exhausted(self) -> bool:
        return any(b.exhausted for b in self.budgets.values())

    def exhausted_names(self) -> list:
        return [name for name, b in self.budgets.items() if b.exhausted]

    def snapshot(self) -> Dict[str, Any]:
        return {
            name: {
                "used": b.used,
                "limit": b.limit,
                "remaining": b.remaining,
                "exhausted": b.exhausted,
            }
            for name, b in self.budgets.items()
        }

    def _check_warnings(self) -> None:
        for name, budget in self.budgets.items():
            if name in self._warned or budget.limit is None:
                continue
            if budget.ratio >= self.warn_ratio and not budget.exhausted:
                message = f"预算 {name} 已使用 {budget.used}/{budget.limit}"
                logger.warning(message)
                self._warned.add(name)
                if self.on_warning:
                    self.on_warning(name, message)
