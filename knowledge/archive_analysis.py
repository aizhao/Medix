"""档案分析与安全抽取

对压缩档案（zip/tar）做只读分析：
- 成员清单与类型分布（按扩展名归类）
- 档案概览统计（格式/成员数/体积/压缩率）
- 文本类成员的安全内存抽取（不落盘，防 zip-slip 与解压炸弹）
- 生成 Markdown 档案分析报告

文档本体解析由 knowledge.parser 提供，本模块专注于档案层。
"""
from __future__ import annotations

import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger

# 抽取安全上限
MAX_MEMBER_BYTES = 2 * 1024 * 1024       # 单成员最多 2 MB
MAX_TOTAL_EXTRACT_BYTES = 20 * 1024 * 1024  # 单次抽取总量最多 20 MB

TEXT_EXTENSIONS = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".yaml", ".yml", ".xml", ".html", ".htm"}
DOC_EXTENSIONS = {".docx", ".doc", ".pdf", ".pptx", ".ppt", ".odt", ".rtf"}
TABLE_EXTENSIONS = {".xlsx", ".xls", ".ods", ".dbf"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".dcm"}
ARCHIVE_EXTENSIONS = {".zip", ".tar", ".gz", ".tgz", ".rar", ".7z", ".bz2", ".xz"}


@dataclass
class ArchiveMember:
    """档案成员元信息"""
    name: str
    size: int
    is_dir: bool = False
    mtime: Optional[float] = None

    @property
    def extension(self) -> str:
        return Path(self.name).suffix.lower()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "size": self.size,
            "is_dir": self.is_dir,
            "mtime": self.mtime,
            "extension": self.extension,
            "category": classify_extension(self.extension),
        }


def classify_extension(extension: str) -> str:
    """按扩展名归类：text / document / table / image / archive / other"""
    ext = extension.lower()
    if ext in TEXT_EXTENSIONS:
        return "text"
    if ext in DOC_EXTENSIONS:
        return "document"
    if ext in TABLE_EXTENSIONS:
        return "table"
    if ext in IMAGE_EXTENSIONS:
        return "image"
    if ext in ARCHIVE_EXTENSIONS:
        return "archive"
    return "other"


def _is_archive_format(path: str) -> str:
    """识别档案格式，返回 'zip' / 'tar'，不支持时抛 ValueError"""
    ext = Path(path).suffix.lower()
    if ext == ".zip":
        return "zip"
    if ext in (".tar", ".tgz", ".gz", ".bz2", ".xz") or ".tar." in Path(path).name.lower():
        return "tar"
    raise ValueError(f"不支持的档案格式: {ext}（仅支持 zip/tar）")


def inspect_archive(path: str) -> Dict[str, Any]:
    """只读分析档案，返回成员清单与概览"""
    fmt = _is_archive_format(path)
    members: List[ArchiveMember] = []
    if fmt == "zip":
        try:
            with zipfile.ZipFile(path) as zf:
                for info in zf.infolist():
                    members.append(ArchiveMember(
                        name=info.filename,
                        size=info.file_size,
                        is_dir=info.is_dir(),
                        mtime=_zip_mtime(info),
                    ))
        except zipfile.BadZipFile as e:
            raise ValueError(f"损坏或非法的 zip 文件: {e}") from e
    else:
        try:
            with tarfile.open(path) as tf:
                for info in tf.getmembers():
                    members.append(ArchiveMember(
                        name=info.name,
                        size=info.size,
                        is_dir=info.isdir(),
                        mtime=info.mtime,
                    ))
        except tarfile.TarError as e:
            raise ValueError(f"损坏或非法的 tar 文件: {e}") from e

    return _summarize(fmt, path, members)


def _zip_mtime(info: zipfile.ZipInfo) -> float:
    import datetime as dt

    y, m, d, hh, mm, ss = info.date_time
    return dt.datetime(y, m, d, hh, mm, ss).timestamp()


def _summarize(fmt: str, path: str, members: List[ArchiveMember]) -> Dict[str, Any]:
    files = [m for m in members if not m.is_dir]
    total_size = sum(m.size for m in files)
    categories: Dict[str, int] = {}
    for m in files:
        categories[classify_extension(m.extension)] = (
            categories.get(classify_extension(m.extension), 0) + 1
        )
    return {
        "format": fmt,
        "path": path,
        "member_count": len(members),
        "file_count": len(files),
        "dir_count": len(members) - len(files),
        "total_size": total_size,
        "categories": dict(sorted(categories.items(), key=lambda kv: -kv[1])),
        "members": [m.to_dict() for m in members],
    }


