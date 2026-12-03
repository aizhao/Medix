"""Trace 可视化

记录任务执行轨迹（task/step/tool/llm 事件、耗时、状态、父子关系），
并渲染为可视化产物：

- 自包含 HTML 瀑布图（无外部依赖，单文件直接打开）
- Mermaid 甘特图源码（可粘贴进支持 Mermaid 的文档）
- JSON 导出/导入（持久化与回放）

典型用法：

    tracer = TraceRecorder()
    tracer.start("task", "深度研究", task_id="t1")
    tracer.start("step", "知识库检索", task_id="t1", parent="e1")
    tracer.end("e2", status="ok", meta={"docs": 5})
    tracer.end("e1", status="ok")
    html = render_waterfall_html(tracer)
"""
from __future__ import annotations

import html as html_mod
import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from loguru import logger

KINDS = ("task", "step", "tool", "llm")
STATUS_OK = "ok"
STATUS_ERROR = "error"
STATUS_SKIPPED = "skipped"

_STATUS_COLORS = {
    STATUS_OK: "#2e7d32",
    STATUS_ERROR: "#c62828",
    STATUS_SKIPPED: "#9e9e9e",
    "open": "#fb8c00",
}
_KIND_LABELS = {"task": "任务", "step": "步骤", "tool": "工具", "llm": "LLM"}


@dataclass
class TraceEvent:
    """单个轨迹事件"""
    id: str
    kind: str
    name: str
    task_id: Optional[str] = None
    parent_id: Optional[str] = None
    started_at: Optional[float] = None
    ended_at: Optional[float] = None
    status: str = "open"
    meta: Dict[str, Any] = field(default_factory=dict)

    @property
    def duration(self) -> Optional[float]:
        if self.started_at is None or self.ended_at is None:
            return None
        return max(0.0, self.ended_at - self.started_at)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "name": self.name,
            "task_id": self.task_id,
            "parent_id": self.parent_id,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "status": self.status,
            "meta": dict(self.meta),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TraceEvent":
        return cls(
            id=str(data["id"]),
            kind=str(data.get("kind", "step")),
            name=str(data.get("name", "")),
            task_id=data.get("task_id"),
            parent_id=data.get("parent_id"),
            started_at=data.get("started_at"),
            ended_at=data.get("ended_at"),
            status=str(data.get("status", "open")),
            meta=dict(data.get("meta", {})),
        )


