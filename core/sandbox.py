"""
代码沙箱

受限执行代码片段与命令：
- 子进程隔离（python -I：忽略环境变量与用户站点，防意外导入）；
- 环境变量只保留 PATH/HOME，超时强杀；
- 输出截断，防止结果挤爆上下文。
"""
from __future__ import annotations

import asyncio
import os
import sys
from dataclasses import dataclass
from typing import List, Optional

from loguru import logger


@dataclass
class SandboxResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False

    @property
    def success(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


class CodeSandbox:
    """子进程级代码执行沙箱"""

    def __init__(
        self,
        python: Optional[str] = None,
        timeout: float = 30.0,
        max_output: int = 10000,
        cwd: Optional[str] = None,
    ):
        self.python = python or sys.executable
        self.timeout = timeout
        self.max_output = max_output
        self.cwd = cwd

    async def run_python(self, code: str) -> SandboxResult:
        return await self._run([self.python, "-I", "-c", code])

    async def run_command(self, argv: List[str]) -> SandboxResult:
        return await self._run(list(argv))

    async def _run(self, argv: List[str]) -> SandboxResult:
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
        }
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self.cwd,
                env=env,
            )
        except FileNotFoundError as exc:
            return SandboxResult(exit_code=127, stdout="", stderr=str(exc))

        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                process.communicate(), timeout=self.timeout
            )
            return SandboxResult(
                exit_code=process.returncode or 0,
                stdout=self._truncate(stdout_b.decode("utf-8", errors="replace")),
                stderr=self._truncate(stderr_b.decode("utf-8", errors="replace")),
            )
        except asyncio.TimeoutError:
            process.kill()
            await process.communicate()
            logger.warning(f"沙箱执行超时（>{self.timeout}s）: {argv[:2]}")
            return SandboxResult(exit_code=-1, stdout="", stderr="", timed_out=True)

    def _truncate(self, text: str) -> str:
        if len(text) <= self.max_output:
            return text
        return text[:self.max_output] + f"\n...[输出截断，共 {len(text)} 字符]..."
