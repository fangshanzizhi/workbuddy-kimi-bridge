import logging
import time
import uuid

from bridge_api.core_client.client import BridgeCoreClient
from bridge_api.models.schemas import (
    TaskCreateRequest,
    TaskCreateResponse,
    TaskInfo,
    TaskLogsResponse,
    TaskStatus,
    TaskStatusResponse,
    TaskListResponse,
)
from bridge_api.storage.session_store import SessionStore

logger = logging.getLogger(__name__)


class TaskService:
    def __init__(
        self,
        store: SessionStore,
        core_client: BridgeCoreClient,
        max_concurrent_tasks: int = 5,
    ):
        self._store = store
        self._core = core_client
        self._max_concurrent = max_concurrent_tasks

    async def create_task(self, req: TaskCreateRequest) -> TaskCreateResponse:
        active = await self._store.count_active()
        if active >= self._max_concurrent:
            raise Exception("max concurrent tasks exceeded")

        session_id = req.session_id or f"wb-{uuid.uuid4().hex[:8]}"
        task = TaskInfo(
            session_id=session_id,
            prompt=req.prompt,
            timeout=req.timeout,
            auto_approve=req.auto_approve,
            status=TaskStatus.STARTED,
        )
        await self._store.create(task)

        try:
            resp = await self._core.spawn(
                session_id=session_id,
                prompt=req.prompt,
                timeout_sec=req.timeout,
                cwd=req.cwd or "",
            )
        except Exception as e:
            logger.error("core spawn failed: %s", e)
            await self._store.update(
                session_id,
                status=TaskStatus.ERROR,
                error_message=f"spawn failed: {e}",
            )
            raise

        if not resp.success:
            await self._store.update(
                session_id,
                status=TaskStatus.ERROR,
                error_message=resp.error,
            )
            raise Exception(resp.error)

        await self._store.update(
            session_id,
            pid=resp.pid,
            started_at=time.time(),
        )

        return TaskCreateResponse(
            session_id=session_id,
            status=TaskStatus.STARTED,
            pid=resp.pid,
        )

    async def get_task(self, session_id: str) -> TaskStatusResponse:
        task = await self._store.get(session_id)
        elapsed = 0.0
        if task.started_at:
            elapsed = time.time() - task.started_at
        elif task.created_at:
            elapsed = time.time() - task.created_at

        return TaskStatusResponse(
            session_id=task.session_id,
            status=task.status,
            pid=task.pid,
            cpu_percent=0.0,
            memory_mb=0.0,
            elapsed_sec=elapsed,
            output=task.output_buffer[-2000:] if task.output_buffer else "",
            tool_calls_count=task.tool_calls_count,
            pending_request=task.pending_request,
        )

    async def get_logs(self, session_id: str, tail: int = 50) -> TaskLogsResponse:
        task = await self._store.get(session_id)
        lines = task.output_buffer.splitlines()
        total = len(lines)
        if tail > 0 and tail < total:
            lines = lines[-tail:]
        return TaskLogsResponse(lines=lines, total=total)

    async def stop_task(self, session_id: str) -> TaskStatusResponse:
        task = await self._store.get(session_id)
        if task.status in (TaskStatus.FINISHED, TaskStatus.ERROR, TaskStatus.TIMEOUT, TaskStatus.STOPPED):
            return await self.get_task(session_id)

        try:
            await self._core.stop(session_id, force=False)
        except Exception as e:
            logger.warning("stop task failed: %s", e)

        await self._store.update(
            session_id,
            status=TaskStatus.STOPPED,
            finished_at=time.time(),
        )
        return await self.get_task(session_id)

    async def list_tasks(self) -> TaskListResponse:
        tasks = await self._store.list_all()
        summaries = [
            {
                "session_id": t.session_id,
                "status": t.status.value,
                "prompt_preview": t.prompt[:80],
                "elapsed_sec": (time.time() - t.created_at) if t.created_at else 0,
            }
            for t in tasks
        ]
        return TaskListResponse(tasks=summaries, count=len(summaries))
