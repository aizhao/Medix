"""Per-request tracing: stage timings, LLM token usage and cost.

A trace is activated inside ``SwarmCoordinator.process`` and stored in a
``ContextVar`` so nested calls (research pipeline, evidence gate, LLM client)
can record into it without threading a parameter through every signature.
"""
from __future__ import annotations

import os
import time
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any, Dict, Iterator, List, Optional

from loguru import logger

_CURRENT: ContextVar[Optional["RequestTrace"]] = ContextVar("medix_request_trace", default=None)


def _price_per_1m(env_name: str) -> float:
    try:
        return max(0.0, float(os.getenv(env_name, "0") or 0))
    except ValueError:
        return 0.0


class RequestTrace:
    """Collects stage durations and LLM usage for one user request."""

    def __init__(self) -> None:
        self.started_at = time.perf_counter()
        self.stages: List[Dict[str, Any]] = []
        self.llm_calls: List[Dict[str, Any]] = []
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}

    @contextmanager
    def stage(self, name: str, label: str = "") -> Iterator[None]:
        started = time.perf_counter()
        try:
            yield
        finally:
            self.stages.append({
                "name": name,
                "label": label or name,
                "ms": int((time.perf_counter() - started) * 1000),
            })

    def add_llm_call(self, model: str, prompt_tokens: int, completion_tokens: int, ms: int) -> None:
        prompt_tokens = max(0, int(prompt_tokens or 0))
        completion_tokens = max(0, int(completion_tokens or 0))
        self.llm_calls.append({
            "model": model,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "ms": int(ms),
        })
        self.usage["prompt_tokens"] += prompt_tokens
        self.usage["completion_tokens"] += completion_tokens
        self.usage["calls"] += 1

    def to_dict(self) -> Dict[str, Any]:
        input_price = _price_per_1m("MEDIX_LLM_PRICE_INPUT_PER_1M")
        output_price = _price_per_1m("MEDIX_LLM_PRICE_OUTPUT_PER_1M")
        cost: Optional[float] = None
        if input_price or output_price:
            cost = (
                self.usage["prompt_tokens"] / 1_000_000 * input_price
                + self.usage["completion_tokens"] / 1_000_000 * output_price
            )
        return {
            "total_ms": int((time.perf_counter() - self.started_at) * 1000),
            "stages": list(self.stages),
            "usage": dict(self.usage),
            "cost_usd": round(cost, 6) if cost is not None else None,
        }


def activate_trace(trace: RequestTrace) -> Token:
    return _CURRENT.set(trace)


def deactivate_trace(token: Token) -> None:
    try:
        _CURRENT.reset(token)
    except ValueError:
        # ContextVar tokens must be reset in the task that set them; a streamed
        # response can outlive its creator, so treat this as best-effort.
        pass


def current_trace() -> Optional[RequestTrace]:
    return _CURRENT.get()


@contextmanager
def trace_stage(name: str, label: str = "") -> Iterator[None]:
    trace = _CURRENT.get()
    if trace is None:
        yield
        return
    with trace.stage(name, label):
        yield


def record_llm_call(model: str, prompt_tokens: int, completion_tokens: int, ms: int) -> None:
    trace = _CURRENT.get()
    if trace is None:
        return
    try:
        trace.add_llm_call(model, prompt_tokens, completion_tokens, ms)
    except Exception as exc:  # tracing must never break a request
        logger.debug(f"Failed to record LLM usage: {exc}")


__all__ = [
    "RequestTrace",
    "activate_trace",
    "deactivate_trace",
    "current_trace",
    "trace_stage",
    "record_llm_call",
]