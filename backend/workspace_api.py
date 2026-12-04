"""Workspace feature endpoints: HITL approvals, traces, data analysis, archives."""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from loguru import logger

from core.hitl import (
    ApprovalConflictError,
    ApprovalNotFoundError,
    DEFAULT_POLICY,
    HitlGate,
)
from core.trace_viz import TraceRecorder
from knowledge.archive_analysis import ArchiveAnalysisWorkflow
from knowledge.data_analysis import AnalysisResult, analyze_table, to_markdown
from knowledge.deliverables import result_to_docx, result_to_xlsx

from .auth import auth_required, resolve_owner

PROJECT_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = Path(
    os.getenv("MEDIX_WORKSPACE_DIR", str(PROJECT_ROOT / "data" / "workspace"))
)
ANALYSIS_DIR = WORKSPACE_ROOT / "analysis"
ARCHIVE_DIR = WORKSPACE_ROOT / "archives"
TRACE_DIR = WORKSPACE_ROOT / "traces"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_TEXT_PREVIEW = 3000
MAX_TEXT_MEMBERS_SHOWN = 20
ARCHIVE_SUFFIXES = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz")

router = APIRouter(prefix="/api/v1/workspace", tags=["workspace"])

# The approval queue lives in process memory; decisions are also mirrored to
# the audit trail so the panel can show who approved what and why.
_gate = HitlGate(policy=DEFAULT_POLICY, default_timeout=None)


def _ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def _safe_id(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "", value or "")
    if not cleaned:
        raise HTTPException(status_code=400, detail="非法标识")
    return cleaned


async def _read_json_body(request: Request) -> Dict[str, Any]:
    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON")
    return body if isinstance(body, dict) else {}


def _visible(record: Dict[str, Any], owner_id: str) -> bool:
    record_owner = str(record.get("owner_id") or "")
    if record_owner == owner_id:
        return True
    # Records written before ownership existed stay visible while the service
    # runs without auth, and are claimed by the first admin at startup.
    if not record_owner:
        return not auth_required() or owner_id == "anonymous"
    return False


def _load_owned(path: Path, owner_id: str) -> Dict[str, Any]:
    if not path.exists():
        raise HTTPException(status_code=404, detail="记录不存在")
    record = json.loads(path.read_text(encoding="utf-8"))
    if not _visible(record, owner_id):
        raise HTTPException(status_code=404, detail="记录不存在")
    return record


def claim_workspace_data(owner_id: str) -> int:
    """Stamp legacy analysis/archive/trace records with an owner id."""
    if not owner_id:
        return 0
    claimed = 0
    for directory, pattern in (
        (ANALYSIS_DIR, "*/meta.json"),
        (ARCHIVE_DIR, "*/meta.json"),
        (TRACE_DIR, "*.json"),
    ):
        if not directory.exists():
            continue
        for meta in directory.glob(pattern):
            try:
                record = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(record, dict) or record.get("owner_id"):
                continue
            record["owner_id"] = owner_id
            meta.write_text(json.dumps(record, ensure_ascii=False, default=str), encoding="utf-8")
            claimed += 1
    return claimed


# ---------------------------------------------------------------------------
# HITL 审批
# ---------------------------------------------------------------------------

@router.get("/hitl/requests")
async def list_approvals() -> Dict[str, Any]:
    requests = [item.to_dict() for item in _gate.all_requests()]
    requests.sort(key=lambda item: item["created_at"], reverse=True)
    counts: Dict[str, int] = {}
    for item in requests:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    return {
        "requests": requests,
        "audit": _gate.audit_log(),
        "summary": {
            "total": len(requests),
            "pending": counts.get("pending", 0),
            "approved": counts.get("approved", 0),
            "rejected": counts.get("rejected", 0),
            "expired": counts.get("expired", 0),
        },
    }


@router.post("/hitl/requests")
async def create_approval(request: Request) -> Dict[str, Any]:
    body = await _read_json_body(request)
    action = str(body.get("action") or "").strip()
    if not action:
        raise HTTPException(status_code=400, detail="action 不能为空")
    context = body.get("context")
    approval = await _gate.request(
        action,
        context=context if isinstance(context, dict) else {"note": str(context or "")},
        timeout=body.get("timeout"),
        force_human=bool(body.get("force_human")),
    )
    return approval.to_dict()


@router.post("/hitl/requests/{request_id}/approve")
async def approve_approval(request_id: str, request: Request) -> Dict[str, Any]:
    body = await _read_json_body(request)
    return _decide_approval("approve", request_id, body)


@router.post("/hitl/requests/{request_id}/reject")
async def reject_approval(request_id: str, request: Request) -> Dict[str, Any]:
    body = await _read_json_body(request)
    return _decide_approval("reject", request_id, body)