class TraceRecorder:
    """执行轨迹记录器（可注入时钟）"""

    def __init__(self, now_fn: Callable[[], float] = time.time):
        self._now = now_fn
        self.events: Dict[str, TraceEvent] = {}
        self._order: List[str] = []

    # ------------------------------------------------------------------
    # 记录
    # ------------------------------------------------------------------

    def start(
        self,
        kind: str,
        name: str,
        task_id: Optional[str] = None,
        parent_id: Optional[str] = None,
        meta: Optional[Dict[str, Any]] = None,
    ) -> str:
        """开始一个事件，返回事件 ID"""
        if kind not in KINDS:
            raise ValueError(f"未知事件类型: {kind}，可选 {KINDS}")
        if parent_id is not None and parent_id not in self.events:
            raise ValueError(f"父事件不存在: {parent_id}")
        event_id = uuid.uuid4().hex[:10]
        self.events[event_id] = TraceEvent(
            id=event_id,
            kind=kind,
            name=name,
            task_id=task_id,
            parent_id=parent_id,
            started_at=self._now(),
            meta=dict(meta or {}),
        )
        self._order.append(event_id)
        return event_id

    def end(self, event_id: str, status: str = STATUS_OK, meta: Optional[Dict[str, Any]] = None) -> TraceEvent:
        """结束事件；未开始或已结束的事件会报错"""
        event = self.events.get(event_id)
        if event is None:
            raise KeyError(f"事件不存在: {event_id}")
        if event.started_at is None:
            raise ValueError(f"事件未开始: {event_id}")
        if event.ended_at is not None:
            raise ValueError(f"事件已结束: {event_id}")
        event.ended_at = self._now()
        event.status = status
        if meta:
            event.meta.update(meta)
        return event

    def skip(self, event_id: str, reason: str = "") -> TraceEvent:
        return self.end(event_id, status=STATUS_SKIPPED, meta={"reason": reason} if reason else None)

    def event(self, event_id: str) -> TraceEvent:
        if event_id not in self.events:
            raise KeyError(f"事件不存在: {event_id}")
        return self.events[event_id]

    # ------------------------------------------------------------------
    # 查询与统计
    # ------------------------------------------------------------------

    def ordered_events(self) -> List[TraceEvent]:
        return [self.events[eid] for eid in self._order]

    def closed_events(self) -> List[TraceEvent]:
        return [e for e in self.ordered_events() if e.ended_at is not None]

    def open_events(self) -> List[TraceEvent]:
        return [e for e in self.ordered_events() if e.ended_at is None]

    def summary(self) -> Dict[str, Any]:
        closed = self.closed_events()
        status_counts: Dict[str, int] = {}
        kind_counts: Dict[str, int] = {}
        for e in closed:
            status_counts[e.status] = status_counts.get(e.status, 0) + 1
            kind_counts[e.kind] = kind_counts.get(e.kind, 0) + 1
        total_span = self.total_span()
        return {
            "event_count": len(self.events),
            "closed_count": len(closed),
            "open_count": len(self.events) - len(closed),
            "status_counts": status_counts,
            "kind_counts": kind_counts,
            "total_span": total_span,
            "total_duration": sum(e.duration or 0 for e in closed),
        }

    def total_span(self) -> Optional[float]:
        """全部闭合事件覆盖的时间跨度"""
        closed = self.closed_events()
        if not closed:
            return None
        start = min(e.started_at for e in closed if e.started_at is not None)
        end = max(e.ended_at for e in closed if e.ended_at is not None)
        return max(0.0, end - start)

    # ------------------------------------------------------------------
    # 持久化
    # ------------------------------------------------------------------

    def to_dict(self) -> Dict[str, Any]:
        return {
            "events": [e.to_dict() for e in self.ordered_events()],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TraceRecorder":
        recorder = cls()
        for item in data.get("events", []):
            event = TraceEvent.from_dict(item)
            recorder.events[event.id] = event
            recorder._order.append(event.id)
        return recorder

    def save(self, path: str) -> str:
        output = Path(path)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        logger.info(f"Saved trace: {output} ({len(self.events)} events)")
        return str(output)

    @classmethod
    def load(cls, path: str) -> "TraceRecorder":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(data)


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------

def render_gantt_mermaid(recorder: TraceRecorder) -> str:
    """渲染为 Mermaid 甘特图源码"""
    closed = recorder.closed_events()
    if not closed:
        return "gantt\n    title 暂无轨迹数据\n"
    t0 = min(e.started_at or 0 for e in closed)
    lines = ["gantt", "    title 任务执行轨迹", "    dateFormat x", "    axisFormat %S 秒"]
    for e in closed:
        start = int((e.started_at or t0) - t0)
        duration = int((e.ended_at or e.started_at or t0) - (e.started_at or t0))
        section_name = _KIND_LABELS.get(e.kind, e.kind)
        if not lines or lines[-1] != f"    section {section_name}":
            lines.append(f"    section {section_name}")
        label = e.name.replace(":", "：")
        lines.append(f"    {label} : {start}, {duration}")
    return "\n".join(lines) + "\n"


def render_waterfall_html(recorder: TraceRecorder) -> str:
    """渲染为自包含 HTML 瀑布图（按事件类型分行，宽度=实际耗时占比）"""
    closed = recorder.closed_events()
    t0 = min((e.started_at or 0) for e in closed) if closed else 0
    span = recorder.total_span() or 1.0

    rows: List[str] = []
    for e in recorder.ordered_events():
        if e.ended_at is None:
            continue
        start_pct = max(0.0, ((e.started_at or t0) - t0) / span) * 100
        width_pct = max(0.5, ((e.duration or 0) / span) * 100)
        color = _STATUS_COLORS.get(e.status, "#757575")
        meta = html_mod.escape(json.dumps(e.meta, ensure_ascii=False)) if e.meta else ""
        name = html_mod.escape(e.name)
        duration = f"{e.duration:.2f}s" if e.duration is not None else "-"
        rows.append(
            f'<div class="row"><div class="label">{name}</div>'
            f'<div class="bar-area"><div class="bar" style="left:{start_pct:.2f}%;'
            f'width:{width_pct:.2f}%;background:{color}" title="{meta}"></div></div>'
            f'<div class="dur">{duration}</div></div>'
        )

    legend = "".join(
        f'<span class="chip" style="background:{color}">{label}</span>'
        for label, color in {
            "成功": _STATUS_COLORS[STATUS_OK],
            "失败": _STATUS_COLORS[STATUS_ERROR],
            "跳过": _STATUS_COLORS[STATUS_SKIPPED],
        }.items()
    )
    return f"""<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<title>任务执行轨迹</title>
<style>
  body {{ font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; margin: 24px; background: #fafafa; }}
  h1 {{ font-size: 20px; }}
  .legend {{ margin: 8px 0 16px; }}
  .chip {{ color: #fff; padding: 2px 10px; border-radius: 10px; margin-right: 8px; font-size: 12px; }}
  .row {{ display: flex; align-items: center; margin: 4px 0; }}
  .label {{ width: 180px; font-size: 13px; text-align: right; padding-right: 10px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .bar-area {{ flex: 1; position: relative; height: 18px; background: #eee; border-radius: 3px; }}
  .bar {{ position: absolute; top: 2px; bottom: 2px; border-radius: 3px; min-width: 2px; }}
  .dur {{ width: 70px; font-size: 12px; color: #666; padding-left: 10px; }}
</style>
</head>
<body>
<h1>任务执行轨迹</h1>
<div class="legend">{legend}</div>
{chr(10).join(rows)}
</body>
</html>
"""


def render_trace(
    recorder: TraceRecorder,
    html_path: Optional[str] = None,
) -> Dict[str, str]:
    """同时产出 HTML 与 Mermaid 源码；html_path 提供时落盘"""
    html = render_waterfall_html(recorder)
    if html_path:
        output = Path(html_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(html, encoding="utf-8")
        logger.info(f"Saved trace html: {output}")
    return {"html": html, "mermaid": render_gantt_mermaid(recorder)}
