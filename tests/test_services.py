# tests/test_services.py
# TaskService / ApprovalService 单元测试

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from models import (
    TaskCreateRequest,
    TaskInfo,
    TaskStatus,
    ApprovalRequest,
    ApproveRequest,
)
from storage import SessionStore
from process import ProcessManager
from wire import WireEventHandler
from services import TaskService, ApprovalService
from common.exceptions import MaxConcurrentError, SessionNotFoundError, NoPendingApprovalError


@pytest.fixture
def store():
    return SessionStore()


@pytest.fixture
def pm():
    return ProcessManager()


@pytest.fixture
def event_handler(store):
    return WireEventHandler(store)


class TestTaskService:
    @pytest.mark.asyncio
    async def test_create_task_max_concurrent(self, store, pm, event_handler):
        svc = TaskService(store, pm, event_handler, max_concurrent_tasks=0)
        req = TaskCreateRequest(prompt="hello")
        with pytest.raises(MaxConcurrentError):
            await svc.create_task(req)

    @pytest.mark.asyncio
    async def test_create_task_success(self, store, pm, event_handler):
        svc = TaskService(store, pm, event_handler, max_concurrent_tasks=5)
        req = TaskCreateRequest(prompt="hello", session_id="s1")

        mock_proc = MagicMock()
        mock_proc.pid = 100
        mock_proc.stdout = asyncio.StreamReader()
        mock_proc.stdin = None
        mock_proc.stderr = None

        with patch.object(pm, "spawn", new_callable=AsyncMock, return_value=100):
            with patch.object(pm, "get_proc", return_value=mock_proc):
                with patch("wire.WireSession.start", new_callable=AsyncMock):
                    resp = await svc.create_task(req)
                    assert resp.session_id == "s1"
                    assert resp.pid == 100

    @pytest.mark.asyncio
    async def test_get_task(self, store, pm, event_handler):
        svc = TaskService(store, pm, event_handler)
        await store.create(TaskInfo(session_id="s1", prompt="hello", pid=100))
        with patch.object(pm, "is_alive", return_value=True):
            with patch.object(pm, "sample_process", return_value=MagicMock(cpu_percent=5.0, memory_mb=10.0)):
                resp = await svc.get_task("s1")
                assert resp.session_id == "s1"
                assert resp.cpu_percent == 5.0

    @pytest.mark.asyncio
    async def test_get_logs(self, store, pm, event_handler):
        svc = TaskService(store, pm, event_handler)
        await store.create(TaskInfo(session_id="s1", prompt="hello", output_buffer="a\nb\nc"))
        resp = await svc.get_logs("s1", tail=2)
        assert resp.total == 3
        assert resp.lines == ["b", "c"]

    @pytest.mark.asyncio
    async def test_stop_task(self, store, pm, event_handler):
        svc = TaskService(store, pm, event_handler)
        await store.create(TaskInfo(session_id="s1", prompt="hello", pid=100, status=TaskStatus.RUNNING))
        with patch.object(pm, "terminate", new_callable=AsyncMock, return_value=True):
            resp = await svc.stop_task("s1")
            assert resp.status == TaskStatus.STOPPED

    @pytest.mark.asyncio
    async def test_stop_task_idempotent(self, store, pm, event_handler):
        svc = TaskService(store, pm, event_handler)
        await store.create(TaskInfo(session_id="s1", prompt="hello", status=TaskStatus.STOPPED))
        resp = await svc.stop_task("s1")
        assert resp.status == TaskStatus.STOPPED

    @pytest.mark.asyncio
    async def test_list_tasks(self, store, pm, event_handler):
        svc = TaskService(store, pm, event_handler)
        await store.create(TaskInfo(session_id="s1", prompt="hello"))
        resp = await svc.list_tasks()
        assert resp.count == 1


class TestApprovalService:
    @pytest.mark.asyncio
    async def test_submit_manual_approval_no_pending(self, store, pm, event_handler):
        svc = TaskService(store, pm, event_handler)
        approval_svc = ApprovalService(store, svc)
        await store.create(TaskInfo(session_id="s1", prompt="hello"))
        with pytest.raises(NoPendingApprovalError):
            await approval_svc.submit_manual_approval("s1", approved=True)

    @pytest.mark.asyncio
    async def test_submit_manual_approval_success(self, store, pm, event_handler):
        svc = TaskService(store, pm, event_handler)
        approval_svc = ApprovalService(store, svc)
        req = ApprovalRequest(id="r1", command="ls", description="list")
        await store.create(TaskInfo(session_id="s1", prompt="hello", pending_request=req))
        # 没有 WireSession，会走 store-only 路径
        resp = await approval_svc.submit_manual_approval("s1", approved=True, reason="ok")
        assert resp.approved is True
        assert resp.status == "continued"
        task = await store.get("s1")
        assert task.pending_request is None
        # 验证锁对象已被清理
        assert "s1" not in approval_svc._locks

    @pytest.mark.asyncio
    async def test_get_pending(self, store, pm, event_handler):
        svc = TaskService(store, pm, event_handler)
        approval_svc = ApprovalService(store, svc)
        req = ApprovalRequest(id="r1", command="ls", description="list")
        await store.create(TaskInfo(session_id="s1", prompt="hello", pending_request=req))
        pending = await approval_svc.get_pending("s1")
        assert pending is not None
        assert pending.id == "r1"