def _decide_approval(verdict: str, request_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    reason = str(body.get("reason") or "")
    by = str(body.get("by") or "human")
    try:
        decided = (
            _gate.approve(request_id, reason=reason, by=by)
            if verdict == "approve"
            else _gate.reject(request_id, reason=reason, by=by)
        )
    except ApprovalNotFoundError:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    except ApprovalConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return decided.to_dict()


# ---------------------------------------------------------------------------
# 数据分析
# ---------------------------------------------------------------------------

@router.post("/analysis")
async def create_analysis(request: Request, file: UploadFile = File(...)) -> Dict[str, Any]:
    owner_id = resolve_owner(request)
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="文件超过 20MB 上限")
    if not raw:
        raise HTTPException(status_code=400, detail="文件为空")
    analysis_id = uuid.uuid4().hex[:12]
    folder = _ensure_dir(ANALYSIS_DIR / analysis_id)
    suffix = Path(file.filename or "data.csv").suffix or ".csv"
    source_path = folder / f"source{suffix}"
    source_path.write_bytes(raw)
    try:
        result = analyze_table(str(source_path))
    except Exception as exc:  # noqa: BLE001 - surface parser errors to the user
        shutil.rmtree(folder, ignore_errors=True)
        raise HTTPException(status_code=400, detail=f"无法解析数据文件: {exc}")
    record = {
        "id": analysis_id,
        "owner_id": owner_id,
        "filename": Path(file.filename or source_path.name).name,
        "created_at": time.time(),
        "markdown": to_markdown(result),
        "result": result.to_dict(),
    }
    (folder / "meta.json").write_text(
        json.dumps(record, ensure_ascii=False, default=str), encoding="utf-8"
    )
    return _analysis_summary(record)


