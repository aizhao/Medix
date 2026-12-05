"""
Deep Agent Runtime - Checkpoint 持久化与恢复

执行器每完成一个批次后把状态落盘为 JSON，任务中断后可恢复：
- 恢复时复用已成功步骤的输出，只重新执行失败/跳过/未执行的步骤；
- 计划动态更新时复用 ID 仍匹配的步骤结果；
- 写入采用临时文件 + os.replace 保证原子性。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

from loguru import logger


@dataclass
class Checkpoint:
    task_id: str
    plan: Dict[str, Any]
    results: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    aborted: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "plan": self.plan,
            "results": self.results,
            "aborted": self.aborted,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Checkpoint":
        return cls(
            task_id=str(data["task_id"]),
            plan=data["plan"],
            results={str(k): v for k, v in data.get("results", {}).items()},
            aborted=bool(data.get("aborted", False)),
        )


class CheckpointStore:
    """基于 JSON 文件的检查点存储"""

    def __init__(self, directory: str = "data/checkpoints"):
        self.directory = Path(directory)

    def path_for(self, task_id: str) -> Path:
        return self.directory / f"{task_id}.json"

    def save(self, checkpoint: Checkpoint) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.path_for(checkpoint.task_id)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(checkpoint.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp, path)
        return path

    def load(self, task_id: str) -> Optional[Checkpoint]:
        path = self.path_for(task_id)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return Checkpoint.from_dict(data)
        except (json.JSONDecodeError, KeyError) as exc:
            logger.warning(f"检查点 {task_id} 损坏，忽略: {exc}")
            return None

    def delete(self, task_id: str) -> bool:
        path = self.path_for(task_id)
        if path.exists():
            path.unlink()
            return True
        return False
