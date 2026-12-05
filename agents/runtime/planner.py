"""
Deep Agent Runtime - 计划生成与校验

Planner 将任务目标交给 LLM 生成结构化执行计划（DAG），
再由确定性校验器验证依赖引用、无环性与 ID 唯一性；
校验失败时携带问题反馈让 LLM 重新生成。
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from loguru import logger


@dataclass
class TaskStep:
    """计划中的单个步骤"""
    id: str
    task: str
    depends_on: List[str] = field(default_factory=list)
    capability: str = ""
    params: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "task": self.task,
            "depends_on": list(self.depends_on),
            "capability": self.capability,
            "params": dict(self.params),
        }


@dataclass
class TaskPlan:
    """结构化任务计划（DAG）"""
    task_id: str
    goal: str
    steps: List[TaskStep]
    dynamic: bool = False
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "goal": self.goal,
            "dynamic": self.dynamic,
            "reason": self.reason,
            "steps": [step.to_dict() for step in self.steps],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TaskPlan":
        steps = [
            TaskStep(
                id=str(step["id"]),
                task=str(step["task"]),
                depends_on=[str(d) for d in step.get("depends_on", [])],
                capability=str(step.get("capability") or ""),
                params=dict(step.get("params") or {}),
            )
            for step in data.get("steps", [])
        ]
        return cls(
            task_id=str(data.get("task_id") or uuid.uuid4().hex[:12]),
            goal=str(data.get("goal", "")),
            steps=steps,
            dynamic=bool(data.get("dynamic", False)),
            reason=str(data.get("reason") or ""),
        )


def validate_plan(plan: TaskPlan) -> List[str]:
    """
    确定性校验计划结构，返回问题列表（空列表表示合法）。

    检查项：步骤非空、ID 唯一、依赖引用存在、无自依赖、无环。
    """
    issues: List[str] = []

    if not plan.steps:
        issues.append("计划没有步骤")
        return issues

    ids = [s.id for s in plan.steps]
    seen = set()
    for step in plan.steps:
        if step.id in seen:
            issues.append(f"步骤 ID 重复: {step.id}")
        seen.add(step.id)

    id_set = set(ids)
    for step in plan.steps:
        for dep in step.depends_on:
            if dep not in id_set:
                issues.append(f"步骤 {step.id} 依赖不存在的步骤 {dep}")
            if dep == step.id:
                issues.append(f"步骤 {step.id} 不能依赖自身")

    if not issues:
        issues.extend(_detect_cycles(plan))

    return issues


def _detect_cycles(plan: TaskPlan) -> List[str]:
    """DFS 三色标记检测依赖环"""
    color: Dict[str, int] = {s.id: 0 for s in plan.steps}  # 0=未访问 1=访问中 2=完成
    issues: List[str] = []

    def visit(step_id: str, path: List[str]) -> None:
        if color[step_id] == 1:
            cycle = " -> ".join(path[path.index(step_id):] + [step_id])
            issues.append(f"检测到依赖环: {cycle}")
            return
        if color[step_id] == 2:
            return
        color[step_id] = 1
        step = next(s for s in plan.steps if s.id == step_id)
        for dep in step.depends_on:
            visit(dep, path + [step_id])
        color[step_id] = 2

    for step in plan.steps:
        visit(step.id, [])
    return issues


def topological_batches(plan: TaskPlan) -> List[List[TaskStep]]:
    """
    按依赖拓扑分批：同一批内的步骤互不依赖，可并行执行。
    要求计划已通过 validate_plan。
    """
    remaining = {s.id: s for s in plan.steps}
    done: set = set()
    batches: List[List[TaskStep]] = []

    while remaining:
        ready = [
            step for step in remaining.values()
            if set(step.depends_on) <= done
        ]
        if not ready:
            raise ValueError("计划存在无法满足的依赖（可能成环）")
        batches.append(ready)
        for step in ready:
            del remaining[step.id]
            done.add(step.id)
    return batches


_PLAN_PROMPT = """你是任务规划器。把用户目标拆解为可执行的步骤计划，只输出 JSON，不要输出任何其他文字。

输出格式：
{{
  "task_id": "字符串，任务标识",
  "goal": "字符串，目标复述",
  "steps": [
    {{"id": "s1", "task": "步骤描述", "depends_on": []}},
    {{"id": "s2", "task": "步骤描述", "depends_on": ["s1"]}}
  ]
}}

要求：
1. 步骤 ID 唯一，depends_on 只能引用已列出的步骤 ID；
2. 无依赖环，无自依赖；
3. 步骤数控制在 3-8 个；
4. 只输出 JSON。

用户目标：{goal}
"""


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    """从模型输出中提取 JSON（容忍代码围栏和前后缀文字）"""
    if not text:
        return None
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    else:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            text = match.group(0)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


class Planner:
    """LLM 计划生成器：生成 -> 校验 -> 携带问题重试"""

    def __init__(self, llm_client: Any, max_retries: int = 3):
        self.llm_client = llm_client
        self.max_retries = max_retries

    async def generate_plan(
        self,
        goal: str,
        *,
        prompt_template: str = _PLAN_PROMPT,
        task_id: str = "",
        validator=None,
        prompt_values: Optional[Dict[str, Any]] = None,
    ) -> TaskPlan:
        """生成并通过校验的执行计划；重试耗尽仍失败则抛 ValueError"""
        last_issues: List[str] = []
        for attempt in range(self.max_retries):
            prompt = prompt_template.format(goal=goal, task_id=task_id, **(prompt_values or {}))
            if last_issues:
                prompt += f"\n\n上一次计划校验未通过，请修正：\n" + "\n".join(
                    f"- {issue}" for issue in last_issues
                )
            raw = await self.llm_client.chat([
                {"role": "user", "content": prompt}
            ], temperature=0.2)
            data = _extract_json(raw)
            if data is None:
                last_issues = ["输出不是合法 JSON"]
                logger.warning(f"Planner 第 {attempt + 1} 次输出不是合法 JSON")
                continue

            plan = TaskPlan.from_dict(data)
            if task_id:
                plan.task_id = task_id
            issues = validator(plan) if validator else validate_plan(plan)
            if not issues:
                plan.dynamic = True
                logger.info(
                    f"Planner 生成合法计划: {len(plan.steps)} 步"
                    f"（第 {attempt + 1} 次尝试）"
                )
                return plan
            last_issues = issues
            logger.warning(f"Planner 第 {attempt + 1} 次计划校验失败: {issues}")

        raise ValueError(f"计划生成失败（重试 {self.max_retries} 次）: {last_issues}")
