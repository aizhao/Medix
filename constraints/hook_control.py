"""Harness Hooks 控制面

生命周期钩子系统 + 控制面：

- 事件：task_start / step_start / step_end / tool_call / tool_result / task_end / task_error
- 注册：按事件注册钩子，支持优先级排序，支持同步/异步处理器
- 拦截：task_start / step_start / tool_call 为门控事件，钩子可返回否决（deny）
- 隔离：钩子异常绝不外溢到主流程，只记录错误计数
- 熔断：同一钩子连续失败达到上限自动禁用，防止持续拖慢任务
- 控制面：全局开关、单个钩子 enable/disable/pause/resume、调用统计

典型用法：

    plane = HookControlPlane()
    plane.register("预算守卫", "tool_call", lambda ctx: {"allowed": ctx.payload["cost"] < 100})
    firing = await plane.fire("tool_call", task_id="t1", payload={"cost": 50})
"""
from __future__ import annotations

import inspect
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Union

from loguru import logger

# 门控事件：钩子返回否决时阻断主流程
GATING_EVENTS = {"task_start", "step_start", "tool_call"}

ALL_EVENTS = (
    "task_start",
    "step_start",
    "step_end",
    "tool_call",
    "tool_result",
    "task_end",
    "task_error",
)

Handler = Callable[["HookContext"], Union[None, bool, "HookDecision", Dict[str, Any], Awaitable[Any]]]


@dataclass
class HookContext:
    """钩子触发上下文"""
    event: str
    task_id: Optional[str] = None
    step_id: Optional[str] = None
    tool_name: Optional[str] = None
    payload: Optional[Dict[str, Any]] = None
    timestamp: float = field(default_factory=time.time)


@dataclass
class HookDecision:
    """钩子裁决结果"""
    allowed: bool = True
    reason: str = ""


@dataclass
class HookFiring:
    """一次事件触发的汇总结果"""
    event: str
    ran: int = 0
    denials: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @property
    def allowed(self) -> bool:
        """非门控事件的否决仅作记录，不阻断主流程"""
        if self.event not in GATING_EVENTS:
            return True
        return not self.denials


class HookDisabledError(RuntimeError):
    """钩子被熔断自动禁用后仍被强制调用时抛出"""


@dataclass
class _HookRuntime:
    name: str
    event: str
    handler: Handler
    priority: int
    max_failures: int
    enabled: bool = True
    paused: bool = False
    calls: int = 0
    failures: int = 0
    consecutive_failures: int = 0
    denials: int = 0
    auto_disabled: bool = False


