"""任务轨迹评测

对任务执行轨迹做结构化评测，输出指标与加权综合得分：

- ExecutionReport -> 步骤成功率 / 失败 / 跳过 / 中止统计
- TraceRecorder -> 各事件类型成功率与耗时分布
- BudgetManager -> 预算利用率与耗尽情况
- 加权综合得分（0-100）+ 判定（通过 / 警告 / 不通过）+ Markdown 报告

得分权重：步骤 60%、轨迹 20%、预算 20%（缺失的维度自动重归一化）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from loguru import logger

from agents.runtime.budget_manager import BudgetManager
from agents.runtime.executor import ExecutionReport
from core.trace_viz import STATUS_ERROR, STATUS_OK, STATUS_SKIPPED, TraceRecorder

PASS_THRESHOLD = 85.0
WARN_THRESHOLD = 60.0

_DEFAULT_WEIGHTS = {"steps": 0.6, "trace": 0.2, "budget": 0.2}


@dataclass
class TrajectoryEvalResult:
    """轨迹评测结果"""
    task_id: str
    step_metrics: Dict[str, Any]
    trace_metrics: Optional[Dict[str, Any]] = None
    budget_metrics: Optional[Dict[str, Any]] = None
    score: float = 0.0
    verdict: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "step_metrics": dict(self.step_metrics),
            "trace_metrics": dict(self.trace_metrics) if self.trace_metrics else None,
            "budget_metrics": dict(self.budget_metrics) if self.budget_metrics else None,
            "score": self.score,
            "verdict": self.verdict,
        }


# ---------------------------------------------------------------------------
# 各维度指标
# ---------------------------------------------------------------------------

def evaluate_execution_report(report: ExecutionReport) -> Dict[str, Any]:
    """步骤维度：成功率、失败、跳过、中止"""
    total = len(report.results)
    succeeded = report.succeeded_count
    failed = len(report.failed)
    skipped = len(report.skipped)
    executed = total - skipped
    metrics = {
        "total": total,
        "succeeded": succeeded,
        "failed": failed,
        "skipped": skipped,
        "aborted": report.aborted,
        "success_rate": (succeeded / executed) if executed else 1.0,
        "skip_rate": (skipped / total) if total else 0.0,
        "errors": [
            {"step_id": report.results[sid].step_id, "error": report.results[sid].error}
            for sid in report.failed
            if sid in report.results and report.results[sid].error
        ],
    }
    logger.debug(
        f"Trajectory steps: {succeeded}/{executed} succeeded, "
        f"{failed} failed, {skipped} skipped"
    )
    return metrics


def evaluate_trace(recorder: TraceRecorder) -> Dict[str, Any]:
    """轨迹维度：各事件类型成功率与平均耗时"""
    by_kind: Dict[str, Dict[str, Any]] = {}
    closed = recorder.closed_events()
    for event in closed:
        entry = by_kind.setdefault(event.kind, {
            "count": 0, "ok": 0, "error": 0, "skipped": 0,
            "durations": [],
        })
        entry["count"] += 1
        if event.status == STATUS_OK:
            entry["ok"] += 1
        elif event.status == STATUS_ERROR:
            entry["error"] += 1
        elif event.status == STATUS_SKIPPED:
            entry["skipped"] += 1
        if event.duration is not None:
            entry["durations"].append(event.duration)

    kinds = {}
    for kind, entry in by_kind.items():
        decided = entry["ok"] + entry["error"]
        durations = entry["durations"]
        kinds[kind] = {
            "count": entry["count"],
            "ok": entry["ok"],
            "error": entry["error"],
            "skipped": entry["skipped"],
            "success_rate": (entry["ok"] / decided) if decided else 1.0,
            "avg_duration": sum(durations) / len(durations) if durations else None,
        }
    metrics = {
        "total_span": recorder.total_span(),
        "open_count": len(recorder.open_events()),
        "kinds": kinds,
    }
    logger.debug(f"Trajectory trace kinds: {sorted(kinds)}")
    return metrics


def evaluate_budget(manager: BudgetManager) -> Dict[str, Any]:
    """预算维度：利用率与耗尽情况"""
    budgets = {}
    exhausted = []
    for name, budget in manager.budgets.items():
        budgets[name] = {
            "limit": budget.limit,
            "used": budget.used,
            "remaining": budget.remaining,
            "ratio": budget.ratio if budget.limit is not None else None,
            "exhausted": budget.exhausted,
        }
        if budget.exhausted:
            exhausted.append(name)
    metrics = {
        "budgets": budgets,
        "exhausted": exhausted,
        "warnings": len(manager._warned),
        "warn_ratio": manager.warn_ratio,
    }
    logger.debug(f"Trajectory budget: exhausted={exhausted}")
    return metrics


# ---------------------------------------------------------------------------
# 综合评分
# ---------------------------------------------------------------------------

def score_trajectory(
    step_metrics: Dict[str, Any],
    trace_metrics: Optional[Dict[str, Any]] = None,
    budget_metrics: Optional[Dict[str, Any]] = None,
) -> float:
    """加权综合得分（0-100），缺失维度按剩余权重重归一化"""
    components: Dict[str, float] = {}
    components["steps"] = float(step_metrics["success_rate"]) * 100

    if trace_metrics is not None:
        kinds = trace_metrics["kinds"]
        rates = [k["success_rate"] for k in kinds.values() if k["count"] > 0]
        components["trace"] = (sum(rates) / len(rates)) * 100 if rates else 100.0

    if budget_metrics is not None:
        penalty = 0.0
        for name, b in budget_metrics["budgets"].items():
            if b["exhausted"]:
                penalty += 40
            elif b["limit"] is not None and b["ratio"] > 0.95:
                penalty += 10
        components["budget"] = max(0.0, 100 - penalty)

    weights = {k: _DEFAULT_WEIGHTS[k] for k in components}
    total_weight = sum(weights.values())
    score = sum(components[k] * weights[k] for k in components) / total_weight
    return round(min(100.0, max(0.0, score)), 1)


def evaluate_trajectory(
    report: ExecutionReport,
    trace: Optional[TraceRecorder] = None,
    budget: Optional[BudgetManager] = None,
) -> TrajectoryEvalResult:
    """汇总评测：指标 + 得分 + 判定"""
    step_metrics = evaluate_execution_report(report)
    trace_metrics = evaluate_trace(trace) if trace is not None else None
    budget_metrics = evaluate_budget(budget) if budget is not None else None
    score = score_trajectory(step_metrics, trace_metrics, budget_metrics)
    if score >= PASS_THRESHOLD:
        verdict = "通过"
    elif score >= WARN_THRESHOLD:
        verdict = "警告"
    else:
        verdict = "不通过"
    return TrajectoryEvalResult(
        task_id=report.task_id,
        step_metrics=step_metrics,
        trace_metrics=trace_metrics,
        budget_metrics=budget_metrics,
        score=score,
        verdict=verdict,
    )


# ---------------------------------------------------------------------------
# 报告
# ---------------------------------------------------------------------------

def trajectory_to_markdown(result: TrajectoryEvalResult) -> str:
    """评测结果 Markdown 报告"""
    lines = [
        "# 任务轨迹评测报告",
        "",
        f"- 任务：{result.task_id}",
        f"- 综合得分：**{result.score}** / 100",
        f"- 判定：{result.verdict}",
        "",
        "## 步骤执行",
        "",
    ]
    s = result.step_metrics
    lines.append(f"- 总步骤 {s['total']}：成功 {s['succeeded']}，失败 {s['failed']}，跳过 {s['skipped']}"
                 + ("，中途中止" if s["aborted"] else ""))
    lines.append(f"- 成功率：{s['success_rate']:.1%}，跳过率：{s['skip_rate']:.1%}")
    for item in s["errors"]:
        lines.append(f"- 失败 `{item['step_id']}`：{item['error']}")
    lines.append("")

    if result.trace_metrics:
        lines.append("## 轨迹耗时")
        lines.append("")
        lines.append("| 类型 | 数量 | 成功 | 失败 | 跳过 | 成功率 | 平均耗时 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for kind, k in sorted(result.trace_metrics["kinds"].items()):
            avg = f"{k['avg_duration']:.2f}s" if k["avg_duration"] is not None else "-"
            lines.append(
                f"| {kind} | {k['count']} | {k['ok']} | {k['error']} | {k['skipped']} | "
                f"{k['success_rate']:.1%} | {avg} |"
            )
        lines.append("")

    if result.budget_metrics:
        lines.append("## 预算使用")
        lines.append("")
        lines.append("| 预算 | 限额 | 已用 | 利用率 | 状态 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for name, b in result.budget_metrics["budgets"].items():
            limit = "-" if b["limit"] is None else str(b["limit"])
            ratio = "-" if b["ratio"] is None else f"{b['ratio']:.1%}"
            status = "耗尽" if b["exhausted"] else "正常"
            lines.append(f"| {name} | {limit} | {b['used']} | {ratio} | {status} |")
        lines.append("")

    return "\n".join(lines)
