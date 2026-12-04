"""Task endpoints: lifecycle, replayable events and the SSE progress stream."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from .auth import resolve_owner
from .storage import SQLiteStore

router = APIRouter(prefix="/api/v1/tasks", tags=["tasks"])

MODES = {"quick", "research", "document", "data", "health"}
# mode -> (tool call budget, wall-clock budget in ms)
MODE_BUDGETS = {
    "quick": (6, 180_000),
    "research": (40, 1_200_000),
    "document": (20, 600_000),
    "data": (20, 600_000),
    "health": (4, 120_000),
}
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}


class CreateTaskRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    session_id: Optional[str] = None
    mode: str = "quick"
    title: Optional[str] = None


class TaskNoteRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


def _store(request: Request) -> SQLiteStore:
    return request.app.state.store


def _runner(request: Request):
    return getattr(request.app.state, "task_runner", None)


def _owned_task(request: Request, task_id: str, owner_id: str) -> Dict[str, Any]:
    task = _store(request).get_task(task_id, owner_id=owner_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


@router.post("")
async def create_task(payload: CreateTaskRequest, request: Request) -> Dict[str, Any]:
    owner_id = resolve_owner(request)
    mode = payload.mode.strip().lower()
    if mode not in MODES:
        raise HTTPException(status_code=422, detail=f"未知任务模式: {mode}")
    store = _store(request)
    session_id = payload.session_id or ""
    title = (payload.title or payload.message).strip()[:60]
    if session_id:
        session_owner = store.get_session_owner(session_id)
        if session_owner is not None and session_owner != owner_id:
            raise HTTPException(status_code=403, detail="无权访问该会话")
        store.ensure_session(session_id, title=title[:30], owner_id=owner_id)
    budget_tools, budget_ms = MODE_BUDGETS[mode]
    task = store.create_task(
        session_id=session_id,
        owner_id=owner_id,
        title=title,
        mode=mode,
        input_text=payload.message,
        budget_tools=budget_tools,
        budget_ms=budget_ms,
    )
    store.append_task_event(task["id"], "task_created", {"mode": mode, "title": title})
    runner = _runner(request)
    if runner is not None:
        runner.submit(task["id"])
    return task


@router.get("")
async def list_tasks(
    request: Request,
    status: Optional[str] = None,
    mode: Optional[str] = None,
    session_id: Optional[str] = None,
    include_quick: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[Dict[str, Any]]:
    owner_id = resolve_owner(request)
    tasks = _store(request).list_tasks(
        owner_id=owner_id, status=status, mode=mode, session_id=session_id, limit=limit, offset=offset
    )
    if not include_quick and mode is None:
        tasks = [task for task in tasks if task.get("mode") != "quick"]
    return tasks


@router.get("/{task_id}")
async def get_task(task_id: str, request: Request) -> Dict[str, Any]:
    owner_id = resolve_owner(request)
    task = _owned_task(request, task_id, owner_id)
    store = _store(request)
    task["steps"] = store.list_task_steps(task_id)
    task["artifacts"] = store.list_task_artifacts(task_id)
    return task


@router.get("/{task_id}/events")
async def list_task_events(task_id: str, request: Request, after_seq: int = 0, limit: int = 500) -> list[Dict[str, Any]]:
    owner_id = resolve_owner(request)
    _owned_task(request, task_id, owner_id)
    return _store(request).list_task_events(task_id, after_seq=after_seq, limit=limit)


@router.get("/{task_id}/artifacts/{artifact_id}")
async def download_task_artifact(task_id: str, artifact_id: str, request: Request) -> FileResponse:
    owner_id = resolve_owner(request)
    _owned_task(request, task_id, owner_id)
    artifact = next(
        (item for item in _store(request).list_task_artifacts(task_id) if item["id"] == artifact_id),
        None,
    )
    if artifact is None:
        raise HTTPException(status_code=404, detail="交付物不存在")
    base = Path(os.getenv("MEDIX_WORKSPACE_DIR", "data/workspace")).expanduser().resolve()
    target = Path(artifact.get("path") or "").expanduser().resolve()
    if not str(target).startswith(str(base) + os.sep) or not target.is_file():
        raise HTTPException(status_code=404, detail="交付物文件不存在")
    return FileResponse(
        str(target),
        media_type=artifact.get("mime_type") or "application/octet-stream",
        filename=artifact.get("name") or target.name,
    )


@router.get("/{task_id}/stream")
async def stream_task_events(task_id: str, request: Request, after_seq: int = 0) -> StreamingResponse:
    """Replay persisted events, then tail new ones until the task is terminal."""
    owner_id = resolve_owner(request)
    _owned_task(request, task_id, owner_id)
    store = _store(request)
    last_event_id = request.headers.get("last-event-id")
    if last_event_id and last_event_id.isdigit():
        after_seq = max(after_seq, int(last_event_id))

    async def events():
        cursor = max(0, int(after_seq))
        idle = 0
        while True:
            if await request.is_disconnected():
                return
            batch = store.list_task_events(task_id, after_seq=cursor)
            for event in batch:
                cursor = int(event["seq"])
                payload = json.dumps(event["payload"], ensure_ascii=False)
                yield f"id: {cursor}\nevent: {event['type']}\ndata: {payload}\n\n"
            if batch:
                idle = 0
                continue
            current = store.get_task(task_id, owner_id=owner_id)
            if current is None or current["status"] in TERMINAL_STATUSES:
                yield "event: stream_end\ndata: {}\n\n"
                return
            idle += 1
            if idle % 10 == 0:
                yield ": keep-alive\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{task_id}/cancel")
async def cancel_task(task_id: str, request: Request) -> Dict[str, Any]:
    owner_id = resolve_owner(request)
    store = _store(request)
    task = _owned_task(request, task_id, owner_id)
    if task["status"] not in {"queued", "running", "paused", "waiting_approval"}:
        raise HTTPException(status_code=409, detail=f"当前状态不可取消: {task['status']}")
    updated = store.update_task_status(task_id, "cancelled", owner_id=owner_id)
    store.append_task_event(task_id, "task_cancelled", {"source": "api"})
    runner = _runner(request)
    if runner is not None:
        runner.cancel_local(task_id)
    return updated or task


@router.post("/{task_id}/rerun")
async def rerun_task(task_id: str, request: Request) -> Dict[str, Any]:
    owner_id = resolve_owner(request)
    store = _store(request)
    _owned_task(request, task_id, owner_id)
    try:
        task = store.requeue_task(task_id, owner_id=owner_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    runner = _runner(request)
    if runner is not None:
        runner.reset(task_id)
        runner.submit(task_id)
    store.append_task_event(task_id, "task_created", {"mode": task["mode"], "title": task["title"], "rerun": True})
    return task


@router.post("/{task_id}/pause")
async def pause_task(task_id: str, request: Request) -> Dict[str, Any]:
    owner_id = resolve_owner(request)
    store = _store(request)
    task = _owned_task(request, task_id, owner_id)
    if task["status"] != "running":
        raise HTTPException(status_code=409, detail=f"当前状态不可暂停: {task['status']}")
    updated = store.update_task_status(task_id, "paused", owner_id=owner_id)
    store.append_task_event(task_id, "task_paused", {"source": "api"})
    return updated or task


@router.post("/{task_id}/resume")
async def resume_task(task_id: str, request: Request) -> Dict[str, Any]:
    owner_id = resolve_owner(request)
    store = _store(request)
    task = _owned_task(request, task_id, owner_id)
    if task["status"] != "paused":
        raise HTTPException(status_code=409, detail=f"当前状态不可恢复: {task['status']}")
    updated = store.update_task_status(task_id, "running", owner_id=owner_id)
    store.append_task_event(task_id, "task_resumed", {"source": "api"})
    return updated or task


@router.post("/{task_id}/notes")
async def add_task_note(task_id: str, payload: TaskNoteRequest, request: Request) -> Dict[str, Any]:
    """Append a user clarification; the runner reads it at the next step boundary."""
    owner_id = resolve_owner(request)
    store = _store(request)
    task = _owned_task(request, task_id, owner_id)
    if task["status"] in TERMINAL_STATUSES:
        raise HTTPException(status_code=409, detail="任务已结束，无法追加说明")
    return store.append_task_event(task_id, "user_note", {"text": payload.text.strip(), "source": "api"})


@router.delete("/{task_id}")
async def delete_task(task_id: str, request: Request) -> Dict[str, Any]:
    owner_id = resolve_owner(request)
    store = _store(request)
    task = _owned_task(request, task_id, owner_id)
    if task["status"] not in TERMINAL_STATUSES:
        raise HTTPException(status_code=409, detail="仅可删除已结束的任务")
    if not store.delete_task(task_id, owner_id=owner_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"status": "deleted", "task_id": task_id}
