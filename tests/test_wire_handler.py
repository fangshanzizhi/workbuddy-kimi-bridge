# tests/test_wire_handler.py
# WireEventHandler 单元测试

import pytest

from wire import WireEventHandler
from models import ApprovalRequest
from storage import SessionStore


class TestWireEventHandler:
    @pytest.mark.asyncio
    async def test_on_text_part(self):
        store = SessionStore()
        handler = WireEventHandler(store)
        await handler.on_text_part("s1", "hello")
        # 无副作用即可

    @pytest.mark.asyncio
    async def test_on_status_update(self):
        store = SessionStore()
        handler = WireEventHandler(store)
        await handler.on_status_update("s1", {"status": "busy"})

    @pytest.mark.asyncio
    async def test_on_approval_request(self):
        store = SessionStore()
        handler = WireEventHandler(store)
        req = ApprovalRequest(id="r1", command="ls", description="list")
        await handler.on_approval_request("s1", req)

    @pytest.mark.asyncio
    async def test_on_process_exit(self):
        store = SessionStore()
        handler = WireEventHandler(store)
        await handler.on_process_exit("s1", 0, "")
