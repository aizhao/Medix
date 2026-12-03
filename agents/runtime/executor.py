"""
Deep Agent Runtime - 任务执行器

按调度器给出的批次顺序执行计划：
- 同批步骤并发执行；
- 每个步骤收到其上游成功步骤的输出作为输入；
- 步骤失败时跳过下游（或 fail_fast 直接中止），输出结构化报告。
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set

from loguru import logger

from .planner import TaskPlan, TaskStep, validate_plan
from .scheduler import DependencyScheduler
from .budget_manager import BudgetManager


@dataclass
class StepResult:
    step_id: str
    success: bool
    output: Any = None
    error: str = ""
    skipped: bool = False


@dataclass
class ExecutionReport:
    task_id: str
    results: Dict[str, StepResult] = field(default_factory=dict)
    failed: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)
    aborted: bool = False

    @property
    def succeeded(self) -> List[str]:
        return [r.step_id for r in self.results.values() if r.success and not r.skipped]

    @property
    def succeeded_count(self) -> int:
        return len(self.succeeded)


StepHandler = Callable[[TaskStep, Dict[str, Any]], Awaitable[Any]]


class TaskExecutor:
    """按依赖拓扑执行计划步骤"""

    def __init__(self, max_parallel: int = 4, fail_fast: bool = False, budget: Optional[BudgetManager] = None):
        self.scheduler = DependencyScheduler(max_parallel=max_parallel)
        self.fail_fast = fail_fast
        self.budget = budget

    async def execute(self, plan: TaskPlan, handler: StepHandler) -> ExecutionReport:
        """执行计划。结构非法抛 ValueError；步骤异常被捕获并写入报告。"""
        issues = validate_plan(plan)
        if issues:
            raise ValueError(f"计划校验失败: {'; '.join(issues)}")

        report = ExecutionReport(task_id=plan.task_id)
        blocked: Set[str] = set()
        for batch in self.scheduler.build_batches(plan):
            if self.budget is not None:
                self.budget.refresh_time()
                if self.budget.exhausted:
                    report.aborted = True
                    for step in plan.steps:
                        if step.id not in report.results:
                            report.results[step.id] = StepResult(
                                step_id=step.id, success=False, skipped=True,
                                error=f"预算耗尽: {', '.join(self.budget.exhausted_names())}",
                            )
                            report.skipped.append(step.id)
                    break
            await asyncio.gather(
                *[self._run_step(step, handler, blocked, report) for step in batch]
            )
            if self.fail_fast and blocked:
                report.aborted = True
                for step in plan.steps:
                    if step.id not in report.results:
                        report.results[step.id] = StepResult(
                            step_id=step.id, success=False, skipped=True, error="任务已中止"
                        )
                        report.skipped.append(step.id)
                break
        return report

    async def _run_step(
        self,
        step: TaskStep,
        handler: StepHandler,
        blocked: Set[str],
        report: ExecutionReport,
    ) -> None:
        if set(step.depends_on) & blocked:
            report.results[step.id] = StepResult(
                step_id=step.id, success=False, skipped=True, error="上游步骤失败或已跳过"
            )
            report.skipped.append(step.id)
            blocked.add(step.id)
            return
        inputs = {
            dep: report.results[dep].output
            for dep in step.depends_on
            if dep in report.results and report.results[dep].success
        }
        try:
            output = await handler(step, inputs)
            report.results[step.id] = StepResult(step_id=step.id, success=True, output=output)
        except Exception as exc:
            blocked.add(step.id)
            report.results[step.id] = StepResult(step_id=step.id, success=False, error=str(exc))
            report.failed.append(step.id)
            logger.warning(f"步骤 {step.id} 执行失败: {exc}")
