"""Research deliverables: turn a finished research task into five artifacts.

The set is deliberately small and self-contained so every research task ships
the same package:

1. ``report.md``       - the composed Markdown report (answer + reference list);
2. ``report.docx``     - the same report rendered to Word;
3. ``evidence.xlsx``   - one row per citation (source, year, PMID, link);
4. ``references.bib``  - BibTeX stubs for the cited sources;
5. ``trace.json``      - evidence assessment, conflicts, level, confidence, budget.

Word/Excel rendering needs python-docx / openpyxl. When those are missing the
Markdown/BibTeX/trace still land, and the failure is surfaced as a warning
instead of failing the whole task.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger

from knowledge.deliverables import build_xlsx, markdown_to_docx

DELIVERABLE_KIND = "deliverable"
_SAFE_KEY = re.compile(r"[^A-Za-z0-9]+")


def _bib_key(citation: Dict[str, Any], index: int) -> str:
    pmid = str(citation.get("pmid") or "").strip()
    if pmid:
        return f"pmid{pmid}"
    title = str(citation.get("title") or "").strip()
    slug = _SAFE_KEY.sub("", title)[:24]
    return f"ref{index:02d}{slug}".lower() or f"ref{index:02d}"


def _bib_escape(value: Any) -> str:
    return str(value or "").replace("{", "").replace("}", "").replace("\n", " ").strip()


def _report_with_references(answer: str, citations: List[Dict[str, Any]]) -> str:
    lines = [answer.strip()] if answer.strip() else []
    if citations:
        lines.append("\n## 参考来源\n")
        for citation in citations:
            title = citation.get("title") or citation.get("id") or "未命名来源"
            year = citation.get("year") or "n/a"
            url = citation.get("url") or ""
            pmid = citation.get("pmid") or ""
            label = f"- [{citation.get('id') or citation.get('index')}] {title}（{year}）"
            if pmid:
                label += f" PMID: {pmid}"
            if url:
                label += f" {url}"
            lines.append(label)
    return "\n".join(lines).strip() + "\n"


def _build_bibtex(citations: List[Dict[str, Any]]) -> str:
    entries: List[str] = []
    for index, citation in enumerate(citations, 1):
        key = _bib_key(citation, index)
        fields = [
            ("title", _bib_escape(citation.get("title"))),
            ("year", _bib_escape(citation.get("year"))),
            ("note", _bib_escape(citation.get("source"))),
        ]
        pmid = _bib_escape(citation.get("pmid"))
        url = _bib_escape(citation.get("url"))
        if pmid:
            fields.append(("pmid", pmid))
        if url:
            fields.append(("url", url))
        body = ",\n  ".join(f"{name} = {{{value}}}" for name, value in fields if value)
        entries.append(f"@misc{{{key},\n  {body}\n}}")
    return "\n\n".join(entries) + ("\n" if entries else "")


def _build_trace(task: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "task_id": task.get("id"),
        "title": task.get("title"),
        "question": task.get("input"),
        "mode": task.get("mode"),
        "evidence_assessment": result.get("evidence_assessment"),
        "conflicts": result.get("conflicts") or [],
        "evidence_level": result.get("evidence_level"),
        "confidence": result.get("confidence"),
        "citations": result.get("citations") or [],
        "agents_involved": result.get("agents_involved") or [],
        "warnings": result.get("warnings") or [],
        "steps": result.get("steps") or {},
        "budget": result.get("budget") or {},
        "used_tools": result.get("used_tools"),
    }


def _write_text(path: Path, text: str) -> int:
    path.write_text(text, encoding="utf-8")
    return path.stat().st_size


def build_research_deliverables(
    task: Dict[str, Any],
    result: Dict[str, Any],
    output_dir: str,
) -> tuple[List[Dict[str, Any]], List[str]]:
    """Materialize the five deliverables; return (artifact payloads, warnings).

    Each artifact matches ``SQLiteStore.add_task_artifact`` keyword arguments and
    carries a ``metadata.deliverable_type`` tag for the task center.
    """
    task_id = str(task.get("id") or "")
    base = Path(output_dir).expanduser().resolve()
    artifacts: List[Dict[str, Any]] = []
    citations = [c for c in (result.get("citations") or []) if isinstance(c, dict)]
    answer = str(result.get("answer") or "")
    title = str(task.get("title") or task_id or "研究报告")

    def register(name: str, kind: str, mime: str, size: int, description: str) -> None:
        artifacts.append({
            "kind": DELIVERABLE_KIND,
            "name": name,
            "path": str(base / name),
            "mime_type": mime,
            "size_bytes": size,
            "metadata": {"deliverable_type": kind, "description": description, "task_id": task_id},
        })

    def attempt(kind: str, name: str, mime: str, description: str, writer) -> Optional[str]:
        try:
            size = writer(base / name)
        except Exception as exc:  # noqa: BLE001 - a missing renderer must not fail the task
            logger.warning(f"交付物生成失败 {name}: {exc}")
            return f"{name} 生成失败: {exc}"
        register(name, kind, mime, size, description)
        return None

    base.mkdir(parents=True, exist_ok=True)
    warnings: List[str] = []

    markdown = _report_with_references(answer, citations)
    for warning in [
        attempt("report_markdown", "report.md", "text/markdown", "研究报告（Markdown）",
                lambda path: _write_text(path, markdown)),
        attempt("report_docx", "report.docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "研究报告（Word）",
                lambda path: _stat(markdown_to_docx(markdown, str(path), title=title))),
        attempt("evidence_table", "evidence.xlsx",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "证据与引用清单（Excel）",
                lambda path: _stat(_write_evidence_xlsx(path, citations))),
        attempt("references_bib", "references.bib", "text/x-bibtex", "参考文献（BibTeX）",
                lambda path: _write_text(path, _build_bibtex(citations))),
        attempt("evidence_trace", "trace.json", "application/json", "证据轨迹与评估（JSON）",
                lambda path: _write_text(path, json.dumps(_build_trace(task, result), ensure_ascii=False, indent=2))),
    ]:
        if warning:
            warnings.append(warning)
    return artifacts, warnings


def _stat(path: str) -> int:
    return Path(path).stat().st_size


def _write_evidence_xlsx(path: Path, citations: List[Dict[str, Any]]) -> str:
    headers = ["序号", "引用ID", "标题", "来源类型", "年份", "PMID", "DOI", "链接"]
    rows = [
        [
            citation.get("index", index),
            citation.get("id") or "",
            citation.get("title") or "",
            citation.get("source") or "",
            citation.get("year") or "",
            citation.get("pmid") or "",
            citation.get("doi") or "",
            citation.get("url") or "",
        ]
        for index, citation in enumerate(citations, 1)
    ]
    return build_xlsx(headers, rows, str(path), sheet_name="证据清单")


__all__ = ["DELIVERABLE_KIND", "build_research_deliverables"]
