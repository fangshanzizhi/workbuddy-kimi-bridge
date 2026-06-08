# tests/test_watchdog.py
# Watchdog 单元测试

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from process.watchdog import Watchdog
from models import TaskStatus, TaskInfo
from storage import SessionStore
from process import ProcessManager


@pytest.fixture
def store():
    return SessionStore()


@pytest.fixture
def pm():
    return ProcessManager()


class TestWatchdog:
    @pytest.mark.asyncio
    async def test_start_stop(self, store, pm):
        wd = Watchdog(store, pm, interval=1)
        await wd.start()
        assert wd._task is not None
        await wd.stop()
        assert wd._task is None

    @pytest.mark.asyncio
    async def test_timeout_detection(self, store, pm):
        wd = Watchdog(store, pm, interval=3600)  # 大间隔，手动 tick
        task = TaskInfo(session_id="s1", prompt="p", timeout=1, pid=100)
        await store.create(task)
        # 让任务"已超时"
        import time
        await store.update("s1", created_at=time.time() - 10)

        with patch.object(pm, "terminate", new_callable=AsyncMock) as mock_term:
            await wd._check_timeouts()
            mock_term.assert_awaited_once()
            # 状态被更新为 timeout
            updated = await store.get("s1")
            assert updated.status == TaskStatus.TIMEOUT

    @pytest.mark.asyncio
    async def test_reap_zombies(self, store, pm):
        wd = Watchdog(store, pm, interval=3600)
        task = TaskInfo(session_id="s1", prompt="p", pid=123, status=TaskStatus.RUNNING)
        await store.create(task)

        mock_proc = MagicMock()
        mock_proc.returncode = 1
        mock_proc.stderr = None
        pm._procs[123] = mock_proc

        with patch.object(pm, "is_alive", return_value=False):
            await wd._reap_zombies()
            updated = await store.get("s1")
            assert updated.status == TaskStatus.ERROR
            assert updated.returncode == 1

    @pytest.mark.asyncio
    async def test_reap_zombies_rc0(self, store, pm):
        wd = Watchdog(store, pm, interval=3600)
        task = TaskInfo(session_id="s1", prompt="p", pid=123, status=TaskStatus.RUNNING)
        await store.create(task)

        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stderr = None
        pm._procs[123] = mock_proc

        with patch.object(pm, "is_alive", return_value=False):
            await wd._reap_zombies()
            updated = await store.get("s1")
            assert updated.status == TaskStatus.FINISHED

    @pytest.mark.asyncio
    async def test_reap_zombies_no_proc_record(self, store, pm):
        wd = Watchdog(store, pm, interval=3600)
        task = TaskInfo(session_id="s1", prompt="p", pid=123, status=TaskStatus.RUNNING)
        await store.create(task)

        with patch.object(pm, "is_alive", return_value=False):
            await wd._reap_zombies()
            updated = await store.get("s1")
            # returncode=-1 != 0，所以标记为 ERROR
            assert updated.status == TaskStatus.ERROR
            assert updated.returncode == -1

    def test_sample_self(self, store, pm):
        wd = Watchdog(store, pm)
        with patch("psutil.Process") as mock_cls:
            mock_proc = MagicMock()
            mock_proc.cpu_percent = MagicMock(return_value=2.0)
            mock_proc.memory_percent = MagicMock(return_value=30.0)
            mock_proc.memory_info.return_value.rss = 1024 * 1024 * 50
            mock_cls.return_value = mock_proc
            sample = wd.sample_self()
            assert sample.cpu_percent == 2.0
            assert sample.memory_mb == 50.0

    def test_uptime(self, store, pm):
        wd = Watchdog(store, pm)
        assert wd.uptime_sec >= 0
