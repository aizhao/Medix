"""Document task template: parse a document into a structured markdown report.

Deterministic two-step DAG:

    parse -> report

- ``parse``:  use the shared parser to extract headings, tables and text;
- ``report``: render a markdown overview plus docx/markdown deliverables.

The template never calls an LLM, so it works whenever the parser does.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger

from agents.runtime.planner import TaskPlan, TaskStep
from knowledge.deliverables import markdown_to_docx
from knowledge.parser import BlockType, parse_document

DOCUMENT_STEPS = ("parse", "report")
MAX_OUTLINE = 60
MAX_PREVIEW_CHARS = 4000
MAX_TABLES = 10


def _workspace_dir() -> Path:
    return Path(os.getenv("MEDIX_WORKSPACE_DIR", "data/workspace"))


def _summarize(document: Any, source_name: str = "") -> Dict[str, Any]:
    headings = document.headings()
    outline = [
        {"level": node.level, "title": (f"{node.number} {node.title}").strip(), "path": node.full_path()}
        for node in headings[:MAX_OUTLINE]
    ]
    if not outline:
        # Markdown/text documents keep "#" headings as blocks without an
        # outline tree, so surface them directly.
        for block in document.clean_blocks:
            if block.block_type != BlockType.HEADING or not block.text.strip():
                continue
            raw = block.text.strip()
            level = len(raw) - len(raw.lstrip("#"))
            title = raw.lstrip("#").strip()
            outline.append({"level": max(1, level), "title": title, "path": title})
            if len(outline) >= MAX_OUTLINE:
                break
    paragraphs = [block.text.strip() for block in document.clean_blocks if block.text and block.text.strip()]
    text = "\n".join(paragraphs)
    tables = [
        {
            "caption": table.caption,
            "rows": len(table.rows),
            "columns": len(table.header_paths),
        }
        for table in document.tables[:MAX_TABLES]
    ]
    pages = max((block.page for block in document.blocks), default=0)
    return {
        "format": document.format,
        "filename": source_name or document.metadata.get("filename") or Path(document.source_path).name,
        "blocks": len(document.blocks),
        "clean_blocks": len(document.clean_blocks),
        "paragraphs": len(paragraphs),
        "pages": pages,
        "headings": len(outline),
        "tables": len(document.tables),
        "outline": outline,
        "table_summaries": tables,
        "text_chars": len(text),
        "preview": text[:MAX_PREVIEW_CHARS],
    }


def _render_report(filename: str, summary: Dict[str, Any]) -> str:
    lines: List[str] = [f"# 文档分析报告 · {filename}", ""]
    lines.append(
        f"- 格式：{summary.get('format') or '未知'}；页数：{summary.get('pages') or '—'}；"
        f"段落：{summary.get('paragraphs', 0)}；标题：{summary.get('headings', 0)}；"
        f"表格：{summary.get('tables', 0)}；正文字符：{summary.get('text_chars', 0)}"
    )
    lines.append("")
    outline = summary.get("outline") or []
    if outline:
        lines.append("## 章节结构")
        lines.append("")
        for node in outline:
            indent = "  " * max(0, int(node.get("level") or 1) - 1)
            lines.append(f"{indent}- {node.get('title') or node.get('path')}")
        lines.append("")
    tables = summary.get("table_summaries") or []
    if tables:
        lines.append("## 表格概览")
        lines.append("")
        lines.append("| 表格 | 行数 | 列数 |")
        lines.append("| --- | --- | --- |")
        for table in tables:
            caption = str(table.get("caption") or "未命名表格").replace("|", "/")
            lines.append(f"| {caption} | {table.get('rows', 0)} | {table.get('columns', 0)} |")
        lines.append("")
    preview = str(summary.get("preview") or "").strip()
    if preview:
        lines.append("## 正文预览")
        lines.append("")
        lines.append(preview)
        lines.append("")
    return "\n".join(lines).strip() + "\n"


class DocumentTemplate:
    """Plan + step handlers for ``mode=document`` tasks."""

    def build_plan(self, task: Dict[str, Any]) -> TaskPlan:
        return TaskPlan(
            task_id=str(task["id"]),
            goal=str(task["title"]),
            steps=[
                TaskStep(id="parse", task="解析文档结构"),
                TaskStep(id="report", task="生成文档分析报告", depends_on=["parse"]),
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
        if step.id == "parse":
            if not source_path:
                raise ValueError("文档任务缺少上传文件")
            document = parse_document(source_path)
            summary = _summarize(document, source_name)
            if token_sink:
                await token_sink(
                    f"已解析 {summary['filename']}：{summary['paragraphs']} 个段落、"
                    f"{summary['headings']} 个标题、{summary['tables']} 个表格。"
                )
            if event_sink:
                await event_sink(
                    "document_parsed",
                    {
                        "format": summary["format"],
                        "paragraphs": summary["paragraphs"],
                        "headings": summary["headings"],
                        "tables": summary["tables"],
                    },
                )
            return {"answer": "", "document": summary, "citations": [], "warnings": []}

        if step.id == "report":
            parse_output = inputs.get("parse") or {}
            summary = parse_output.get("document") or {}
            if not summary:
                raise ValueError("缺少解析结果，无法生成报告")
            filename = str(summary.get("filename") or question or "document")
            markdown = _render_report(filename, summary)
            out_dir = _workspace_dir() / "tasks" / task_id
            out_dir.mkdir(parents=True, exist_ok=True)
            md_path = out_dir / "document-report.md"
            md_path.write_text(markdown, encoding="utf-8")
            artifacts = [
                {
                    "kind": "deliverable",
                    "name": "document-report.md",
                    "path": str(md_path),
                    "mime_type": "text/markdown",
                    "size_bytes": md_path.stat().st_size,
                }
            ]
            try:
                docx_path = out_dir / "document-report.docx"
                markdown_to_docx(markdown, str(docx_path), title=f"文档分析报告 · {filename}")
                artifacts.append(
                    {
                        "kind": "deliverable",
                        "name": "document-report.docx",
                        "path": str(docx_path),
                        "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        "size_bytes": docx_path.stat().st_size,
                    }
                )
            except Exception as exc:  # noqa: BLE001 - markdown report is still usable
                logger.warning(f"文档报告 docx 生成失败: {exc}")
            if token_sink:
                await token_sink(markdown)
            if event_sink:
                await event_sink("document_report", {"artifacts": len(artifacts)})
            return {
                "answer": markdown,
                "artifacts": artifacts,
                "citations": [],
                "warnings": [],
                "document": summary,
            }

        raise ValueError(f"未知文档步骤: {step.id}")
