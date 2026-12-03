"""消融实验框架

量化各组件对整体效果的贡献：

- 组件开关：metric_fn 接收 {组件: 是否启用} 的开关字典，返回指标字典
- 变体生成：默认生成"单组件关闭"变体（A/B/C/...），也支持自定义变体
- 多轮运行取平均，消除随机波动
- 与全量基线对比，输出各指标增量（delta）与 Markdown 报告

典型用法：

    study = AblationStudy(
        components=["medrgag", "rerank", "compression", "checkpoint"],
        metric_fn=lambda toggles: {"accuracy": 0.9 if toggles["medrgag"] else 0.8},
    )
    result = await study.run(runs=3)
    print(study.to_markdown(result))
"""
from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple, Union

from loguru import logger

MetricFn = Callable[[Dict[str, bool]], Union[Dict[str, float], Awaitable[Dict[str, float]]]]


@dataclass
class AblationVariant:
    """一个消融变体"""
    name: str
    disabled: Tuple[str, ...]
    metrics: Dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "disabled": list(self.disabled),
            "metrics": dict(self.metrics),
        }


@dataclass
class AblationResult:
    """消融实验结果：基线 + 各变体 + 增量"""
    components: List[str]
    baseline: AblationVariant
    variants: List[AblationVariant]
    runs: int = 1

    @property
    def deltas(self) -> List[Dict[str, Any]]:
        """各变体相对基线的指标增量（正值=变体更差，即该组件有贡献）"""
        out: List[Dict[str, Any]] = []
        for variant in self.variants:
            row: Dict[str, Any] = {"name": variant.name, "disabled": list(variant.disabled)}
            for metric, base_value in self.baseline.metrics.items():
                row[metric] = variant.metrics.get(metric)
                row[f"delta_{metric}"] = round(
                    base_value - variant.metrics.get(metric, 0.0), 4
                )
            out.append(row)
        return out

    def to_dict(self) -> Dict[str, Any]:
        return {
            "components": list(self.components),
            "runs": self.runs,
            "baseline": self.baseline.to_dict(),
            "variants": [v.to_dict() for v in self.variants],
        }


class AblationStudy:
    """消融实验执行器"""

    def __init__(
        self,
        components: Sequence[str],
        metric_fn: MetricFn,
        baseline_name: str = "全量基线",
    ):
        if not components:
            raise ValueError("至少需要一个组件才能做消融")
        self.components = list(components)
        self.metric_fn = metric_fn
        self.baseline_name = baseline_name

    def _toggles(self, disabled: Sequence[str]) -> Dict[str, bool]:
        off = set(disabled)
        unknown = off - set(self.components)
        if unknown:
            raise ValueError(f"未知组件: {sorted(unknown)}，可选 {self.components}")
        return {c: c not in off for c in self.components}

    def build_variants(self, custom: Optional[Sequence[Tuple[str, Sequence[str]]]] = None) -> List[AblationVariant]:
        """默认单组件关闭变体；custom 可追加自定义变体 (名称, 关闭组件)"""
        variants = [
            AblationVariant(name=f"无 {c}", disabled=(c,))
            for c in self.components
        ]
        for name, disabled in custom or []:
            self._toggles(disabled)  # 校验组件名
            variants.append(AblationVariant(name=name, disabled=tuple(disabled)))
        return variants

    async def run(
        self,
        runs: int = 1,
        custom_variants: Optional[Sequence[Tuple[str, Sequence[str]]]] = None,
    ) -> AblationResult:
        """执行消融：基线 + 各变体各跑 runs 轮取平均"""
        if runs < 1:
            raise ValueError("runs 至少为 1")

        baseline_metrics = await self._run_repeated(self._toggles(()), runs)
        baseline = AblationVariant(name=self.baseline_name, disabled=(), metrics=baseline_metrics)

        variants: List[AblationVariant] = []
        for variant in self.build_variants(custom_variants):
            toggles = self._toggles(variant.disabled)
            variant.metrics = await self._run_repeated(toggles, runs)
            variants.append(variant)
            logger.info(
                f"Ablation '{variant.name}' done: {variant.metrics}"
            )

        return AblationResult(
            components=self.components,
            baseline=baseline,
            variants=variants,
            runs=runs,
        )

    async def _run_repeated(self, toggles: Dict[str, bool], runs: int) -> Dict[str, float]:
        collected: List[Dict[str, float]] = []
        for _ in range(runs):
            result = self.metric_fn(dict(toggles))
            if inspect.isawaitable(result):
                result = await result
            collected.append(dict(result))
        return _average_metrics(collected)

    # ------------------------------------------------------------------
    # 报告
    # ------------------------------------------------------------------

    def to_markdown(self, result: AblationResult) -> str:
        """消融结果 Markdown 报告"""
        metric_names = list(result.baseline.metrics)
        lines = [
            "# 消融实验报告",
            "",
            f"- 组件：{', '.join(result.components)}",
            f"- 每变体运行轮数：{result.runs}",
            "",
            "## 结果对比",
            "",
            "| 变体 | " + " | ".join(metric_names) + " |" + "".join(f" Δ{name}" for name in metric_names) + " |",
            "| --- | " + " | ".join(["---"] * (len(metric_names) * 2)) + " |",
        ]
        base = result.baseline.metrics
        rows = [result.baseline] + result.variants
        for variant in rows:
            cells = [variant.name]
            for name in metric_names:
                cells.append(_fmt(variant.metrics.get(name)))
            for name in metric_names:
                if variant is result.baseline:
                    cells.append("-")
                else:
                    cells.append(f"{base.get(name, 0.0) - variant.metrics.get(name, 0.0):+.4f}")
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")
        lines.append("> Δ = 基线 - 变体；正值表示关闭该组件导致指标下降（组件有正向贡献）。")
        lines.append("")
        return "\n".join(lines)


def _average_metrics(metrics_list: List[Dict[str, float]]) -> Dict[str, float]:
    if not metrics_list:
        return {}
    names = set().union(*(m.keys() for m in metrics_list))
    return {
        name: round(sum(m.get(name, 0.0) for m in metrics_list) / len(metrics_list), 6)
        for name in sorted(names)
    }


def _fmt(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:.4f}"


def run_sync_study(
    components: Sequence[str],
    metric_fn: MetricFn,
    runs: int = 1,
    custom_variants: Optional[Sequence[Tuple[str, Sequence[str]]]] = None,
) -> AblationResult:
    """同步便捷入口：把同步 metric_fn 的结果直接汇总"""
    return asyncio.run(
        AblationStudy(components, metric_fn).run(runs=runs, custom_variants=custom_variants)
    )
