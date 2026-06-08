# process/watchdog.py
# 看门狗：超时检测、僵尸进程扫描、资源采样

import asyncio
import logging
import time
from typing import Optional

from models import TaskStatus, ProcessSample
from storage import SessionStore
from process import ProcessManager

logger = logging.getLogger(__name__)


class Watchdog:
    """
    周期性后台协程：
    - 检测超时任务并强制终止
    - 扫描僵尸进程并同步状态
    - 采样 bridge 自身资源
    """

    def __init__(
        self,
        store: SessionStore,
        process_manager: ProcessManager,
        interval: int = 30,
        sigkill_delay: int = 5,
    ):
        self._store = store
        self._process_manager = process_manager
        self._interval = interval
        self._sigkill_delay = sigkill_delay
        self._task: Optional[asyncio.Task] = None
        self._start_time = time.time()

    async def start(self) -> None:
        """启动后台循环任务"""
        if self._task is not None:
            return
        self._task = asyncio.create_task(self._loop())
        logger.info("Watchdog started")

    async def stop(self) -> None:
        """取消后台循环"""
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
            logger.info("Watchdog stopped")

    async def _loop(self) -> None:
        """后台循环"""
        while True:
            try:
                await self._tick()
            except Exception as exc:
                logger.error(f"Watchdog tick error: {exc}")
            await asyncio.sleep(self._interval)

    async def _tick(self) -> None:
        """单次扫描：超时检测 → 僵尸检测"""
        await self._check_timeouts()
        await self._reap_zombies()

    async def _check_timeouts(self) -> None:
        """检测超时任务"""
        now = time.time()
        tasks = await self._store.list_all()
        for task in tasks:
            if task.status in (
                TaskStatus.STARTED,
                TaskStatus.RUNNING,
                TaskStatus.AWAITING_APPROVAL,
            ):
                # 基于 started_at（实际运行开始时间）判断超时，若不存在则回退到 created_at
                base_time = task.started_at if task.started_at is not None else task.created_at
                elapsed = now - base_time
                if elapsed > task.timeout:
                    logger.warning(f"Task {task.session_id} timeout after {elapsed:.0f}s")
                    await self._stop_task(task.session_id, final_status=TaskStatus.TIMEOUT)

    async def _reap_zombies(self) -> None:
        """扫描僵尸进程；若 reader_loop 已退出，兜底读取剩余 stderr。"""
        tasks = await self._store.list_all()
        for task in tasks:
            if task.status in (
                TaskStatus.STARTED,
                TaskStatus.RUNNING,
                TaskStatus.AWAITING_APPROVAL,
            ):
                if task.pid and not self._process_manager.is_alive(task.pid):
                    returncode = -1
                    proc = self._process_manager.get_proc(task.pid)
                    if proc is not None:
                        returncode = proc.returncode if proc.returncode is not None else -1

                    # stderr 兜底读取：若 reader_loop 已退出，尝试读取剩余 stderr
                    stderr_tail = ""
                    if proc is not None and proc.stderr is not None:
                        try:
                            remaining = await asyncio.wait_for(proc.stderr.read(), timeout=1.0)
                            if remaining:
                                stderr_tail = remaining.decode("utf-8", errors="replace")[:2048]
                        except Exception:
                            pass

                    logger.warning(
                        f"Zombie detected: {task.session_id} pid={task.pid} rc={returncode}"
                    )
                    final_status = TaskStatus.FINISHED if returncode == 0 else TaskStatus.ERROR
                    updates = dict(status=final_status, returncode=returncode)
                    if stderr_tail:
                        updates["error_message"] = (task.error_message or "") + "\n[stderr tail] " + stderr_tail
                    await self._store.update(task.session_id, **updates)
                    self._process_manager.cleanup(task.pid)

    async def _stop_task(self, session_id: str, final_status: TaskStatus) -> None:
        """内部终止任务（用于超时）"""
        try:
            task = await self._store.get(session_id)
        except Exception:
            return
        if task.pid:
            # 超时终止也应先 SIGTERM，再 SIGKILL
            await self._process_manager.terminate(
                task.pid, sigkill_delay=self._sigkill_delay, force=False
            )
        await self._store.update(
            session_id,
            status=final_status,
            returncode=task.returncode if task.returncode is not None else -1,
        )

    def sample_self(self) -> "ProcessSample":
        """采样 bridge 自身资源占用"""
        try:
            import psutil

            p = psutil.Process()
            cpu = p.cpu_percent(interval=0.0)
            mem_pct = p.memory_percent()
            mem_mb = p.memory_info().rss / (1024 * 1024)
            return ProcessSample(cpu_percent=cpu, memory_mb=mem_mb, memory_percent=mem_pct)
        except Exception as exc:
            logger.warning(f"sample_self failed: {exc}")
            return ProcessSample(cpu_percent=0.0, memory_mb=0.0)

    @property
    def uptime_sec(self) -> float:
        """Bridge 运行时间"""
        return time.time() - self._start_time
