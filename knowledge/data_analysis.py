"""科研数据分析工作流

对表格数据（CSV/TSV）做确定性分析：
- 自动识别分隔符与编码
- 列类型检测（数值/类别/日期/文本）
- 描述性统计、类别分布、日期跨度、缺失统计
- 数值列两两 Pearson 相关性
- 生成 Markdown 分析报告

仅依赖标准库，保证可复现、无 pandas 依赖。
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import math
import os
import statistics
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from loguru import logger

# 类别列的判定阈值：唯一值占比与唯一值数量上限
CATEGORICAL_MAX_UNIQUE = 20
CATEGORICAL_MAX_RATIO = 0.5
TOP_CATEGORIES = 5


# ---------------------------------------------------------------------------
# 数据加载
# ---------------------------------------------------------------------------

def sniff_delimiter(text: str) -> str:
    """在常见分隔符中选出现频率最高且列数一致的一个"""
    sample = "\n".join(text.splitlines()[:5]) or text
    candidates = [",", "\t", ";", "|"]
    best, best_score = ",", -1
    for delim in candidates:
        if delim not in sample:
            continue
        counts = [line.count(delim) for line in sample.splitlines() if line.strip()]
        if not counts:
            continue
        columns = set(counts)
        score = (len(columns) == 1) * 1000 + max(counts) - len(columns) * 10
        if score > best_score:
            best, best_score = delim, score
    return best


def load_table(
    source: str,
    encoding: Optional[str] = None,
    delimiter: Optional[str] = None,
) -> Tuple[List[str], List[List[str]]]:
    """从文件路径或 CSV 文本加载表格，返回 (表头, 数据行)

    source 含换行或不是已存在的文件路径时视为文本内容，否则按文件路径读取。
    编码默认依次尝试 utf-8-sig / utf-8 / gbk。
    """
    if "\n" in source or not os.path.exists(source):
        text = source
    else:
        text = _read_file_with_fallback(source, encoding)

    delim = delimiter or sniff_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows = [row for row in reader if any(cell.strip() for cell in row)]
    if not rows:
        raise ValueError("表格为空或无法解析")
    headers = [h.strip() or f"列{i + 1}" for i, h in enumerate(rows[0])]
    data = rows[1:]
    # 补齐/截断长度不齐的行
    width = len(headers)
    data = [(row + [""] * width)[:width] for row in data]
    logger.debug(f"Loaded table: {len(headers)} columns x {len(data)} rows (delim={delim!r})")
    return headers, data


def _read_file_with_fallback(path: str, encoding: Optional[str]) -> str:
    encodings = [encoding] if encoding else ["utf-8-sig", "utf-8", "gbk"]
    last_error: Optional[UnicodeDecodeError] = None
    for enc in encodings:
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError as e:
            last_error = e
    raise ValueError(f"无法以 {encodings} 解码文件 {path}: {last_error}")


# ---------------------------------------------------------------------------
# 列类型检测
# ---------------------------------------------------------------------------

def _try_float(value: str) -> Optional[float]:
    try:
        return float(value.strip().replace(",", ""))
    except (ValueError, TypeError):
        return None


def _try_datetime(value: str) -> Optional[dt.datetime]:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M"):
        try:
            return dt.datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    try:
        return dt.datetime.fromisoformat(value.strip())
    except ValueError:
        return None


def detect_column_type(values: Sequence[str]) -> str:
    """检测列类型：numeric / datetime / categorical / text / empty"""
    non_empty = [v for v in values if v.strip()]
    if not non_empty:
        return "empty"

    numeric_ratio = sum(1 for v in non_empty if _try_float(v) is not None) / len(non_empty)
    if numeric_ratio >= 0.9:
        return "numeric"

    dt_ratio = sum(1 for v in non_empty if _try_datetime(v) is not None) / len(non_empty)
    if dt_ratio >= 0.8:
        return "datetime"

    unique = set(non_empty)
    if len(unique) <= CATEGORICAL_MAX_UNIQUE and len(unique) / len(non_empty) <= CATEGORICAL_MAX_RATIO:
        return "categorical"
    return "text"


# ---------------------------------------------------------------------------
# 统计分析
# ---------------------------------------------------------------------------

def _missing_count(values: Sequence[str]) -> int:
    return sum(1 for v in values if not v.strip())


def _percentile(sorted_data: List[float], q: float) -> Optional[float]:
    """线性插值百分位数，q ∈ (0, 1)"""
    if not sorted_data:
        return None
    if len(sorted_data) == 1:
        return sorted_data[0]
    pos = q * (len(sorted_data) - 1)
    low = math.floor(pos)
    high = math.ceil(pos)
    if low == high:
        return sorted_data[low]
    frac = pos - low
    return sorted_data[low] * (1 - frac) + sorted_data[high] * frac


def summarize_numeric(values: Sequence[str]) -> Dict[str, Any]:
    nums = [_try_float(v) for v in values if v.strip()]
    nums = [n for n in nums if n is not None]
    summary: Dict[str, Any] = {
        "type": "numeric",
        "count": len(values),
        "valid": len(nums),
        "missing": _missing_count(values),
    }
    if len(nums) >= 1:
        ordered = sorted(nums)
        summary.update({
            "mean": statistics.fmean(nums),
            "median": statistics.median(nums),
            "min": ordered[0],
            "max": ordered[-1],
            "q1": _percentile(ordered, 0.25),
            "q3": _percentile(ordered, 0.75),
        })
    if len(nums) >= 2:
        summary["std"] = statistics.stdev(nums)
    return summary


def summarize_categorical(values: Sequence[str]) -> Dict[str, Any]:
    non_empty = [v.strip() for v in values if v.strip()]
    counter = Counter(non_empty)
    total = len(non_empty)
    top = [
        {"value": v, "count": c, "ratio": round(c / total, 4)}
        for v, c in counter.most_common(TOP_CATEGORIES)
    ]
    return {
        "type": "categorical",
        "count": len(values),
        "missing": _missing_count(values),
        "n_unique": len(counter),
        "mode": top[0]["value"] if top else None,
        "top": top,
    }


def summarize_datetime(values: Sequence[str]) -> Dict[str, Any]:
    stamps = [_try_datetime(v) for v in values if v.strip()]
    stamps = [s for s in stamps if s is not None]
    summary: Dict[str, Any] = {
        "type": "datetime",
        "count": len(values),
        "valid": len(stamps),
        "missing": _missing_count(values),
    }
    if stamps:
        summary["min"] = min(stamps).isoformat(sep=" ")
        summary["max"] = max(stamps).isoformat(sep=" ")
        summary["span_days"] = (max(stamps) - min(stamps)).days
    return summary


def summarize_text(values: Sequence[str]) -> Dict[str, Any]:
    non_empty = [v.strip() for v in values if v.strip()]
    lengths = [len(v) for v in non_empty]
    return {
        "type": "text",
        "count": len(values),
        "missing": _missing_count(values),
        "n_unique": len(set(non_empty)),
        "avg_length": round(statistics.fmean(lengths), 1) if lengths else None,
    }


SUMMARIZERS = {
    "numeric": summarize_numeric,
    "categorical": summarize_categorical,
    "datetime": summarize_datetime,
    "text": summarize_text,
}


def summarize_column(name: str, values: Sequence[str]) -> Dict[str, Any]:
    col_type = detect_column_type(values)
    if col_type == "empty":
        return {"name": name, "type": "empty", "count": len(values), "missing": len(values)}
    summary = SUMMARIZERS[col_type](values)
    summary["name"] = name
    return summary


def correlation_matrix(headers: List[str], rows: List[List[str]]) -> List[Dict[str, Any]]:
    """数值列两两 Pearson 相关系数（仅统计成对完整的样本）"""
    numeric_cols: Dict[str, List[Optional[float]]] = {}
    for idx, name in enumerate(headers):
        col = [row[idx] for row in rows]
        if detect_column_type(col) != "numeric":
            continue
        numeric_cols[name] = [_try_float(v) for v in col]

    results: List[Dict[str, Any]] = []
    names = list(numeric_cols)
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a_name, b_name = names[i], names[j]
            a_vals, b_vals = numeric_cols[a_name], numeric_cols[b_name]
            pairs = [
                (a, b) for a, b in zip(a_vals, b_vals)
                if a is not None and b is not None
            ]
            if len(pairs) < 3:
                continue
            xs = [p[0] for p in pairs]
            ys = [p[1] for p in pairs]
            results.append({
                "x": a_name,
                "y": b_name,
                "n": len(pairs),
                "pearson": round(statistics.correlation(xs, ys), 4),
            })
    results.sort(key=lambda r: abs(r["pearson"]), reverse=True)
    return results


# ---------------------------------------------------------------------------
# 分析结果与报告
# ---------------------------------------------------------------------------

@dataclass
class AnalysisResult:
    """数据分析结果"""
    headers: List[str]
    row_count: int
    columns: List[Dict[str, Any]] = field(default_factory=list)
    correlations: List[Dict[str, Any]] = field(default_factory=list)
    preview: List[List[str]] = field(default_factory=list)
    source: str = ""

    @property
    def numeric_columns(self) -> List[str]:
        return [c["name"] for c in self.columns if c["type"] == "numeric"]

    @property
    def missing_total(self) -> int:
        return sum(c.get("missing", 0) for c in self.columns)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "headers": list(self.headers),
            "row_count": self.row_count,
            "columns": [dict(c) for c in self.columns],
            "correlations": [dict(c) for c in self.correlations],
            "preview": [list(r) for r in self.preview],
            "source": self.source,
        }


def analyze_table(
    source: str,
    encoding: Optional[str] = None,
    delimiter: Optional[str] = None,
    preview_rows: int = 5,
) -> AnalysisResult:
    """加载并分析表格，返回结构化结果"""
    headers, rows = load_table(source, encoding=encoding, delimiter=delimiter)
    result = AnalysisResult(
        headers=headers,
        row_count=len(rows),
        columns=[
            summarize_column(headers[i], [row[i] for row in rows])
            for i in range(len(headers))
        ],
        correlations=correlation_matrix(headers, rows),
        preview=rows[:preview_rows],
        source=source if "\n" not in source else "<inline>",
    )
    logger.info(
        f"Analyzed table: {len(headers)} columns, {len(rows)} rows, "
        f"{len(result.correlations)} correlations"
    )
    return result


# ---------------------------------------------------------------------------
# Markdown 报告
# ---------------------------------------------------------------------------

def _fmt_num(value: Optional[float], digits: int = 4) -> str:
    if value is None:
        return "-"
    if abs(value) >= 1e6 or (value != 0 and abs(value) < 1e-4):
        return f"{value:.4e}"
    return f"{value:.{digits}f}".rstrip("0").rstrip(".") or "0"


def to_markdown(result: AnalysisResult) -> str:
    """将分析结果渲染为 Markdown 报告"""
    lines: List[str] = []
    lines.append("# 数据分析报告")
    lines.append("")
    lines.append(
        f"- 数据规模：{len(result.headers)} 列 × {result.row_count} 行"
    )
    lines.append(f"- 缺失值总数：{result.missing_total}")
    lines.append(f"- 数值列：{', '.join(result.numeric_columns) or '无'}")
    lines.append("")

    lines.append("## 列概览")
    lines.append("")
    lines.append("| 列名 | 类型 | 有效值 | 缺失 | 关键统计 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for col in result.columns:
        lines.append(f"| {col['name']} | {col['type']} | "
                     f"{col.get('valid', col['count'])} | {col.get('missing', 0)} | "
                     f"{_column_highlight(col)} |")
    lines.append("")

    numeric_cols = [c for c in result.columns if c["type"] == "numeric" and c.get("valid")]
    if numeric_cols:
        lines.append("## 数值列统计")
        lines.append("")
        lines.append("| 列名 | 均值 | 中位数 | 标准差 | 最小 | Q1 | Q3 | 最大 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for col in numeric_cols:
            lines.append(
                f"| {col['name']} | {_fmt_num(col['mean'])} | {_fmt_num(col['median'])} | "
                f"{_fmt_num(col.get('std'))} | {_fmt_num(col['min'])} | {_fmt_num(col['q1'])} | "
                f"{_fmt_num(col['q3'])} | {_fmt_num(col['max'])} |"
            )
        lines.append("")

    cat_cols = [c for c in result.columns if c["type"] == "categorical"]
    for col in cat_cols:
        lines.append(f"## 类别分布：{col['name']}（{col['n_unique']} 类）")
        lines.append("")
        lines.append("| 取值 | 频数 | 占比 |")
        lines.append("| --- | --- | --- |")
        for item in col["top"]:
            lines.append(f"| {item['value']} | {item['count']} | {item['ratio']:.1%} |")
        lines.append("")

    if result.correlations:
        lines.append("## 数值相关性（Pearson）")
        lines.append("")
        lines.append("| 列 A | 列 B | n | r |")
        lines.append("| --- | --- | --- | --- |")
        for item in result.correlations:
            lines.append(f"| {item['x']} | {item['y']} | {item['n']} | {item['pearson']} |")
        lines.append("")

    if result.preview:
        lines.append("## 数据预览（前 5 行）")
        lines.append("")
        lines.append("| " + " | ".join(result.headers) + " |")
        lines.append("| " + " | ".join(["---"] * len(result.headers)) + " |")
        for row in result.preview:
            cells = [c.replace("|", "\\|").replace("\n", " ") for c in row]
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")

    return "\n".join(lines)


def _column_highlight(col: Dict[str, Any]) -> str:
    t = col["type"]
    if t == "numeric":
        return f"范围 {_fmt_num(col.get('min'))} ~ {_fmt_num(col.get('max'))}"
    if t == "categorical":
        return f"{col['n_unique']} 类，众数 {col.get('mode')}"
    if t == "datetime":
        return f"{col.get('min', '-')} ~ {col.get('max', '-')}"
    if t == "text":
        return f"平均长度 {col.get('avg_length')}"
    return "-"


# ---------------------------------------------------------------------------
# 工作流封装
# ---------------------------------------------------------------------------

class DataAnalysisWorkflow:
    """科研数据分析工作流：加载 -> 分析 -> 报告"""

    def __init__(self, preview_rows: int = 5):
        self.preview_rows = preview_rows

    async def run(self, source: str, **kwargs: Any) -> Dict[str, Any]:
        """执行分析，返回 {result, markdown}"""
        result = analyze_table(source, preview_rows=self.preview_rows, **kwargs)
        return {
            "success": True,
            "result": result.to_dict(),
            "markdown": to_markdown(result),
        }

    def run_sync(self, source: str, **kwargs: Any) -> Dict[str, Any]:
        result = analyze_table(source, preview_rows=self.preview_rows, **kwargs)
        return {
            "success": True,
            "result": result.to_dict(),
            "markdown": to_markdown(result),
        }


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def analyze_file(path: str, **kwargs: Any) -> str:
    """便捷入口：分析文件并直接返回 Markdown 报告"""
    return to_markdown(analyze_table(path, **kwargs))
