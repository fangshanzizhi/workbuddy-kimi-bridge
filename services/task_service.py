# services/task_service.py
# 任务业务逻辑：编排任务生命周期

import asyncio
import logging
import time
from typing import Optional

from models import (
    TaskInfo,
    TaskStatus,
    TaskCreateRequest,
    TaskCreateResponse,
    TaskStatusResponse,
    TaskLogsResponse,
    TaskSummary,
    TaskListResponse,
)
from storage import SessionStore
from process import ProcessManager
from wire import WireSession, WireEventHandler
from common.exceptions import (
    SessionNotFoundError,
    MaxConcurrentError,
    SessionConflictError,
    SpawnFailedError,
)
from common.sanitizer import sanitize

logger = logging.getLogger(__name__)


def _tail_lines(text: str, tail: int) -> tuple[list[str], int]:
    """返回最后 `tail` 行及总行数，避免全量 splitlines()（当 tail 有效时）。"""
    if not text:
        return [], 0

    total = text.count("\n")
    if not text.endswith("\n"):
        total += 1

    if tail <= 0:
        return [], total
    if tail >= total:
        return text.splitlines(), total

    skip = total - tail
    idx = 0
    for _ in range(skip):
        idx = text.find("\n", idx)
        if idx == -1:
            break
        idx += 1

    return text[idx:].splitlines(), total


class TaskService:
    """
    任务生命周期编排服务。
    """

    def __init__(
        self,
        store: SessionStore,
        process_manager: ProcessManager,
        event_handler: WireEventHandler,
        default_timeout: int = 600,
        max_concurrent_tasks: int = 5,
        config: Optional["BridgeConfig"] = None,
    ):
        self._store = store
        self._process_manager = process_manager
        self._event_handler = event_handler
        self._default_timeout = default_timeout
        self._max_concurrent_tasks = max_concurrent_tasks
        self._config = config
        # session_id -> WireSession 运行时映射
        self._sessions: dict[str, WireSession] = {}
        self._create_lock = asyncio.Lock()

    async def create_task(self, req: TaskCreateRequest) -> TaskCreateResponse:
        """
        校验并发上限 → 创建 TaskInfo → spawn → WireSession.start → 持久化
        """
        async with self._create_lock:
            active = await self._store.count_active()
            if active >= self._max_concurrent_tasks:
                raise MaxConcurrentError(
                    f"max concurrent tasks ({self._max_concurrent_tasks}) exceeded"
                )

            session_id = req.session_id or f"kb-{time.time():.6f}"
            task = TaskInfo(
                session_id=session_id,
                prompt=req.prompt,
                timeout=req.timeout or self._default_timeout,
                auto_approve=req.auto_approve if req.auto_approve is not None else True,
                cwd=req.cwd,
            )
            await self._store.create(task)

            try:
                pid = await self._process_manager.spawn(
                    session_id=session_id, cwd=req.cwd
                )
            except Exception as exc:
                await self._store.update(session_id, status=TaskStatus.ERROR)
                raise SpawnFailedError(f"spawn failed: {exc}") from exc

            await self._store.update(session_id, pid=pid)
            task.pid = pid

            proc = self._process_manager.get_proc(pid)
            if proc is None:
                await self._store.update(session_id, status=TaskStatus.ERROR)
                raise SpawnFailedError("process record missing after spawn")

            wire_session = WireSession(
                session_id=session_id,
                process=proc,
                store=self._store,
                task_info=task,
                handler=self._event_handler,
                config=self._config,
                process_manager=self._process_manager,
            )
            self._sessions[session_id] = wire_session

            try:
                await wire_session.start(prompt=req.prompt)
            except Exception as exc:
                await self._store.update(session_id, status=TaskStatus.ERROR)
                self._sessions.pop(session_id, None)
                await self._process_manager.terminate(pid)
                raise

            return TaskCreateResponse(
                session_id=session_id,
                status=TaskStatus.STARTED,
                pid=pid,
            )

    async def get_task(self, session_id: str) -> TaskStatusResponse:
        """
        查询 TaskInfo → 采样资源 → 组装响应
        """
        task = await self._store.get(session_id)
        cpu_percent = 0.0
        memory_mb = 0.0
        if task.pid is not None and self._process_manager.is_alive(task.pid):
            sample = self._process_manager.sample_process(task.pid)
            cpu_percent = sample.cpu_percent
            memory_mb = sample.memory_mb

        # 优先从运行中的 WireSession 获取最新输出，避免读取过期的 output_buffer
        wire = self._sessions.get(session_id)
        output = wire.get_output() if wire is not None else task.output_buffer
        # 接口只返回最近 3000 字符
        if len(output) > 3000:
            output = output[-3000:]
        output = sanitize(output)

        return TaskStatusResponse(
            session_id=task.session_id,
            status=task.status,
            cpu_percent=cpu_percent,
            memory_mb=memory_mb,
            elapsed_sec=task.elapsed_sec,
            output=output,
            tool_calls_count=task.tool_calls_count,
            pending_request=task.pending_request,
        )

    async def get_logs(
        self, session_id: str, tail: Optional[int] = None
    ) -> TaskLogsResponse:
        """
        按行分割输出缓冲，支持 tail 行数。
        """
        task = await self._store.get(session_id)
        # 优先从运行中的 WireSession 获取最新输出
        wire = self._sessions.get(session_id)
        buffer = wire.get_output() if wire is not None else task.output_buffer
        if tail is not None and tail > 0:
            lines, total = _tail_lines(buffer, tail)
        else:
            lines = buffer.splitlines()
            total = len(lines)
        lines = [sanitize(line) for line in lines]
        return TaskLogsResponse(lines=lines, total=total)

    async def stop_task(self, session_id: str) -> TaskStatusResponse:
        """
        幂等终止任务。
        """
        task = await self._store.get(session_id)
        if task.status in (TaskStatus.STOPPED, TaskStatus.FINISHED, TaskStatus.ERROR, TaskStatus.TIMEOUT):
            # 已是终态，直接返回
            return await self.get_task(session_id)

        await self._store.update(session_id, status=TaskStatus.STOPPED)

        if task.pid is not None:
            await self._process_manager.terminate(task.pid)

        wire_session = self._sessions.pop(session_id, None)
        if wire_session is not None:
            await wire_session.stop()

        return await self.get_task(session_id)

    async def list_tasks(self) -> TaskListResponse:
        """
        聚合全部 TaskSummary。
        """
        tasks = await self._store.list_all()
        summaries = [
            TaskSummary(
                session_id=t.session_id,
                status=t.status,
                prompt_preview=t.prompt_preview,
                elapsed_sec=t.elapsed_sec,
            )
            for t in tasks
        ]
        return TaskListResponse(tasks=summaries, count=len(summaries))

    def get_wire_session(self, session_id: str) -> Optional[WireSession]:
        """获取运行时 WireSession 对象（供 ApprovalService 使用）"""
        return self._sessions.get(session_id)

    async def terminate_process(self, session_id: str) -> None:
        """终止指定 session 的子进程（供 ApprovalService 在 WireSession 丢失时调用）"""
        task = await self._store.get(session_id)
        if task.pid is not None:
            await self._process_manager.terminate(task.pid)