@router.get("/analysis")
async def list_analysis(request: Request) -> list[Dict[str, Any]]:
    owner_id = resolve_owner(request)
    items: list[Dict[str, Any]] = []
    if not ANALYSIS_DIR.exists():
        return items
    metas = sorted(ANALYSIS_DIR.glob("*/meta.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for meta in metas[:50]:
        try:
            record = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not _visible(record, owner_id):
            continue
        items.append(_analysis_summary(record))
    return items


@router.get("/analysis/{analysis_id}")
async def get_analysis(analysis_id: str, request: Request) -> Dict[str, Any]:
    return _load_owned(ANALYSIS_DIR / _safe_id(analysis_id) / "meta.json", resolve_owner(request))


@router.get("/analysis/{analysis_id}/export")
async def export_analysis(analysis_id: str, request: Request, fmt: str = "docx") -> FileResponse:
    record = _load_owned(ANALYSIS_DIR / _safe_id(analysis_id) / "meta.json", resolve_owner(request))
    result = AnalysisResult(**record["result"])
    folder = ANALYSIS_DIR / _safe_id(analysis_id)
    stem = Path(record["filename"]).stem or "analysis"
    if fmt == "xlsx":
        path = folder / f"{stem}.xlsx"
        result_to_xlsx(result, str(path))
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    elif fmt == "docx":
        path = folder / f"{stem}.docx"
        result_to_docx(result, str(path), title=f"数据分析报告 · {stem}")
        media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        raise HTTPException(status_code=400, detail="fmt 仅支持 docx 或 xlsx")
    return FileResponse(path, media_type=media, filename=path.name)


def _analysis_summary(record: Dict[str, Any]) -> Dict[str, Any]:
    result = record.get("result") or {}
    return {
        "id": record.get("id"),
        "filename": record.get("filename"),
        "created_at": record.get("created_at"),
        "row_count": result.get("row_count"),
        "column_count": len(result.get("headers") or []),
        "correlation_count": len(result.get("correlations") or []),
        "markdown": record.get("markdown"),
        "result": result,
    }


# ---------------------------------------------------------------------------
# 档案分析
# ---------------------------------------------------------------------------
@router.post("/archive")
async def create_archive_analysis(request: Request, file: UploadFile = File(...)) -> Dict[str, Any]:
    owner_id = resolve_owner(request)
    name = Path(file.filename or "archive.zip").name

    if not name.lower().endswith(ARCHIVE_SUFFIXES):
        raise HTTPException(status_code=400, detail="仅支持 zip / tar 归档文件")
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="文件超过 20MB 上限")
    archive_id = uuid.uuid4().hex[:12]
    folder = _ensure_dir(ARCHIVE_DIR / archive_id)
    suffix = "".join(Path(name).suffixes) or ".zip"
    source_path = folder / f"source{suffix}"
    source_path.write_bytes(raw)
    try:
        output = ArchiveAnalysisWorkflow(extract_text=True, max_members=50).run_sync(
            str(source_path)
        )
    except Exception as exc:  # noqa: BLE001 - surface archive errors to the user
        shutil.rmtree(folder, ignore_errors=True)
        raise HTTPException(status_code=400, detail=f"无法解析归档文件: {exc}")
    texts = output.get("texts") or {}
    previews = [
        {"name": member, "content": content[:MAX_TEXT_PREVIEW]}
        for member, content in list(texts.items())[:MAX_TEXT_MEMBERS_SHOWN]
    ]
    record = {
        "id": archive_id,
        "owner_id": owner_id,
        "filename": name,
        "created_at": time.time(),
        "summary": output.get("summary") or {},
        "markdown": output.get("markdown") or "",
        "text_count": len(texts),
        "texts": previews,
    }
    (folder / "meta.json").write_text(
        json.dumps(record, ensure_ascii=False, default=str), encoding="utf-8"
    )
    return record


@router.get("/archive")
async def list_archive_analysis(request: Request) -> list[Dict[str, Any]]:
    owner_id = resolve_owner(request)
    items: list[Dict[str, Any]] = []
    if not ARCHIVE_DIR.exists():
        return items
    metas = sorted(ARCHIVE_DIR.glob("*/meta.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for meta in metas[:50]:
        try:
            record = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not _visible(record, owner_id):
            continue
        summary = record.get("summary") or {}
        items.append(
            {
                "id": record.get("id"),
                "filename": record.get("filename"),
                "created_at": record.get("created_at"),
                "format": summary.get("format"),
                "file_count": summary.get("file_count"),
                "total_size": summary.get("total_size"),
                "text_count": record.get("text_count"),
            }
        )
    return items


@router.get("/archive/{archive_id}")
async def get_archive_analysis(archive_id: str, request: Request) -> Dict[str, Any]:
    return _load_owned(ARCHIVE_DIR / _safe_id(archive_id) / "meta.json", resolve_owner(request))


# ---------------------------------------------------------------------------
# 轨迹
# ---------------------------------------------------------------------------

@router.get("/traces")
async def list_traces(request: Request, limit: int = 50) -> list[Dict[str, Any]]:
    owner_id = resolve_owner(request)
    items: list[Dict[str, Any]] = []
    if not TRACE_DIR.exists():
        return items
    paths = sorted(TRACE_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in paths:
        if len(items) >= max(1, min(limit, 200)):
            break
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not _visible(data, owner_id):
            continue
        items.append(
            {
                key: data.get(key)
                for key in ("id", "request_id", "session_id", "question", "mode", "created_at", "summary")
            }
        )
    return items


@router.get("/traces/{trace_id}")
async def get_trace(trace_id: str, request: Request) -> Dict[str, Any]:
    return _load_owned(TRACE_DIR / f"{_safe_id(trace_id)}.json", resolve_owner(request))


def record_chat_trace(
    request_id: str,
    session_id: Optional[str],
    question: str,
    evidence_trace: Optional[Dict[str, Any]],
    latency_ms: Optional[int] = None,
    mode: Optional[str] = None,
    owner_id: str = "",
) -> Optional[str]:
    """Best-effort trace capture so the chat pipeline feeds the waterfall view."""
    try:
        stages = ((evidence_trace or {}).get("timings") or {}).get("stages") or []
        if not stages:
            return None
        durations = [max(0.0, float(stage.get("ms") or 0) / 1000.0) for stage in stages]
        total = float(latency_ms) / 1000.0 if latency_ms else sum(durations)
        cursor = time.time() - max(total, sum(durations))
        clock = [cursor]
        recorder = TraceRecorder(now_fn=lambda: clock[0])
        root = recorder.start(
            "task",
            "医学问答流程",
            task_id=request_id,
            meta={"question": question, "mode": mode},
        )
        for stage, seconds in zip(stages, durations):
            clock[0] = cursor
            event = recorder.start(
                "step",
                str(stage.get("label") or stage.get("name") or "步骤"),
                task_id=request_id,
                parent_id=root,
                meta={"stage": stage.get("name")},
            )
            cursor += seconds
            clock[0] = cursor
            recorder.end(event)
        clock[0] = max(cursor, recorder.events[root].started_at + total)
        recorder.end(root)
        record = {
            "id": request_id,
            "request_id": request_id,
            "session_id": session_id,
            "owner_id": owner_id,
            "question": question,
            "mode": mode,
            "created_at": time.time(),
            "summary": recorder.summary(),
            "recorder": recorder.to_dict(),
        }
        _ensure_dir(TRACE_DIR)
        (TRACE_DIR / f"{_safe_trace_name(request_id)}.json").write_text(
            json.dumps(record, ensure_ascii=False, default=str), encoding="utf-8"
        )
        return request_id
    except Exception as exc:  # noqa: BLE001 - tracing must never break chat
        logger.warning(f"跳过轨迹记录: {exc}")
        return None


def _safe_trace_name(request_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "", request_id or "") or uuid.uuid4().hex
