# tests/test_storage.py
# SessionStore 单元测试

import json
from pathlib import Path

import pytest

from models import TaskInfo, TaskStatus
from storage import SessionStore
from common.exceptions import SessionNotFoundError, SessionConflictError


@pytest.fixture
def store():
    return SessionStore()


class TestSessionStore:
    @pytest.mark.asyncio
    async def test_create_and_get(self):
        s = SessionStore()
        task = TaskInfo(session_id="s1", prompt="hello")
        await s.create(task)
        got = await s.get("s1")
        assert got.session_id == "s1"

    @pytest.mark.asyncio
    async def test_get_not_found(self):
        s = SessionStore()
        with pytest.raises(SessionNotFoundError):
            await s.get("not_exist")

    @pytest.mark.asyncio
    async def test_create_conflict(self):
        s = SessionStore()
        task = TaskInfo(session_id="s1", prompt="hello")
        await s.create(task)
        with pytest.raises(SessionConflictError):
            await s.create(task)

    @pytest.mark.asyncio
    async def test_create_non_conflict_for_finished(self):
        s = SessionStore()
        task = TaskInfo(session_id="s1", prompt="hello", status=TaskStatus.FINISHED)
        await s.create(task)
        task2 = TaskInfo(session_id="s1", prompt="world")
        await s.create(task2)
        got = await s.get("s1")
        assert got.prompt == "world"

    @pytest.mark.asyncio
    async def test_update(self):
        s = SessionStore()
        task = TaskInfo(session_id="s1", prompt="hello")
        await s.create(task)
        await s.update("s1", status=TaskStatus.RUNNING, output_buffer="out")
        got = await s.get("s1")
        assert got.status == TaskStatus.RUNNING
        assert got.output_buffer == "out"

    @pytest.mark.asyncio
    async def test_update_not_found(self):
        s = SessionStore()
        with pytest.raises(SessionNotFoundError):
            await s.update("s1", status=TaskStatus.RUNNING)

    @pytest.mark.asyncio
    async def test_delete(self):
        s = SessionStore()
        task = TaskInfo(session_id="s1", prompt="hello")
        await s.create(task)
        await s.delete("s1")
        with pytest.raises(SessionNotFoundError):
            await s.get("s1")

    @pytest.mark.asyncio
    async def test_list_all(self):
        s = SessionStore()
        await s.create(TaskInfo(session_id="s1", prompt="a"))
        await s.create(TaskInfo(session_id="s2", prompt="b"))
        all_tasks = await s.list_all()
        assert len(all_tasks) == 2

    @pytest.mark.asyncio
    async def test_count_active(self):
        s = SessionStore()
        await s.create(TaskInfo(session_id="s1", prompt="a", status=TaskStatus.RUNNING))
        await s.create(TaskInfo(session_id="s2", prompt="b", status=TaskStatus.FINISHED))
        assert await s.count_active() == 1

    @pytest.mark.asyncio
    async def test_persist_and_load(self, tmp_path):
        path = tmp_path / "sessions.json"
        s = SessionStore(persist_path=path)
        await s.create(TaskInfo(session_id="s1", prompt="hello"))
        await s.persist()
        assert path.exists()

        s2 = SessionStore(persist_path=path)
        await s2.load()
        got = await s2.get("s1")
        assert got.prompt == "hello"

    @pytest.mark.asyncio
    async def test_load_no_file(self):
        s = SessionStore(persist_path=Path("/nonexistent/sessions.json"))
        await s.load()  # 不应抛异常
        assert await s.count_active() == 0
