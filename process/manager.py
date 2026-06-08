# process/manager.py
# 进程管理器：封装 asyncio.create_subprocess_exec，管理子进程生命周期

import asyncio
import logging
import os
from typing import Optional

from models import ProcessSample

try:
    import psutil

    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False

logger = logging.getLogger(__name__)


class ProcessManager:
    """
    管理 kimi-cli 子进程的启动与终止。
    """

    def __init__(
        self,
        cli_path: str = "kimi",
        cli_args: Optional[list[str]] = None,
        cli_mode: str = "wire",
        agent_path: str = "kimi-agent",
    ):
        self._cli_path = cli_path
        self._cli_args = cli_args or ["--wire"]
        self._cli_mode = cli_mode
        self._agent_path = agent_path
        # pid -> asyncio.subprocess.Process
        self._procs: dict[int, asyncio.subprocess.Process] = {}

    def _build_args(self, session_id: str) -> list[str]:
        """根据 cli_mode 构建子进程启动参数。"""
        if self._cli_mode == "wire":
            return [self._cli_path, *self._cli_args, "--session", session_id]
        elif self._cli_mode == "acp":
            # kimi acp 模式：kimi acp --session <sid>
            return [self._cli_path, "acp", "--session", session_id]
        elif self._cli_mode == "agent":
            # kimi-agent 模式：直接运行 kimi-agent --session <sid>
            return [self._agent_path, "--session", session_id]
        else:
            # 未知模式回退到 wire
            logger.warning(f"Unknown cli_mode {self._cli_mode}, fallback to wire")
            return [self._cli_path, *self._cli_args, "--session", session_id]

    async def spawn(self, session_id: str, cwd: Optional[str] = None) -> int:
        """
        启动 kimi 子进程（根据 cli_mode 选择入口），返回 PID。
        """
        args = self._build_args(session_id)
        proc = await asyncio.create_subprocess_exec(
            *args,
            cwd=cwd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        pid = proc.pid
        self._procs[pid] = proc
        logger.info(f"Spawned process {pid} for session {session_id} (mode={self._cli_mode})")
        return pid

    def get_proc(self, pid: int) -> Optional[asyncio.subprocess.Process]:
        """
        获取已记录的 Process 对象。
        """
        return self._procs.get(pid)

    async def terminate(
        self, pid: int, sigkill_delay: int = 5, force: bool = False
    ) -> bool:
        """
        终止进程：先发 SIGTERM，延迟后若仍存在则 SIGKILL。
        force=True 时直接 SIGKILL。
        返回是否成功终止。
        """
        proc = self._procs.get(pid)
        if proc is None:
            logger.warning(f"No process record for pid {pid}")
            return False

        if proc.returncode is not None:
            # 进程已退出
            self._cleanup(pid)
            return True

        if force:
            proc.kill()
        else:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=sigkill_delay)
                self._cleanup(pid)
                return True
            except asyncio.TimeoutError:
                logger.warning(f"PID {pid} did not exit in {sigkill_delay}s, sending SIGKILL")
                proc.kill()

        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except asyncio.TimeoutError:
            logger.error(f"PID {pid} failed to exit even after SIGKILL")
        self._cleanup(pid)
        return True

    async def kill(self, pid: int) -> bool:
        """
        直接 SIGKILL。
        """
        return await self.terminate(pid, sigkill_delay=0, force=True)

    def is_alive(self, pid: int) -> bool:
        """
        判断进程是否存活（通过 psutil 或 os.kill）。
        """
        if HAS_PSUTIL:
            try:
                return psutil.pid_exists(pid)
            except Exception:
                pass
        try:
            os.kill(pid, 0)
            return True
        except (OSError, ProcessLookupError):
            return False

    def cleanup(self, pid: int) -> None:
        """
        公共方法：清理内部引用，释放文件描述符。
        """
        self._cleanup(pid)

    def _cleanup(self, pid: int) -> None:
        """
        清理内部引用，释放文件描述符。
        """
        proc = self._procs.pop(pid, None)
        if proc is not None:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        if hasattr(stream, "close"):
                            stream.close()
                        elif hasattr(stream, "feed_eof"):
                            stream.feed_eof()
                    except Exception:
                        pass
        logger.info(f"Cleaned up process {pid}")

    def sample_process(self, pid: int) -> ProcessSample:
        """
        使用 psutil 采样指定进程资源。
        """
        try:
            p = psutil.Process(pid)
            cpu = p.cpu_percent(interval=0.0)
            mem_mb = p.memory_info().rss / (1024 * 1024)
            mem_pct = p.memory_percent()
            num_fds: Optional[int] = None
            try:
                num_fds = p.num_fds()
            except (AttributeError, OSError):
                pass
            return ProcessSample(cpu_percent=cpu, memory_mb=mem_mb, memory_percent=mem_pct, num_fds=num_fds)
        except Exception as exc:
            logger.warning(f"sample_process failed for {pid}: {exc}")
            return ProcessSample(cpu_percent=0.0, memory_mb=0.0, num_fds=None)
