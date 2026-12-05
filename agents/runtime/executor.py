"""
Deep Agent Runtime - 任务执行器

按调度器给出的批次顺序执行计划：
- 同批步骤并发执行；
- 每个步骤收到其上游成功步骤的输出作为输入；
- 步骤失败时跳过下游（或 fail_fast 直接中止），输出结构化报告；
- 配置 CheckpointStore 后每批落盘，中断后可从已完成步骤恢复。
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set

from loguru import logger

from .planner import TaskPlan, TaskStep, validate_plan
from .scheduler import DependencyScheduler
from .budget_manager import BudgetManager
from .checkpoint import Checkpoint, CheckpointStore


@dataclass
class StepResult:
    step_id: str
    success: bool
    output: Any = None
    error: str = ""
    skipped: bool = False


def result_to_dict(result: StepResult) -> Dict[str, Any]:
    return {
        "step_id": result.step_id,
        "success": result.success,
        "output": result.output,
        "error": result.error,
        "skipped": result.skipped,
    }


def result_from_dict(data: Dict[str, Any]) -> StepResult:
    return StepResult(
        step_id=str(data["step_id"]),
        success=bool(data.get("success", False)),
        output=data.get("output"),
        error=str(data.get("error", "")),
        skipped=bool(data.get("skipped", False)),
    )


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

    def __init__(
        self,
        max_parallel: int = 4,
        fail_fast: bool = False,
        budget: Optional[BudgetManager] = None,
        checkpoint_store: Optional[CheckpointStore] = None,
    ):
        self.scheduler = DependencyScheduler(max_parallel=max_parallel)
        self.fail_fast = fail_fast
        self.budget = budget
        self.checkpoint_store = checkpoint_store

    async def execute(self, plan: TaskPlan, handler: StepHandler) -> ExecutionReport:
        """执行计划。结构非法抛 ValueError；步骤异常被捕获并写入报告。"""
        issues = validate_plan(plan)
        if issues:
            raise ValueError(f"计划校验失败: {'; '.join(issues)}")

        report = ExecutionReport(task_id=plan.task_id)
        self._restore_checkpoint(plan, report)
        blocked: Set[str] = set()
        for batch in self.scheduler.build_batches(plan):
            if self.budget is not None:
                self.budget.refresh_time()
                if self.budget.exhausted:
                    report.aborted = True
                    self._mark_remaining_skipped(
                        plan, report, f"预算耗尽: {', '.join(self.budget.exhausted_names())}"
                    )
                    break
            await asyncio.gather(
                *[self._run_step(step, handler, blocked, report) for step in batch]
            )
            self._save_checkpoint(plan, report)
            if self.fail_fast and blocked:
                report.aborted = True
                self._mark_remaining_skipped(plan, report, "任务已中止")
                break
        self._save_checkpoint(plan, report)
        return report

    def _restore_checkpoint(self, plan: TaskPlan, report: ExecutionReport) -> None:
        if self.checkpoint_store is None:
            return
        checkpoint = self.checkpoint_store.load(plan.task_id)
        if checkpoint is None:
            return
        plan_changed = checkpoint.plan != plan.to_dict()
        if plan_changed:
            logger.info(f"任务 {plan.task_id} 计划已更新，复用仍有效的步骤结果")
        for step_id, data in checkpoint.results.items():
            if step_id not in {step.id for step in plan.steps}:
                continue
            result = result_from_dict(data)
            report.results[step_id] = result
            if result.success and not result.skipped:
                continue
            if result.skipped:
                report.skipped.append(step_id)
            else:
                report.failed.append(step_id)
        logger.info(f"从检查点恢复任务 {plan.task_id}: 已完成 {len(report.succeeded)} 步")

    def _mark_remaining_skipped(
        self, plan: TaskPlan, report: ExecutionReport, reason: str
    ) -> None:
        for step in plan.steps:
            if step.id not in report.results:
                report.results[step.id] = StepResult(
                    step_id=step.id, success=False, skipped=True, error=reason
                )
                report.skipped.append(step.id)

    def _save_checkpoint(self, plan: TaskPlan, report: ExecutionReport) -> None:
        if self.checkpoint_store is None:
            return
        try:
            checkpoint = Checkpoint(
                task_id=plan.task_id,
                plan=plan.to_dict(),
                results={sid: result_to_dict(r) for sid, r in report.results.items()},
                aborted=report.aborted,
            )
            self.checkpoint_store.save(checkpoint)
        except (TypeError, ValueError) as exc:
            logger.warning(f"检查点保存失败（步骤输出需可 JSON 序列化）: {exc}")

    async def _run_step(
        self,
        step: TaskStep,
        handler: StepHandler,
        blocked: Set[str],
        report: ExecutionReport,
    ) -> None:
        existing = report.results.get(step.id)
        if existing is not None and existing.success and not existing.skipped:
            return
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
            if step.id in report.failed:
                report.failed.remove(step.id)
            if step.id in report.skipped:
                report.skipped.remove(step.id)
        except Exception as exc:
            blocked.add(step.id)
            report.results[step.id] = StepResult(step_id=step.id, success=False, error=str(exc))
            report.failed.append(step.id)
            logger.warning(f"步骤 {step.id} 执行失败: {exc}")
