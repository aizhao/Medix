"""交付物生成

将研究产物输出为可交付的文档：
- Markdown 报告 -> Word (.docx)，支持标题/列表/表格/粗体
- 表格数据 -> Excel (.xlsx)，带表头样式与冻结窗格
- AnalysisResult -> Excel 多工作表（概览/数值统计/相关性/预览）

依赖 python-docx 与 openpyxl。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from loguru import logger

from knowledge.data_analysis import to_markdown


# ---------------------------------------------------------------------------
# Markdown -> Word
# ---------------------------------------------------------------------------

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET_RE = re.compile(r"^[-*]\s+(.*)$")
_NUMBER_RE = re.compile(r"^\d+[.)]\s+(.*)$")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_CODE_RE = re.compile(r"`([^`]+)`")


def _is_table_separator(cells: List[str]) -> bool:
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", c.strip()) for c in cells)


def _parse_table_row(line: str) -> List[str]:
    cells = line.strip().strip("|").split("|")
    return [c.strip() for c in cells]


def _add_inline_runs(paragraph: Any, text: str) -> None:
    """按 **粗体** 与 `行内代码` 切分文本写入 runs"""
    parts = _BOLD_RE.split(text)
    for i, part in enumerate(parts):
        if not part:
            continue
        if i % 2 == 1:
            run = paragraph.add_run(part)
            run.bold = True
            continue
        for j, code_part in enumerate(_CODE_RE.split(part)):
            if not code_part:
                continue
            run = paragraph.add_run(code_part)
            if j % 2 == 1:
                run.font.name = "Courier New"


def markdown_to_docx(
    markdown_text: str,
    output_path: str,
    title: Optional[str] = None,
) -> str:
    """把 Markdown 文本渲染为 Word 文档，返回输出路径

    支持：# 标题、- 列表、1. 编号列表、| 表格 |、**粗体**、`行内代码`。
    """
    import docx

    document = docx.Document()
    if title:
        document.add_heading(title, level=0)

    lines = markdown_text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]

        if not line.strip():
            i += 1
            continue

        heading = _HEADING_RE.match(line)
        if heading:
            level = min(len(heading.group(1)), 4)
            document.add_heading(heading.group(2).strip(), level=level)
            i += 1
            continue

        bullet = _BULLET_RE.match(line)
        if bullet:
            p = document.add_paragraph(style="List Bullet")
            _add_inline_runs(p, bullet.group(1))
            i += 1
            continue

        number = _NUMBER_RE.match(line)
        if number:
            p = document.add_paragraph(style="List Number")
            _add_inline_runs(p, number.group(1))
            i += 1
            continue

        if "|" in line:
            table_lines = [line]
            j = i + 1
            while j < len(lines) and "|" in lines[j]:
                table_lines.append(lines[j])
                j += 1
            header_cells = _parse_table_row(table_lines[0])
            body_rows: List[List[str]] = []
            for tline in table_lines[1:]:
                cells = _parse_table_row(tline)
                if _is_table_separator(cells):
                    continue
                body_rows.append(cells)
            if header_cells:
                table = document.add_table(rows=1, cols=len(header_cells))
                table.style = "Table Grid"
                for col, text in enumerate(header_cells):
                    cell = table.rows[0].cells[col]
                    cell.text = ""
                    _add_inline_runs(cell.paragraphs[0], text)
                    for run in cell.paragraphs[0].runs:
                        run.bold = True
                for row_cells in body_rows:
                    row = table.add_row().cells
                    for col, text in enumerate(row_cells[:len(header_cells)]):
                        row[col].text = ""
                        _add_inline_runs(row[col].paragraphs[0], text)
                i = j
                continue

        p = document.add_paragraph()
        _add_inline_runs(p, line)
        i += 1

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(output))
    logger.info(f"Saved docx: {output} ({len(document.paragraphs)} paragraphs)")
    return str(output)


# ---------------------------------------------------------------------------
# 表格 -> Excel
# ---------------------------------------------------------------------------

def build_xlsx(
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    output_path: str,
    sheet_name: str = "Sheet1",
) -> str:
    """把表头与数据行写入 Excel，返回输出路径"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name
    ws.append(list(headers))
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center")
    for row in rows:
        ws.append(["" if v is None else v for v in row])
    ws.freeze_panes = "A2"

    for idx, header in enumerate(headers, start=1):
        col_letter = ws.cell(row=1, column=idx).column_letter
        width = max(len(str(header)) * 2, 8)
        for row in ws.iter_rows(min_col=idx, max_col=idx, min_row=2):
            for cell in row:
                if cell.value is not None:
                    width = max(width, min(len(str(cell.value)) * 2, 40))
        ws.column_dimensions[col_letter].width = width

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output))
    logger.info(f"Saved xlsx: {output} ({len(headers)} cols x {len(rows)} rows)")
    return str(output)


