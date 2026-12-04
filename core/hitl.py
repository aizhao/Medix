"""HITL 人工审批门

高风险操作在执行前必须经过人工审批：

- ApprovalPolicy：按规则自动裁决（自动放行 / 自动拒绝 / 需要人工）
- HitlGate：创建审批请求 -> 等待人工决定 -> 超时自动过期（视为拒绝）
- 审计日志：每次请求与决定都留痕（时间、操作、上下文、决定人、理由）
- 可注入时钟，便于测试与确定性回放

典型用法：

    gate = HitlGate()
    req = await gate.request("发布研究报告到公开平台", context={"task_id": "t1"})
    if req.status != "approved":
        return  # 未获批准不执行
"""
from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Pattern, Union

from loguru import logger

# 敏感操作关键词：命中即需要人工审批（除非策略显式放行）
DEFAULT_SENSITIVE_KEYWORDS = (
    "删除", "移除", "清空", "发布", "推送", "上线", "下架", "关停",
    "支付", "付费", "扣款", "转账", "退款", "下单",
    "delete", "remove", "drop", "publish", "push", "deploy", "shutdown",
    "pay", "charge", "refund", "sudo", "rm ", "truncate", "terminate",
)

APPROVED = "approved"
REJECTED = "rejected"
PENDING = "pending"
EXPIRED = "expired"


@dataclass
class ApprovalRequest:
    """审批请求"""
    id: str
    action: str
    context: Dict[str, Any] = field(default_factory=dict)
    status: str = PENDING
    created_at: float = field(default_factory=time.time)
    timeout: Optional[float] = None
    decided_at: Optional[float] = None
    decided_by: Optional[str] = None
    reason: str = ""
    auto: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "action": self.action,
            "context": dict(self.context),
            "status": self.status,
            "created_at": self.created_at,
            "timeout": self.timeout,
            "decided_at": self.decided_at,
            "decided_by": self.decided_by,
            "reason": self.reason,
            "auto": self.auto,
        }


class ApprovalPolicy:
    """自动裁决策略：按正则模式放行或拒绝，未命中则需人工"""

    def __init__(
        self,
        auto_approve_patterns: Optional[List[Union[str, Pattern]]] = None,
        auto_reject_patterns: Optional[List[Union[str, Pattern]]] = None,
    ):
        self.auto_approve = [_compile(p) for p in (auto_approve_patterns or [])]
        self.auto_reject = [_compile(p) for p in (auto_reject_patterns or [])]

    def evaluate(self, action: str) -> Optional[bool]:
        """True=放行，False=拒绝，None=需人工"""
        for pattern in self.auto_reject:
            if pattern.search(action):
                return False
        for pattern in self.auto_approve:
            if pattern.search(action):
                return True
        return None

    def is_sensitive(self, action: str) -> bool:
        return any(kw in action.lower() for kw in DEFAULT_SENSITIVE_KEYWORDS)


def _compile(pattern: Union[str, Pattern]) -> Pattern:
    return pattern if isinstance(pattern, Pattern) else re.compile(pattern)


class ApprovalNotFoundError(KeyError):
    pass


class ApprovalConflictError(RuntimeError):
    """对已决定的请求重复审批时抛出"""