# ---------------------------------------------------------------------------
# 安全文本抽取
# ---------------------------------------------------------------------------

def extract_text_members(
    path: str,
    max_members: int = 50,
    max_total_bytes: int = MAX_TOTAL_EXTRACT_BYTES,
) -> Dict[str, str]:
    """把文本类成员内容读入内存（不落盘）

    安全措施：仅抽取文本类扩展名；单个成员与总量均有字节上限；
    读取按成员名直接进行，绝不拼接路径写入磁盘，天然免疫 zip-slip。
    """
    fmt = _is_archive_format(path)
    extracted: Dict[str, str] = {}
    total = 0
    count = 0

    def take(name: str, data: bytes) -> None:
        nonlocal total, count
        if count >= max_members or total >= max_total_bytes:
            return
        if not isinstance(data, bytes):
            return
        if len(data) > MAX_MEMBER_BYTES:
            return
        text = _decode_text(data)
        if text is not None:
            extracted[name] = text
            total += len(data)
            count += 1

    if fmt == "zip":
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                if info.is_dir() or count >= max_members:
                    continue
                if classify_extension(Path(info.filename).suffix) != "text":
                    continue
                try:
                    take(info.filename, zf.open(info).read(MAX_MEMBER_BYTES + 1))
                except (RuntimeError, zipfile.BadZipFile):
                    logger.warning(f"跳过无法读取的成员: {info.filename}")
    else:
        with tarfile.open(path) as tf:
            for info in tf.getmembers():
                if not info.isfile() or count >= max_members:
                    continue
                if classify_extension(Path(info.name).suffix) != "text":
                    continue
                f = tf.extractfile(info)
                if f is None:
                    continue
                take(info.name, f.read(MAX_MEMBER_BYTES + 1))

    logger.info(f"Extracted {len(extracted)} text members from {path}")
    return extracted


def _decode_text(data: bytes) -> Optional[str]:
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


# ---------------------------------------------------------------------------
# 报告与工作流
# ---------------------------------------------------------------------------

def archive_to_markdown(summary: Dict[str, Any], max_members: int = 30) -> str:
    """把档案概览渲染为 Markdown 报告"""
    size_kb = summary["total_size"] / 1024
    lines = [
        "# 档案分析报告",
        "",
        f"- 格式：{summary['format']}",
        f"- 路径：{summary['path']}",
        f"- 成员数：{summary['member_count']}（文件 {summary['file_count']}，目录 {summary['dir_count']}）",
        f"- 解压后总体积：{size_kb:.1f} KB",
    ]
    if summary["categories"]:
        lines.append("- 类型分布：" + "，".join(
            f"{cat} {n} 个" for cat, n in summary["categories"].items()
        ))
    lines.append("")
    lines.append("## 成员清单")
    lines.append("")
    lines.append("| 名称 | 大小 | 类型 |")
    lines.append("| --- | --- | --- |")
    for m in summary["members"][:max_members]:
        name = m["name"].replace("|", "\\|")
        size = f"{m['size'] / 1024:.1f} KB" if m["size"] else "-"
        suffix = "/" if m["is_dir"] else ""
        lines.append(f"| {name}{suffix} | {size} | {m['category']} |")
    if len(summary["members"]) > max_members:
        lines.append(f"| ... | 其余 {len(summary['members']) - max_members} 个成员已省略 | |")
    lines.append("")
    return "\n".join(lines)


class ArchiveAnalysisWorkflow:
    """档案分析工作流：识别格式 -> 概览统计 -> 文本抽取 -> 报告"""

    def __init__(self, extract_text: bool = True, max_members: int = 50):
        self.extract_text = extract_text
        self.max_members = max_members

    async def run(self, path: str) -> Dict[str, Any]:
        return self.run_sync(path)

    def run_sync(self, path: str) -> Dict[str, Any]:
        summary = inspect_archive(path)
        output: Dict[str, Any] = {
            "success": True,
            "summary": summary,
            "markdown": archive_to_markdown(summary),
        }
        if self.extract_text:
            output["texts"] = extract_text_members(path, max_members=self.max_members)
        return output


def analyze_archive_file(path: str, **kwargs: Any) -> str:
    """便捷入口：分析档案并直接返回 Markdown 报告"""
    return archive_to_markdown(inspect_archive(path), **kwargs)


__all__ = [
    "ArchiveMember",
    "ArchiveAnalysisWorkflow",
    "analyze_archive_file",
    "archive_to_markdown",
    "classify_extension",
    "extract_text_members",
    "inspect_archive",
]
