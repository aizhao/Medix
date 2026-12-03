"""
任务工作区

每个任务一个隔离目录，Agent 在受控范围内读写文件：
- ensure 创建目录；path_for 校验相对路径不越界（防路径穿越）；
- save_text/read_text/save_bytes/read_bytes 读写任务产物；
- list_files 列出相对路径；cleanup 释放整个工作区。
"""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from loguru import logger


class Workspace:
    """任务级隔离文件工作区"""

    def __init__(self, task_id: str, root: str = "data/workspaces"):
        if not task_id or "/" in task_id or "\\" in task_id:
            raise ValueError(f"非法 task_id: {task_id!r}")
        self.task_id = task_id
        self.root = Path(root) / task_id

    def ensure(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        return self.root

    def path_for(self, relative: str) -> Path:
        """解析相对路径并确保不越出工作区"""
        candidate = (self.root / relative).resolve()
        if not candidate.is_relative_to(self.root.resolve()):
            raise ValueError(f"路径越出工作区: {relative!r}")
        return candidate

    def save_text(self, relative: str, content: str) -> Path:
        path = self.path_for(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        logger.debug(f"工作区 {self.task_id} 写入: {relative}")
        return path

    def read_text(self, relative: str) -> str:
        return self.path_for(relative).read_text(encoding="utf-8")

    def save_bytes(self, relative: str, content: bytes) -> Path:
        path = self.path_for(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def read_bytes(self, relative: str) -> bytes:
        return self.path_for(relative).read_bytes()

    def exists(self, relative: str) -> bool:
        return self.path_for(relative).exists()

    def list_files(self) -> List[str]:
        if not self.root.exists():
            return []
        return sorted(
            str(p.relative_to(self.root))
            for p in self.root.rglob("*")
            if p.is_file()
        )

    def cleanup(self) -> None:
        import shutil

        if self.root.exists():
            shutil.rmtree(self.root)
            logger.debug(f"工作区 {self.task_id} 已清理")
