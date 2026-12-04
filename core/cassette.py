"""Cassette record/replay for LLM exchanges and task step results.

Two independent layers share one directory:
- ``<dir>/<name>.jsonl``: every LLM request/response exchange, keyed by a
  deterministic hash of the request payload;
- ``<dir>/tasks/<task_id>.json``: per-task step outputs for demo/regression
  runs that must not touch the network or the models.

Modes come from the environment on every call so tests and operators can
switch without rebuilding clients:
- ``MEDIX_CASSETTE_MODE``: off | record | replay for LLM exchanges;
- ``MEDIX_TASK_CASSETTE``: off | record | replay for task step results.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

_LOCK = threading.Lock()
_INDEX_CACHE: Dict[str, Any] = {}


def mode(name: str = "MEDIX_CASSETTE_MODE") -> str:
    value = str(os.getenv(name, "off")).strip().lower()
    return value if value in {"off", "record", "replay"} else "off"


def cassette_dir(directory: Optional[str] = None) -> Path:
    root = directory or os.getenv("MEDIX_CASSETTE_DIR", "data/cassettes")
    return Path(root)


def _request_key(kind: str, payload: Dict[str, Any]) -> str:
    blob = json.dumps({"kind": kind, "payload": payload}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _cassette_path(directory: Optional[str] = None) -> Path:
    name = str(os.getenv("MEDIX_CASSETTE_NAME", "default")).strip() or "default"
    safe = "".join(ch for ch in name if ch.isalnum() or ch in {"-", "_"}) or "default"
    return cassette_dir(directory) / f"{safe}.jsonl"


def _load_index(path: Path) -> Dict[str, List[Any]]:
    try:
        stat = path.stat()
    except OSError:
        return {}
    # Docker bind mounts can report second-granularity mtime, so size is part
    # of the freshness check as well; record_exchange also drops the cache.
    stamp = (stat.st_mtime_ns, stat.st_size)
    cached = _INDEX_CACHE.get(str(path))
    if cached is not None and cached[0] == stamp:
        return cached[1]
    index: Dict[str, List[Any]] = {}
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                index.setdefault(str(entry.get("key")), []).append(entry.get("response"))
    except OSError:
        return {}
    _INDEX_CACHE[str(path)] = (stamp, index)
    return index


def replay_exchange(kind: str, payload: Dict[str, Any], directory: Optional[str] = None) -> Any:
    """Return the next recorded response, or None when the key is absent."""
    key = _request_key(kind, payload)
    with _LOCK:
        index = _load_index(_cassette_path(directory))
        queue = index.get(key)
        if not queue:
            return None
        return queue.pop(0)


def record_exchange(kind: str, payload: Dict[str, Any], response: Any, directory: Optional[str] = None) -> None:
    path = _cassette_path(directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    key = _request_key(kind, payload)
    line = json.dumps(
        {"key": key, "kind": kind, "response": response},
        ensure_ascii=False,
        default=str,
    )
    with _LOCK:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        cached = _INDEX_CACHE.get(str(path))
        if cached is not None:
            # Merge into the live index so replay's pop-per-key state survives
            # and the new recording is visible without a reload.
            cached[1].setdefault(key, []).append(response)
            try:
                stat = path.stat()
            except OSError:
                _INDEX_CACHE.pop(str(path), None)
            else:
                _INDEX_CACHE[str(path)] = ((stat.st_mtime_ns, stat.st_size), cached[1])


class TaskCassette:
    """Per-task step outputs used by TaskRunner replay."""

    def __init__(self, directory: Optional[str] = None, mode_name: str = "MEDIX_TASK_CASSETTE"):
        self.directory = cassette_dir(directory)
        self.mode_name = mode_name

    @property
    def mode(self) -> str:
        return mode(self.mode_name)

    def _path(self, task_id: str) -> Path:
        safe = "".join(ch for ch in task_id if ch.isalnum() or ch in {"-", "_"}) or "task"
        return self.directory / "tasks" / f"{safe}.json"

    def _load(self, task_id: str) -> Dict[str, Any]:
        path = self._path(task_id)
        if not path.exists():
            return {"task_id": task_id, "steps": {}}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"task_id": task_id, "steps": {}}
        if not isinstance(data, dict) or not isinstance(data.get("steps"), dict):
            return {"task_id": task_id, "steps": {}}
        return data

    def load_step(self, task_id: str, step_id: str) -> Optional[Dict[str, Any]]:
        value = self._load(task_id)["steps"].get(step_id)
        return value if isinstance(value, dict) else None

    def save_step(self, task_id: str, step_id: str, result: Dict[str, Any]) -> None:
        path = self._path(task_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            data = self._load(task_id)
            data["steps"][step_id] = result
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
            os.replace(tmp, path)

    def delete(self, task_id: str) -> bool:
        path = self._path(task_id)
        if path.exists():
            path.unlink()
            return True
        return False
