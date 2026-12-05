"""TaskRunner: executes queued tasks through the Deep Agent Runtime.

The runner owns the lifecycle of a task in the API process:
- drives the deterministic DAG executor (budget, batches, checkpoint);
- mirrors runtime progress into task_steps and replayable task_events;
- honours cancel/pause at step boundaries;
- degrades gracefully when the budget is exhausted instead of hanging.
"""
from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional

from loguru import logger

from agents.runtime.budget_manager import BudgetManager
from agents.runtime.checkpoint import Checkpoint, CheckpointStore
from agents.runtime.executor import ExecutionReport, TaskExecutor, result_to_dict
from agents.runtime.planner import TaskPlan, TaskStep, validate_plan
from core.cassette import TaskCassette

from .storage import SQLiteStore

CoordinatorProvider = Callable[[str], Any]
ResearchTemplateProvider = Callable[[str], Any]
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
ANSWER_EVENT_CHARS = 200


class TaskCancelled(BaseException):
    """Raised at a step boundary when the task is cancelled by the user."""


class TaskRunner:
    def __init__(
        self,
        store: SQLiteStore,
        coordinator_provider: CoordinatorProvider,
        checkpoint_dir: str = "data/checkpoints",
        max_parallel: int = 1,
        cassette_dir: Optional[str] = None,
        research_template: Optional[Any] = None,
        research_template_provider: Optional[ResearchTemplateProvider] = None,
    ):
        self.store = store
        self.coordinator_provider = coordinator_provider
        self.checkpoint_dir = str(checkpoint_dir)
        self.max_parallel = max(1, int(max_parallel))
        self.cassette = TaskCassette(cassette_dir or os.getenv("MEDIX_CASSETTE_DIR", "data/cassettes"))
        self._research_template = research_template
        self._research_template_provider = research_template_provider
        self._document_template: Optional[Any] = None
        self._data_template: Optional[Any] = None
        self._running: Dict[str, asyncio.Task] = {}

    def submit(self, task_id: str) -> None:
        existing = self._running.get(task_id)
        if existing is not None and not existing.done():
            existing.add_done_callback(lambda _: self.submit(task_id))
            return
        task = asyncio.create_task(self._run(task_id), name=f"medix-task-{task_id}")
        self._running[task_id] = task
        task.add_done_callback(lambda _: self._running.pop(task_id, None))

    def is_running(self, task_id: str) -> bool:
        task = self._running.get(task_id)
        return task is not None and not task.done()

    def cancel_local(self, task_id: str) -> None:
        task = self._running.get(task_id)
        if task is not None and not task.done():
            task.cancel()

    def reset(self, task_id: str) -> None:
        """Drop the checkpoint and recorded steps so a rerun starts clean."""
        CheckpointStore(self.checkpoint_dir).delete(task_id)
        self.cassette.delete(task_id)
        self.cancel_local(task_id)

    def resume_pending(self, limit: int = 200) -> int:
        """Resubmit tasks that were queued or interrupted before a restart."""
        pending = self.store.list_tasks(status="interrupted", limit=limit) + self.store.list_tasks(status="queued", limit=limit)
        for task in pending:
            self.submit(task["id"])
        return len(pending)

    def _emit(self, task_id: str, event_type: str, payload: Optional[Dict[str, Any]] = None) -> None:
        try:
            self.store.append_task_event(task_id, event_type, payload or {})
        except Exception as exc:  # noqa: BLE001 - progress must never break execution
            logger.warning(f"任务 {task_id} 事件写入失败: {exc}")

    @property
    def research_template(self) -> Any:
        if self._research_template is None:
            from knowledge.research_task import ResearchTemplate
            self._research_template = ResearchTemplate()
        return self._research_template

    @property
    def document_template(self) -> Any:
        if self._document_template is None:
            from knowledge.document_task import DocumentTemplate
            self._document_template = DocumentTemplate()
        return self._document_template

    @property
    def data_template(self) -> Any:
        if self._data_template is None:
            from knowledge.data_task import DataTemplate
            self._data_template = DataTemplate()
        return self._data_template

    def _template_for(self, mode: str) -> Optional[Any]:
        if mode == "research":
            return self.research_template
        if mode == "document":
            return self.document_template
        if mode == "data":
            return self.data_template
        return None

    def _source_artifact(self, task_id: str) -> Dict[str, Any]:
        for artifact in self.store.list_task_artifacts(task_id):
            if artifact.get("kind") == "input":
                return artifact
        return {}

    async def _build_plan(
        self, task: Dict[str, Any], research_template: Any, resuming: bool
    ) -> tuple[TaskPlan, bool]:
        checkpoint_store = CheckpointStore(self.checkpoint_dir)
        checkpoint = checkpoint_store.load(str(task["id"])) if resuming else None
        if checkpoint is not None:
            try:
                plan = TaskPlan.from_dict(checkpoint.plan)
                if not validate_plan(plan):
                    return plan, plan.dynamic
            except (KeyError, TypeError, ValueError):
                logger.warning(f"任务 {task['id']} 检查点计划无效，将重新规划")

        template = self._template_for(str(task.get("mode")))
        if str(task.get("mode")) == "research" and self.cassette.mode != "replay":
            try:
                plan = await research_template.build_dynamic_plan(task)
                return plan, True
            except Exception as exc:  # noqa: BLE001 - planning must degrade to a safe known workflow
                logger.warning(f"任务 {task['id']} 动态规划失败，使用默认研究流程: {exc}")
                self._emit(str(task["id"]), "plan_fallback", {
                    "reason": str(exc)[:500],
                    "message": "动态规划失败，已使用默认研究流程",
                })
        if template is not None:
            return template.build_plan(task), False
        return TaskPlan(
            task_id=str(task["id"]),
            goal=str(task["title"]),
            steps=[TaskStep(id="answer", task=str(task["input"]))],
        ), False

    async def _wait_until_runnable(self, task_id: str) -> None:
        while True:
            current = self.store.get_task(task_id)
            if current is None or current["status"] == "cancelled":
                raise TaskCancelled()
            status = str(current["status"])
            if status in {"paused", "waiting_approval"}:
                await asyncio.sleep(0.5)
                continue
            if status == "running":
                return
            raise TaskCancelled()

    async def _run(self, task_id: str) -> None:
        task = self.store.get_task(task_id)
        if task is None or task["status"] not in {"queued", "interrupted"}:
            return
        resuming = task["status"] == "interrupted"
        try:
            task = self.store.update_task_status(task_id, "running")
        except ValueError:
            return
        if task is None:
            return
        owner_id = str(task.get("owner_id") or "anonymous")
        research_template = self.research_template
        if str(task.get("mode")) == "research" and self._research_template_provider is not None:
            try:
                research_template = self._research_template_provider(owner_id)
            except Exception as exc:
                self._finish_failed(task, str(exc))
                return
        self._emit(task_id, "task_started", {"mode": task["mode"], "resumed": resuming})
        used_tools = int(task.get("used_tools") or 0)
        budget = BudgetManager(
            tool_call_limit=int(task["budget_tools"]),
            time_limit_seconds=int(task["budget_ms"]) / 1000.0,
        )
        budget.on_warning = lambda name, message: self._emit(task_id, "budget_warning", {"name": name, "message": message})
        executor = TaskExecutor(
            max_parallel=self.max_parallel,
            fail_fast=True,
            budget=budget,
            checkpoint_store=CheckpointStore(str(Path(self.checkpoint_dir))),
        )
        plan, dynamic_plan = await self._build_plan(task, research_template, resuming)
        issues = validate_plan(plan)
        if issues:
            self._finish_failed(task, f"计划校验失败: {'; '.join(issues)}")
            return
        CheckpointStore(self.checkpoint_dir).save(Checkpoint(task_id=task_id, plan=plan.to_dict()))
        plan_revision = 1
        self._emit(task_id, "plan_created", {
            "goal": plan.goal,
            "dynamic": dynamic_plan,
            "revision": plan_revision,
            "reason": "已根据研究问题生成初始计划",
            "steps": plan.to_dict()["steps"],
        })

        if task.get("session_id") and not resuming:
            self.store.append_message(
                str(task["session_id"]), "user", str(task["input"]), owner_id=str(task["owner_id"]),
                metadata={"source": "task_input", "task_id": task_id},
            )

        buffer: list[str] = []
        note_cursor = 0

        def flush_answers() -> None:
            if buffer:
                self._emit(task_id, "answer_delta", {"text": "".join(buffer)})
                buffer.clear()

        async def token_sink(text: str) -> None:
            if not text:
                return
            buffer.append(text)
            if sum(len(item) for item in buffer) >= ANSWER_EVENT_CHARS:
                flush_answers()

        async def event_sink(stage: str, data: Dict[str, Any]) -> None:
            self._emit(task_id, "stage", {"stage": stage, **data})

        async def handler(step: TaskStep, inputs: Dict[str, Any]) -> Dict[str, Any]:
            nonlocal used_tools, note_cursor
            await self._wait_until_runnable(task_id)
            boundary = self.store.list_task_events(task_id, after_seq=note_cursor, limit=2000)
            notes = [str(event["payload"].get("text") or "") for event in boundary if event["type"] == "user_note"]
            if boundary:
                note_cursor = int(boundary[-1]["seq"])
            row = self.store.add_task_step(
                task_id,
                kind="step",
                name=step.task[:80],
                input={
                    "plan_step": step.id,
                    "depends_on": step.depends_on,
                    "capability": step.capability,
                    "params": step.params,
                },
            )
            self._emit(task_id, "step_started", {
                "step_id": row["id"], "plan_step": step.id, "name": row["name"], "capability": step.capability,
            })
            started = time.perf_counter()
            from knowledge.milvus_kb import reset_knowledge_scope, set_knowledge_scope

            scope_token = set_knowledge_scope(
                owner_id=str(task.get("owner_id") or ""),
                corpus_id=str(task.get("collection_id") or ""),
            )
            try:
                if self.cassette.mode == "replay":
                    cached = self.cassette.load_step(task_id, step.id)
                    if cached is None:
                        raise RuntimeError(f"回放缺少步骤 {step.id} 的录制结果")
                    result = dict(cached)
                    if result.get("answer"):
                        await token_sink(str(result["answer"]))
                elif str(task["mode"]) == "research":
                    result = await research_template.handle_step(
                        step,
                        inputs,
                        question=str(task["input"]),
                        task_id=task_id,
                        budget_remaining=max(0, int(task["budget_tools"]) - used_tools),
                        notes=notes,
                        token_sink=token_sink,
                        event_sink=event_sink,
                        owner_id=str(task.get("owner_id") or ""),
                        collection_id=str(task.get("collection_id") or ""),
                    )
                    if self.cassette.mode == "record" and isinstance(result, dict):
                        self.cassette.save_step(task_id, step.id, result)
                elif str(task["mode"]) in {"document", "data"}:
                    template = self._template_for(str(task["mode"]))
                    source = self._source_artifact(task_id)
                    result = await template.handle_step(
                        step,
                        inputs,
                        source_path=str(source.get("path") or ""),
                        source_name=str(source.get("name") or ""),
                        task_id=task_id,
                        question=str(task["input"]),
                        token_sink=token_sink,
                        event_sink=event_sink,
                    )
                    if self.cassette.mode == "record" and isinstance(result, dict):
                        self.cassette.save_step(task_id, step.id, result)
                else:
                    result = await self.coordinator_provider(owner_id).process(
                        question=step.task,
                        context={"task_id": task_id, "mode": task["mode"], "plan_step": step.id, "upstream": inputs, "user_notes": notes, "collection_id": str(task.get("collection_id") or "")},
                        session_id=task.get("session_id") or None,
                        enable_swarm=str(task["mode"]) != "quick",
                        user_id=str(task["owner_id"]),
                        token_sink=token_sink,
                        event_sink=event_sink,
                    )
                    if self.cassette.mode == "record" and isinstance(result, dict):
                        self.cassette.save_step(task_id, step.id, result)
            except asyncio.CancelledError:
                self.store.update_task_step(row["id"], status="failed", error="任务已取消")
                raise
            except Exception as exc:  # noqa: BLE001 - surfaced through the task event
                self.store.update_task_step(row["id"], status="failed", error=str(exc)[:2000])
                self._emit(task_id, "step_failed", {"step_id": row["id"], "plan_step": step.id, "error": str(exc)[:500]})
                raise
            finally:
                reset_knowledge_scope(scope_token)
                flush_answers()
            tools = len(result.get("tool_results") or [])
            if tools:
                for _ in range(tools):
                    budget.record_tool_call()
                used_tools += tools
                self.store.update_task_status(task_id, "running", used_tools=used_tools)
            answer = str(result.get("answer") or "")
            self.store.update_task_step(
                row["id"],
                status="completed",
                output={"answer": answer[:4000], "citations": len(result.get("citations") or []), "tools": tools},
            )
            self._emit(
                task_id,
                "step_finished",
                {"step_id": row["id"], "plan_step": step.id, "capability": step.capability, "duration_ms": int((time.perf_counter() - started) * 1000), "tools": tools},
            )
            return result

        try:
            checkpoint = CheckpointStore(self.checkpoint_dir).load(task_id) if resuming else None
            synthesis_ids = {step.id for step in plan.steps if step.capability == "synthesis"}
            synthesis_already_done = bool(checkpoint and any(
                checkpoint.results.get(step_id, {}).get("success") for step_id in synthesis_ids
            ))
            if str(task["mode"]) == "research" and dynamic_plan and not synthesis_already_done:
                collection_steps = [step for step in plan.steps if step.capability != "synthesis"]
                if collection_steps:
                    collection_plan = TaskPlan(
                        task_id=plan.task_id,
                        goal=plan.goal,
                        steps=collection_steps,
                        dynamic=True,
                        reason=plan.reason,
                    )
                    collection_report = await executor.execute(collection_plan, handler)
                    if collection_report.failed:
                        failure = next(
                            (item.error for item in collection_report.results.values() if item.step_id in collection_report.failed and item.error),
                            "证据检索失败",
                        )
                        self._finish_failed(task, failure)
                        return
                    if not collection_report.aborted:
                        completed_steps = []
                        for step in collection_steps:
                            item = collection_report.results.get(step.id)
                            if item is None or not item.success or not isinstance(item.output, dict):
                                continue
                            output = item.output
                            completed_steps.append({
                                "id": step.id,
                                "task": step.task,
                                "capability": step.capability,
                                "answer": str(output.get("answer") or "")[:800],
                                "articles": len(output.get("articles") or []),
                                "documents": len(output.get("docs") or []),
                                "citations": len(output.get("citations") or []),
                                "warnings": list(output.get("warnings") or [])[:3],
                            })
                        try:
                            revised = await research_template.revise_dynamic_plan(
                                task,
                                plan,
                                completed_steps,
                                max(0, int(task["budget_tools"]) - used_tools),
                            )
                        except Exception as exc:  # noqa: BLE001 - replanning is an optional improvement
                            logger.warning(f"任务 {task_id} 计划复核失败，继续执行当前计划: {exc}")
                            self._emit(task_id, "plan_update_skipped", {
                                "message": "证据复核完成，当前计划无需强制调整",
                                "reason": str(exc)[:500],
                            })
                        else:
                            if [step.to_dict() for step in revised.steps] != [step.to_dict() for step in plan.steps]:
                                plan = revised
                                plan_revision += 1
                                CheckpointStore(self.checkpoint_dir).save(Checkpoint(
                                    task_id=task_id,
                                    plan=plan.to_dict(),
                                    results={sid: result_to_dict(item) for sid, item in collection_report.results.items()},
                                ))
                                self._emit(task_id, "plan_updated", {
                                    "goal": plan.goal,
                                    "dynamic": True,
                                    "revision": plan_revision,
                                    "reason": plan.reason or "根据证据缺口调整研究计划",
                                    "steps": plan.to_dict()["steps"],
                                })
                            else:
                                self._emit(task_id, "plan_reviewed", {
                                    "revision": plan_revision,
                                    "reason": revised.reason or "现有证据已覆盖研究问题，无需增加检索",
                                })
            report = await executor.execute(plan, handler)
        except TaskCancelled:
            return
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - never leave the task stuck in running
            self._finish_failed(task, str(exc))
            return

        result = self._assemble_result(task, report, budget, used_tools, plan)
        current = self.store.get_task(task_id)
        if current is None or current["status"] == "cancelled":
            return
        if report.failed:
            errors = [result.error for result in report.results.values() if result.step_id in report.failed and result.error]
            self._finish_failed(task, errors[0] if errors else "任务执行失败")
            return
        if report.aborted:
            result["degraded"] = True
            result.setdefault("warnings", []).append("预算耗尽，已返回部分结果。")
        deliverable_payloads, deliverable_warnings = self._build_deliverables(task, result)
        if deliverable_warnings:
            result.setdefault("warnings", []).extend(deliverable_warnings)
        self.store.update_task_status(
            task_id,
            "completed",
            result=result,
            used_tools=used_tools,
            error="",
        )
        if deliverable_payloads is not None:
            from knowledge.research_deliverables import DELIVERABLE_KIND
            self.store.clear_task_artifacts(task_id, kind=DELIVERABLE_KIND)
            for item in deliverable_payloads:
                self.store.add_task_artifact(task_id, **item)
        if task.get("session_id"):
            self.store.append_message(
                str(task["session_id"]), "assistant", str(result.get("answer") or ""), owner_id=str(task["owner_id"]),
                metadata={"source": "task_response", "task_id": task_id, "mode": task["mode"], "degraded": bool(result.get("degraded"))},
            )
        self._emit(task_id, "task_completed", {
            "degraded": bool(result.get("degraded")),
            "answer": str(result.get("answer") or ""),
            "citations": list(result.get("citations") or []),
            "evidence_assessment": result.get("evidence_assessment"),
            "evidence_trace": result.get("evidence_trace"),
            "evidence_level": result.get("evidence_level"),
            "confidence": result.get("confidence"),
            "suggestions": list(result.get("suggestions") or []),
            "warnings": list(result.get("warnings") or []),
            "agents_involved": list(result.get("agents_involved") or []),
            "used_tools": used_tools,
        })

    def _build_deliverables(self, task: Dict[str, Any], result: Dict[str, Any]):
        """Write research deliverables and return (artifact payloads, warnings).

        Non-research tasks return ``(None, [])`` so the caller skips artifact
        registration entirely.
        """
        if str(task.get("mode")) != "research":
            artifacts = result.get("artifacts")
            if str(task.get("mode")) in {"document", "data"} and artifacts:
                return list(artifacts), []
            return None, []
        try:
            from knowledge.research_deliverables import build_research_deliverables
        except Exception as exc:  # noqa: BLE001 - deliverables must not fail the task
            logger.warning(f"交付物模块不可用: {exc}")
            return None, [f"交付物模块不可用: {exc}"]
        base = os.getenv("MEDIX_WORKSPACE_DIR", "data/workspace")
        out_dir = Path(base) / "tasks" / str(task["id"])
        try:
            return build_research_deliverables(task, result, str(out_dir))
        except Exception as exc:  # noqa: BLE001 - last-resort guard
            logger.warning(f"交付物生成异常: {exc}")
            return None, [f"交付物生成异常: {exc}"]

    def _assemble_result(self, task: Dict[str, Any], report: ExecutionReport, budget: BudgetManager, used_tools: int, plan: TaskPlan) -> Dict[str, Any]:
        outputs = []
        synthesis_success = False
        for step in reversed(plan.steps):
            result = report.results.get(step.id)
            if step.capability == "synthesis" and result is not None and result.success:
                synthesis_success = True
            if result is not None and result.success and isinstance(result.output, dict):
                outputs.append(result.output)
        last = outputs[0] if outputs else {}
        warnings = list(last.get("warnings") or [])
        if report.failed:
            warnings.append(f"失败步骤: {', '.join(report.failed)}")
        if report.skipped:
            warnings.append(f"跳过步骤: {', '.join(report.skipped)}")
        result = {
            "answer": str(last.get("answer") or "任务未产出可用回答。"),
            "mode": str(task["mode"]),
            "citations": list(last.get("citations") or []),
            "agents_involved": list(last.get("agents_involved") or []),
            "warnings": warnings,
            "steps": {
                "succeeded": report.succeeded_count,
                "failed": report.failed,
                "skipped": report.skipped,
            },
            "used_tools": used_tools,
            "budget": budget.snapshot(),
        }
        for key in ("evidence_assessment", "conflicts", "evidence_level", "confidence", "evidence_trace", "suggestions", "artifacts"):
            if key in last:
                result[key] = last[key]
        if str(task["mode"]) == "research" and not synthesis_success:
            result["degraded"] = True
            result["evidence_assessment"] = {
                "status": "limited",
                "review_findings": [],
                "citation_coverage": 0.0,
                "reasons": ["证据综合步骤未完成，当前保留已生成的部分内容，建议补充资料后复核"],
            }
            result.setdefault("warnings", []).append("证据综合步骤未完成，已保留部分生成内容")
        return result

    def _finish_failed(self, task: Dict[str, Any], error: str) -> None:
        task_id = str(task["id"])
        try:
            self.store.update_task_status(task_id, "failed", error=error[:2000])
        except ValueError as exc:
            logger.warning(f"任务 {task_id} 无法标记失败: {exc}")
        self._emit(task_id, "task_failed", {"error": error[:500]})
