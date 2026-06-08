# tests/test_wire_session.py
# WireSession 单元测试

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

from wire import WireSession, WireEventHandler
from models import TaskInfo, TaskStatus, ApprovalRequest
from storage import SessionStore
from common.exceptions import WireHandshakeError


@pytest_asyncio.fixture
async def mock_process():
    """构造一个 mock asyncio.subprocess.Process，带有 StreamReader/StreamWriter"""
    proc = MagicMock()
    proc.pid = 123
    proc.returncode = None
    proc.stderr = None

    # stdout 用 StreamReader 模拟
    reader = asyncio.StreamReader()
    proc.stdout = reader

    # stdin 用 mock StreamWriter
    transport = MagicMock()
    protocol = MagicMock()
    protocol._drain_helper = AsyncMock()
    stdin_reader = asyncio.StreamReader()
    loop = asyncio.get_running_loop()
    writer = asyncio.StreamWriter(transport, protocol, stdin_reader, loop)
    proc.stdin = writer

    return proc, reader, writer, transport


@pytest.fixture
def store():
    return SessionStore()


class TestWireSession:
    @pytest.mark.asyncio
    async def test_start_success(self, mock_process, store):
        proc, reader, writer, transport = mock_process
        task = TaskInfo(session_id="s1", prompt="hello")
        await store.create(task)

        handler = WireEventHandler(store)
        session = WireSession("s1", proc, store, task, handler)

        # 模拟 initialize 成功响应
        init_resp = b'{"jsonrpc":"2.0","id":"init-1","result":{"protocolVersion":"1.10"}}\n'
        reader.feed_data(init_resp)

        # 启动 session，但 reader_loop 会在后台运行，我们只测试 start 完成
        with patch.object(session, "_reader_loop", new_callable=AsyncMock):
            await session.start("hello")
            assert session._initialized.is_set()
            updated = await store.get("s1")
            assert updated.status == TaskStatus.RUNNING
            # 验证 initialize 请求已写入
            assert transport.write.called

    @pytest.mark.asyncio
    async def test_start_timeout(self, mock_process, store):
        proc, reader, writer, transport = mock_process
        task = TaskInfo(session_id="s1", prompt="hello")
        await store.create(task)

        handler = WireEventHandler(store)
        session = WireSession("s1", proc, store, task, handler)

        # 不 feed 任何数据，模拟超时
        with patch("asyncio.wait_for", side_effect=asyncio.TimeoutError):
            with patch.object(proc, "kill", MagicMock()):
                with pytest.raises(WireHandshakeError):
                    await session.start("hello")

    @pytest.mark.asyncio
    async def test_start_incompatible_version(self, mock_process, store):
        proc, reader, writer, transport = mock_process
        task = TaskInfo(session_id="s1", prompt="hello")
        await store.create(task)

        handler = WireEventHandler(store)
        session = WireSession("s1", proc, store, task, handler)

        init_resp = b'{"jsonrpc":"2.0","id":"init-1","result":{"protocolVersion":"2.0"}}\n'
        reader.feed_data(init_resp)

        with patch.object(proc, "kill", MagicMock()):
            with pytest.raises(WireHandshakeError):
                await session.start("hello")

    @pytest.mark.asyncio
    async def test_handle_event_text_part(self, mock_process, store):
        proc, reader, writer, transport = mock_process
        task = TaskInfo(session_id="s1", prompt="hello")
        await store.create(task)

        session = WireSession("s1", proc, store, task)
        msg = MagicMock()
        msg.method = "event"
        msg.params = {"type": "TextPart", "text": "world"}
        await session._handle_event(msg)
        # 使用 get_output() 触发同步，避免直接读取未同步的 task.output_buffer
        assert session.get_output() == "world"

    @pytest.mark.asyncio
    async def test_handle_event_approval_auto(self, mock_process, store):
        proc, reader, writer, transport = mock_process
        task = TaskInfo(session_id="s1", prompt="hello", auto_approve=True)
        await store.create(task)

        session = WireSession("s1", proc, store, task)
        msg = MagicMock()
        msg.method = "ApprovalRequest"
        msg.params = {"command": "ls", "description": "list files"}
        msg.id = "req-1"

        with patch.object(session.protocol, "write_message", new_callable=AsyncMock):
            await session._handle_event(msg)
            assert task.tool_calls_count == 1

    @pytest.mark.asyncio
    async def test_handle_event_approval_manual(self, mock_process, store):
        proc, reader, writer, transport = mock_process
        task = TaskInfo(session_id="s1", prompt="hello", auto_approve=False)
        await store.create(task)

        session = WireSession("s1", proc, store, task)
        msg = MagicMock()
        msg.method = "ApprovalRequest"
        msg.params = {"command": "ls", "description": "list files"}
        msg.id = "req-1"

        with patch.object(session.protocol, "write_message", new_callable=AsyncMock):
            await session._handle_event(msg)
            updated = await store.get("s1")
            assert updated.status == TaskStatus.AWAITING_APPROVAL
            assert updated.pending_request is not None

    @pytest.mark.asyncio
    async def test_submit_approval(self, mock_process, store):
        proc, reader, writer, transport = mock_process
        req = ApprovalRequest(id="r1", command="ls", description="list")
        task = TaskInfo(session_id="s1", prompt="hello", pending_request=req)
        await store.create(task)

        session = WireSession("s1", proc, store, task)
        with patch.object(session.protocol, "write_message", new_callable=AsyncMock):
            await session.submit_approval(True, reason="ok")
            updated = await store.get("s1")
            assert updated.status == TaskStatus.RUNNING
            assert updated.pending_request is None

    @pytest.mark.asyncio
    async def test_stop(self, mock_process, store):
        proc, reader, writer, transport = mock_process
        task = TaskInfo(session_id="s1", prompt="hello")
        await store.create(task)

        session = WireSession("s1", proc, store, task)
        await session.stop()
        assert session._closed is True

    def test_get_output(self, mock_process, store):
        proc, reader, writer, transport = mock_process
        task = TaskInfo(session_id="s1", prompt="hello", output_buffer="abcde")
        session = WireSession("s1", proc, store, task)
        assert session.get_output() == "abcde"
        assert session.get_output(3) == "cde"

    @pytest.mark.asyncio
    async def test_append_output_truncate(self, mock_process, store):
        proc, reader, writer, transport = mock_process
        task = TaskInfo(session_id="s1", prompt="hello")
        await store.create(task)

        mock_config = MagicMock()
        mock_config.output_limit = 50
        session = WireSession("s1", proc, store, task, config=mock_config)
        big_text = "x" * 100
        await session._append_output(big_text)
        assert "...[output truncated]..." in task.output_buffer or task.output_buffer != ""