# ---------------------------------------------------------------------------
# AnalysisResult -> Excel / Word
# ---------------------------------------------------------------------------

def _num(value: Any) -> Any:
    return value if value is not None else ""


def result_to_xlsx(result: Any, output_path: str) -> str:
    """把 AnalysisResult 导出为多工作表 Excel"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    wb = Workbook()

    ws = wb.active
    ws.title = "列概览"
    ws.append(["列名", "类型", "样本数", "缺失", "关键统计"])
    for col in result.columns:
        highlight = ""
        if col["type"] == "numeric":
            highlight = f"均值 {col.get('mean', '')}，范围 {_num(col.get('min'))} ~ {_num(col.get('max'))}"
        elif col["type"] == "categorical":
            highlight = f"{col['n_unique']} 类，众数 {col.get('mode', '')}"
        elif col["type"] == "datetime":
            highlight = f"{col.get('min', '')} ~ {col.get('max', '')}"
        elif col["type"] == "text":
            highlight = f"平均长度 {col.get('avg_length', '')}"
        ws.append([col["name"], col["type"], col.get("valid", col["count"]),
                   col.get("missing", 0), highlight])

    numeric_cols = [c for c in result.columns if c["type"] == "numeric" and c.get("valid")]
    if numeric_cols:
        ws2 = wb.create_sheet("数值统计")
        ws2.append(["列名", "均值", "中位数", "标准差", "最小", "Q1", "Q3", "最大"])
        for col in numeric_cols:
            ws2.append([col["name"], _num(col.get("mean")), _num(col.get("median")),
                        _num(col.get("std")), _num(col.get("min")), _num(col.get("q1")),
                        _num(col.get("q3")), _num(col.get("max"))])

    if result.correlations:
        ws3 = wb.create_sheet("相关性")
        ws3.append(["列 A", "列 B", "样本数", "Pearson r"])
        for item in result.correlations:
            ws3.append([item["x"], item["y"], item["n"], item["pearson"]])

    if result.preview:
        ws4 = wb.create_sheet("数据预览")
        ws4.append(list(result.headers))
        for row in result.preview:
            ws4.append(list(row))

    for sheet in wb.worksheets:
        for cell in sheet[1]:
            cell.font = Font(bold=True)
            cell.alignment = Alignment(horizontal="center")
        sheet.freeze_panes = "A2"

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output))
    logger.info(f"Saved analysis xlsx: {output} ({len(wb.sheetnames)} sheets)")
    return str(output)


def result_to_docx(result: Any, output_path: str, title: Optional[str] = None) -> str:
    """把 AnalysisResult 渲染为 Word 报告（复用 Markdown 报告）"""
    return markdown_to_docx(to_markdown(result), output_path, title=title)


# ---------------------------------------------------------------------------
# 工作流封装
# ---------------------------------------------------------------------------

class DeliverableBuilder:
    """交付物构建器：统一入口，按扩展名选择输出格式"""

    def build(self, markdown_text: str, output_path: str, title: Optional[str] = None) -> str:
        if output_path.endswith(".docx"):
            return markdown_to_docx(markdown_text, output_path, title=title)
        raise ValueError(f"不支持的输出格式: {output_path}（仅支持 .docx，表格请用 build_xlsx/result_to_xlsx）")

    @staticmethod
    def build_table(
        headers: Sequence[str],
        rows: Sequence[Sequence[Any]],
        output_path: str,
        sheet_name: str = "Sheet1",
    ) -> str:
        return build_xlsx(headers, rows, output_path, sheet_name=sheet_name)
