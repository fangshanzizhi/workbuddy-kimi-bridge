# tests/test_process_manager.py
# ProcessManager 单元测试

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from process import ProcessManager
from models import ProcessSample


class TestProcessManager:
    @pytest.mark.asyncio
    async def test_spawn_and_cleanup(self):
        pm = ProcessManager(cli_path="echo", cli_args=["hello"])
        # 由于真实 spawn 会创建进程，使用 mock
        mock_proc = MagicMock()
        mock_proc.pid = 12345
        mock_proc.returncode = None
        mock_proc.kill = MagicMock()
        mock_proc.terminate = MagicMock()
        mock_proc.wait = AsyncMock(return_value=0)

        with patch("asyncio.create_subprocess_exec", new_callable=AsyncMock, return_value=mock_proc):
            pid = await pm.spawn("sid", cwd="/tmp")
            assert pid == 12345
            assert pm.get_proc(pid) is mock_proc

        # cleanup
        pm._cleanup(pid)
        assert pm.get_proc(pid) is None
        # 验证所有管道流均尝试关闭
        mock_proc.stdin.close.assert_called_once()
        mock_proc.stdout.close.assert_called_once()
        mock_proc.stderr.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_terminate_normal_exit(self):
        pm = ProcessManager()
        mock_proc = MagicMock()
        mock_proc.pid = 100
        mock_proc.returncode = 0
        pm._procs[100] = mock_proc

        assert await pm.terminate(100) is True
        assert pm.get_proc(100) is None

    @pytest.mark.asyncio
    async def test_terminate_wait_then_kill(self):
        pm = ProcessManager()
        mock_proc = MagicMock()
        mock_proc.pid = 101
        mock_proc.returncode = None
        mock_proc.terminate = MagicMock()
        mock_proc.kill = MagicMock()
        # 第一次 wait 永不返回（模拟不退出），第二次 wait（kill 后）返回
        mock_proc.wait = AsyncMock(side_effect=[asyncio.TimeoutError, None])

        pm._procs[101] = mock_proc
        with patch("asyncio.wait_for", side_effect=[
            asyncio.wait_for(mock_proc.wait(), timeout=1),  # 第一次正常
        ]):
            # 由于我们模拟了 wait_for 的异常，需要重新构造测试
            pass

        # 简化：直接测试 terminate 内部逻辑
        # 这里我们手动触发流程
        mock_proc.terminate = MagicMock()
        mock_proc.kill = MagicMock()
        mock_proc.wait = AsyncMock(return_value=None)

        # 使用 patch 替换 asyncio.wait_for
        async def fake_wait_for(coro, timeout):
            if timeout == 5:
                raise asyncio.TimeoutError()
            return await coro

        with patch("asyncio.wait_for", side_effect=fake_wait_for):
            result = await pm.terminate(101, sigkill_delay=5)
            assert result is True
            mock_proc.kill.assert_called_once()

    def test_is_alive_psutil(self):
        pm = ProcessManager()
        with patch("psutil.pid_exists", return_value=True):
            assert pm.is_alive(1) is True
        with patch("psutil.pid_exists", return_value=False):
            assert pm.is_alive(1) is False

    def test_is_alive_fallback(self):
        pm = ProcessManager()
        # 模拟 psutil.pid_exists 异常时 fallback 到 os.kill
        with patch("psutil.pid_exists", side_effect=Exception("no psutil")):
            with patch("os.kill", return_value=None):
                assert pm.is_alive(1) is True

    def test_sample_process(self):
        pm = ProcessManager()
        mock_psutil_proc = MagicMock()
        mock_psutil_proc.cpu_percent = MagicMock(return_value=5.5)
        mock_psutil_proc.memory_info = MagicMock()
        mock_psutil_proc.memory_info.return_value.rss = 1024 * 1024 * 100  # 100MB
        mock_psutil_proc.num_fds = MagicMock(return_value=10)

        with patch("psutil.Process", return_value=mock_psutil_proc):
            sample = pm.sample_process(123)
            assert sample.cpu_percent == 5.5
            assert sample.memory_mb == 100.0
            assert sample.num_fds == 10

    def test_sample_process_failure(self):
        pm = ProcessManager()
        with patch("psutil.Process", side_effect=Exception("no proc")):
            sample = pm.sample_process(123)
            assert sample.cpu_percent == 0.0
            assert sample.memory_mb == 0.0