class HitlGate:
    """人工审批门：请求 -> 等待 -> 决定，全流程留痕"""

    def __init__(
        self,
        policy: Optional[ApprovalPolicy] = None,
        default_timeout: Optional[float] = 300.0,
        now_fn: Callable[[], float] = time.time,
    ):
        self.policy = policy or ApprovalPolicy()
        self.default_timeout = default_timeout
        self._now = now_fn
        self._requests: Dict[str, ApprovalRequest] = {}
        self._audit: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------
    # 请求
    # ------------------------------------------------------------------

    async def request(
        self,
        action: str,
        context: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
        force_human: bool = False,
    ) -> ApprovalRequest:
        """发起审批请求。策略命中时自动裁决，否则进入待审批队列

        force_human=True 时跳过自动裁决，强制等待人工（敏感操作默认行为）。
        优先级：策略显式拒绝 > 敏感操作转人工 > 策略放行 > 等待人工。
        """
        if force_human:
            verdict = None
        else:
            verdict = self.policy.evaluate(action)
            if verdict is False:
                pass  # 显式拒绝优先于敏感词转人工
            elif verdict is True and self.policy.is_sensitive(action):
                verdict = None  # 宽泛的自动放行不能吞掉敏感操作

        req = ApprovalRequest(
            id=uuid.uuid4().hex[:12],
            action=action,
            context=dict(context or {}),
            timeout=timeout if timeout is not None else self.default_timeout,
            created_at=self._now(),
        )
        self._requests[req.id] = req
        self._audit.append({
            "event": "request",
            "at": req.created_at,
            "request_id": req.id,
            "action": action,
            "context": dict(context or {}),
        })

        if verdict is True:
            self._decide(req, APPROVED, reason="策略自动放行", by="policy", auto=True)
            logger.info(f"HITL auto-approved: {action}")
        elif verdict is False:
            self._decide(req, REJECTED, reason="策略自动拒绝", by="policy", auto=True)
            logger.warning(f"HITL auto-rejected: {action}")
        else:
            logger.info(f"HITL pending approval: {action} (id={req.id})")
        return req

    # ------------------------------------------------------------------
    # 决定
    # ------------------------------------------------------------------

    def approve(self, request_id: str, reason: str = "", by: str = "human") -> ApprovalRequest:
        return self._decide_human(request_id, APPROVED, reason, by)

    def reject(self, request_id: str, reason: str = "", by: str = "human") -> ApprovalRequest:
        return self._decide_human(request_id, REJECTED, reason, by)

    def _decide_human(self, request_id: str, status: str, reason: str, by: str) -> ApprovalRequest:
        req = self._get(request_id)
        if req.status != PENDING:
            raise ApprovalConflictError(
                f"请求 {request_id} 已处于 {req.status} 状态，不能重复审批"
            )
        self._decide(req, status, reason=reason, by=by)
        logger.info(f"HITL {status} by {by}: {req.action} ({reason})")
        return req

    def _decide(
        self,
        req: ApprovalRequest,
        status: str,
        reason: str,
        by: str,
        auto: bool = False,
    ) -> None:
        req.status = status
        req.reason = reason
        req.decided_by = by
        req.decided_at = self._now()
        req.auto = auto
        self._audit.append({
            "event": "decision",
            "at": req.decided_at,
            "request_id": req.id,
            "status": status,
            "by": by,
            "reason": reason,
            "auto": auto,
        })

    # ------------------------------------------------------------------
    # 等待与状态
    # ------------------------------------------------------------------

    def _get(self, request_id: str) -> ApprovalRequest:
        if request_id not in self._requests:
            raise ApprovalNotFoundError(f"审批请求不存在: {request_id}")
        return self._requests[request_id]

    def status(self, request_id: str) -> str:
        """当前状态；超时未决的请求惰性标记为过期"""
        req = self._get(request_id)
        self._expire_if_needed(req)
        return req.status

    def get(self, request_id: str) -> ApprovalRequest:
        req = self._get(request_id)
        self._expire_if_needed(req)
        return req

    def _expire_if_needed(self, req: ApprovalRequest) -> None:
        if req.status != PENDING or req.timeout is None:
            return
        if self._now() - req.created_at >= req.timeout:
            self._decide(req, EXPIRED, reason="超时未审批，自动过期", by="system", auto=True)
            logger.warning(f"HITL request expired: {req.action} (id={req.id})")

    async def wait_decision(
        self,
        request_id: str,
        poll_interval: float = 0.05,
        timeout: Optional[float] = None,
    ) -> ApprovalRequest:
        """阻塞等待人工决定；超时返回过期请求（不抛异常，由调用方检查状态）"""
        import asyncio

        deadline = self._now() + timeout if timeout is not None else None
        while True:
            req = self._get(request_id)
            self._expire_if_needed(req)
            if req.status != PENDING:
                return req
            if deadline is not None and self._now() >= deadline:
                self._decide(req, EXPIRED, reason="等待超时", by="system", auto=True)
                return req
            await asyncio.sleep(poll_interval)

    def pending(self) -> List[ApprovalRequest]:
        """所有待审批请求"""
        return [
            req for req in self._requests.values()
            if req.status == PENDING and not self._is_overdue(req)
        ]

    def all_requests(self) -> List[ApprovalRequest]:
        """全部请求（按创建顺序，惰性刷新过期状态）"""
        for req in self._requests.values():
            self._expire_if_needed(req)
        return list(self._requests.values())

    def _is_overdue(self, req: ApprovalRequest) -> bool:
        return bool(
            req.timeout is not None
            and self._now() - req.created_at >= req.timeout
        )

    def audit_log(self) -> List[Dict[str, Any]]:
        """完整审计日志（请求 + 决定）"""
        return [dict(entry) for entry in self._audit]

    def reset(self) -> None:
        self._requests.clear()
        self._audit.clear()


# 预置策略：读取类操作自动放行，高危命令自动拒绝
READ_ONLY_ACTIONS = ("读取", "查询", "检索", "分析", "查看", "汇总", "read", "query", "search", "analyze")
DESTRUCTIVE_ACTIONS = ("清空", "删除全部", "drop", "truncate", "rm -rf", "format")

DEFAULT_POLICY = ApprovalPolicy(
    auto_approve_patterns=[re.compile(kw, re.IGNORECASE) for kw in READ_ONLY_ACTIONS],
    auto_reject_patterns=[re.compile(kw, re.IGNORECASE) for kw in DESTRUCTIVE_ACTIONS],
)
