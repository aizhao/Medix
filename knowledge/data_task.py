"""Data task template: deterministic CSV/TSV analysis packaged as a task.

Two-step DAG:

    analyze -> report

- ``analyze``: column profiling, distribution and Pearson correlation;
- ``report``: markdown/docx report plus an Excel workbook of the analysis.
"""
from __future__ import annotations

import os
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List

from loguru import logger

from agents.runtime.planner import TaskPlan, TaskStep
from knowledge.data_analysis import AnalysisResult, analyze_table, to_markdown
from knowledge.deliverables import result_to_docx, result_to_xlsx

DATA_STEPS = ("analyze", "report")


def _workspace_dir() -> Path:
    return Path(os.getenv("MEDIX_WORKSPACE_DIR", "data/workspace"))


class DataTemplate:
    """Plan + step handlers for ``mode=data`` tasks."""

    def build_plan(self, task: Dict[str, Any]) -> TaskPlan:
        return TaskPlan(
            task_id=str(task["id"]),
            goal=str(task["title"]),
            steps=[
                TaskStep(id="analyze", task="解析表格并统计分布"),
                TaskStep(id="report", task="生成数据分析报告", depends_on=["analyze"]),
            ],
        )

    async def handle_step(
        self,
        step: TaskStep,
        inputs: Dict[str, Any],
        *,
        source_path: str,
        source_name: str = "",
        task_id: str = "",
        question: str = "",
        token_sink=None,
        event_sink=None,
    ) -> Dict[str, Any]:
        if step.id == "analyze":
            if not source_path:
                raise ValueError("数据任务缺少上传文件")
            result = analyze_table(source_path)
            summary = {
                "rows": result.row_count,
                "columns": len(result.headers),
                "numeric": result.numeric_columns,
                "missing": result.missing_total,
                "correlations": len(result.correlations),
            }
            if token_sink:
                await token_sink(
                    f"已分析 {summary['rows']} 行 × {summary['columns']} 列，"
                    f"数值列 {len(summary['numeric'])} 个，相关性 {summary['correlations']} 组。"
                )
            if event_sink:
                await event_sink("data_analyzed", summary)
            return {"answer": "", "analysis": asdict(result), "citations": [], "warnings": []}

        if step.id == "report":
            data = (inputs.get("analyze") or {}).get("analysis")
            if not data:
                raise ValueError("缺少分析结果，无法生成报告")
            result = AnalysisResult(**data)
            markdown = to_markdown(result)
            out_dir = _workspace_dir() / "tasks" / task_id
            out_dir.mkdir(parents=True, exist_ok=True)
            md_path = out_dir / "data-report.md"
            md_path.write_text(markdown, encoding="utf-8")
            artifacts: List[Dict[str, Any]] = [
                {
                    "kind": "deliverable",
                    "name": "data-report.md",
                    "path": str(md_path),
                    "mime_type": "text/markdown",
                    "size_bytes": md_path.stat().st_size,
                }
            ]
            docx_path = out_dir / "data-report.docx"
            xlsx_path = out_dir / "data-evidence.xlsx"
            try:
                result_to_docx(result, str(docx_path), title="数据分析报告")
                artifacts.append(
                    {
                        "kind": "deliverable",
                        "name": "data-report.docx",
                        "path": str(docx_path),
                        "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        "size_bytes": docx_path.stat().st_size,
                    }
                )
            except Exception as exc:  # noqa: BLE001 - markdown report is still usable
                logger.warning(f"数据报告 docx 生成失败: {exc}")
            try:
                result_to_xlsx(result, str(xlsx_path))
                artifacts.append(
                    {
                        "kind": "deliverable",
                        "name": "data-evidence.xlsx",
                        "path": str(xlsx_path),
                        "mime_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        "size_bytes": xlsx_path.stat().st_size,
                    }
                )
            except Exception as exc:  # noqa: BLE001 - markdown report is still usable
                logger.warning(f"数据报告 xlsx 生成失败: {exc}")
            if token_sink:
                await token_sink(markdown)
            if event_sink:
                await event_sink("data_report", {"artifacts": len(artifacts)})
            return {
                "answer": markdown,
                "artifacts": artifacts,
                "citations": [],
                "warnings": [],
                "analysis": data,
            }

        raise ValueError(f"未知数据步骤: {step.id}")
