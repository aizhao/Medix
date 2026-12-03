"""
约束系统
Harness Engineering 核心：显式化约束，让 AI 在约束下自主工作
"""
from .validator import ConstraintValidator
from .auto_fixer import AutoFixer
from .hook_control import (
    ALL_EVENTS,
    GATING_EVENTS,
    HookContext,
    HookControlPlane,
    HookDecision,
    HookFiring,
)

__all__ = [
    'ConstraintValidator',
    'AutoFixer',
    'HookControlPlane',
    'HookContext',
    'HookDecision',
    'HookFiring',
    'GATING_EVENTS',
    'ALL_EVENTS',
]
