"""
Deep Agent Runtime - 依赖调度器

将已校验的 TaskPlan 转为可执行批次：
- 同批步骤互不依赖，可并行执行；
- 单批可被 max_parallel 进一步切分以限制并发；
- 步骤失败后传播影响，标记下游依赖它的步骤为跳过。
"""
from __future__ import annotations

from typing import Dict, List, Set

from .planner import TaskPlan, TaskStep, topological_batches


class DependencyScheduler:
    """拓扑分批调度 + 失败影响传播"""

    def __init__(self, max_parallel: int = 4):
        if max_parallel < 1:
            raise ValueError("max_parallel 必须 >= 1")
        self.max_parallel = max_parallel

    def build_batches(self, plan: TaskPlan) -> List[List[TaskStep]]:
        """拓扑分批，并按 max_parallel 切片限制每批并发"""
        batches = topological_batches(plan)
        sliced: List[List[TaskStep]] = []
        for batch in batches:
            for i in range(0, len(batch), self.max_parallel):
                sliced.append(batch[i:i + self.max_parallel])
        return sliced

    def affected_by_failure(self, plan: TaskPlan, failed_ids: Set[str]) -> Set[str]:
        """返回因上游失败而应跳过的步骤 ID（含失败步骤自身，传递闭包）"""
        if not failed_ids:
            return set()
        downstream: Dict[str, List[str]] = {s.id: [] for s in plan.steps}
        for step in plan.steps:
            for dep in step.depends_on:
                downstream[dep].append(step.id)
        affected = set(failed_ids)
        queue = list(failed_ids)
        while queue:
            current = queue.pop()
            for nxt in downstream[current]:
                if nxt not in affected:
                    affected.add(nxt)
                    queue.append(nxt)
        return affected