class HookControlPlane:
    """钩子注册表 + 控制面"""

    def __init__(self, global_enabled: bool = True):
        self._hooks: Dict[str, _HookRuntime] = {}
        self._global_enabled = global_enabled

    # ------------------------------------------------------------------
    # 注册与移除
    # ------------------------------------------------------------------

    def register(
        self,
        name: str,
        event: str,
        handler: Handler,
        priority: int = 0,
        max_failures: int = 5,
    ) -> str:
        """注册钩子，返回钩子名。event 必须是 ALL_EVENTS 之一"""
        if event not in ALL_EVENTS:
            raise ValueError(f"未知钩子事件: {event}，可选 {ALL_EVENTS}")
        if name in self._hooks:
            raise ValueError(f"钩子已存在: {name}")
        self._hooks[name] = _HookRuntime(
            name=name,
            event=event,
            handler=handler,
            priority=priority,
            max_failures=max_failures,
        )
        logger.debug(f"Registered hook '{name}' on '{event}' (priority={priority})")
        return name

    def unregister(self, name: str) -> bool:
        """移除钩子，返回是否存在"""
        if name in self._hooks:
            del self._hooks[name]
            return True
        return False

    # ------------------------------------------------------------------
    # 控制面
    # ------------------------------------------------------------------

    def set_global(self, enabled: bool) -> None:
        """全局总开关：关闭后所有钩子不再触发"""
        self._global_enabled = enabled
        logger.info(f"Hook control plane {'enabled' if enabled else 'disabled'}")

    @property
    def global_enabled(self) -> bool:
        return self._global_enabled

    def disable(self, name: str) -> None:
        self._require(name).enabled = False

    def enable(self, name: str) -> None:
        hook = self._require(name)
        if hook.auto_disabled:
            raise HookDisabledError(
                f"钩子 {name} 已被熔断自动禁用（连续失败 {hook.max_failures} 次），"
                f"如需恢复请先调用 reset_failures"
            )
        hook.enabled = True

    def pause(self, name: str) -> None:
        self._require(name).paused = True

    def resume(self, name: str) -> None:
        self._require(name).paused = False

    def reset_failures(self, name: str) -> None:
        """清零失败计数并解除熔断状态"""
        hook = self._require(name)
        hook.failures = 0
        hook.consecutive_failures = 0
        hook.auto_disabled = False

    def reset(self) -> None:
        """清空所有钩子与控制面状态"""
        self._hooks.clear()
        self._global_enabled = True

    def _require(self, name: str) -> _HookRuntime:
        if name not in self._hooks:
            raise KeyError(f"钩子不存在: {name}")
        return self._hooks[name]

    # ------------------------------------------------------------------
    # 触发
    # ------------------------------------------------------------------

    async def fire(self, event: str, **ctx: Any) -> HookFiring:
        """按优先级触发某事件的全部钩子，返回汇总结果

        钩子处理器可以返回：
        - None / True / HookDecision(allowed=True) -> 放行
        - False / HookDecision(allowed=False) / {"allowed": False, "reason": ...} -> 否决
        """
        firing = HookFiring(event=event)
        if not self._global_enabled:
            return firing

        candidates = sorted(
            (h for h in self._hooks.values() if h.event == event),
            key=lambda h: -h.priority,
        )
        for hook in candidates:
            if not hook.enabled or hook.paused:
                continue
            context = HookContext(event=event, **ctx)
            outcome = await self._invoke(hook, context)
            if isinstance(outcome, Exception):
                firing.errors.append(f"{hook.name}: {outcome}")
                continue
            firing.ran += 1
            if outcome is not None and not outcome.allowed:
                firing.denials.append(f"{hook.name}: {outcome.reason or '被钩子否决'}")
                hook.denials += 1

        if firing.denials and event in GATING_EVENTS:
            logger.warning(f"Hook veto on '{event}': {firing.denials}")
        return firing

    async def _invoke(self, hook: _HookRuntime, context: HookContext) -> Union[HookDecision, Exception]:
        hook.calls += 1
        try:
            result = hook.handler(context)
            if inspect.isawaitable(result):
                result = await result
            hook.consecutive_failures = 0
            return _to_decision(result)
        except Exception as e:  # 钩子异常隔离：记录并计数，不外溢
            hook.failures += 1
            hook.consecutive_failures += 1
            logger.error(f"Hook '{hook.name}' failed on '{context.event}': {e}")
            if hook.consecutive_failures >= hook.max_failures:
                hook.enabled = False
                hook.auto_disabled = True
                logger.error(
                    f"Hook '{hook.name}' auto-disabled after {hook.consecutive_failures} "
                    f"consecutive failures (circuit breaker)"
                )
            return e

    # ------------------------------------------------------------------
    # 状态与统计
    # ------------------------------------------------------------------

    def hook_states(self) -> Dict[str, Dict[str, Any]]:
        """各钩子当前状态快照"""
        return {
            name: {
                "event": h.event,
                "priority": h.priority,
                "enabled": h.enabled,
                "paused": h.paused,
                "auto_disabled": h.auto_disabled,
                "calls": h.calls,
                "failures": h.failures,
                "denials": h.denials,
            }
            for name, h in self._hooks.items()
        }

    def list_hooks(self, event: Optional[str] = None) -> List[str]:
        """列出钩子名，可按事件过滤"""
        names = [
            name for name, h in self._hooks.items()
            if event is None or h.event == event
        ]
        return sorted(names, key=lambda n: -self._hooks[n].priority)


def _to_decision(result: Any) -> HookDecision:
    if result is None or result is True:
        return HookDecision(allowed=True)
    if result is False:
        return HookDecision(allowed=False, reason="")
    if isinstance(result, HookDecision):
        return result
    if isinstance(result, dict):
        return HookDecision(
            allowed=bool(result.get("allowed", True)),
            reason=str(result.get("reason", "")),
        )
    return HookDecision(allowed=True)


def new_hook_id(prefix: str = "hook") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"
