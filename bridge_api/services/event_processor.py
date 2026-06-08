import asyncio
import logging

from bridge_api.core_client.client import BridgeCoreClient
from bridge_api.events.publisher import EventPublisher
from bridge_api.models.schemas import TaskStatus
from bridge_api.storage.session_store import SessionStore

logger = logging.getLogger(__name__)


class EventProcessor:
    def __init__(
        self,
        core_client: BridgeCoreClient,
        store: SessionStore,
        publisher: EventPublisher = None,
    ):
        self._core = core_client
        self._store = store
        self._publisher = publisher

    async def start(self):
        """后台任务：持续订阅 Rust Core 的全局事件流"""
        while True:
            try:
                await self._consume_stream()
            except Exception as e:
                logger.error("event subscription error: %s", e)
                await asyncio.sleep(2)

    async def _consume_stream(self):
        """将同步 gRPC 流转换为异步消费"""
        queue = asyncio.Queue()

        def feeder():
            try:
                for event in self._core.subscribe_events():
                    # 使用 call_soon_threadsafe 在线程中安全地放入队列
                    loop.call_soon_threadsafe(queue.put_nowait, event)
            except Exception as e:
                logger.warning("event stream feeder ended: %s", e)
                loop.call_soon_threadsafe(queue.put_nowait, None)

        loop = asyncio.get_running_loop()
        # 启动后台线程消费同步流
        import threading
        t = threading.Thread(target=feeder, daemon=True)
        t.start()

        while True:
            event = await queue.get()
            if event is None:
                break
            try:
                await self._handle_event(event)
            except Exception as e:
                logger.error("handle event failed: %s", e)

    async def _handle_event(self, event):
        session_id = event.session_id
        kind = event.WhichOneof("payload")

        if kind == "initialized":
            await self._store.update(session_id, status=TaskStatus.RUNNING)

        elif kind == "text_part":
            await self._store.append_output(session_id, event.text_part.text)

        elif kind == "approval_request":
            await self._store.update(
                session_id,
                status=TaskStatus.AWAITING_APPROVAL,
                pending_request={
                    "id": event.approval_request.request_id,
                    "command": event.approval_request.command,
                    "description": event.approval_request.description,
                },
            )

        elif kind == "status_update":
            status_str = event.status_update.status
            try:
                status = TaskStatus(status_str)
            except ValueError:
                status = TaskStatus.RUNNING
            await self._store.update(session_id, status=status)

        elif kind == "process_exit":
            code = event.process_exit.exit_code
            status = TaskStatus.FINISHED if code == 0 else TaskStatus.ERROR
            await self._store.update(
                session_id,
                status=status,
                returncode=code,
            )

        elif kind == "error":
            await self._store.update(
                session_id,
                status=TaskStatus.ERROR,
                error_message=event.error.message,
            )

        # 发布到 Redis
        if self._publisher:
            await self._publisher.publish(
                kind or "unknown",
                {"session_id": session_id},
            )
