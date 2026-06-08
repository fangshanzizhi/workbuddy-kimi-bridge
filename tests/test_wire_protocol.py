# tests/test_wire_protocol.py
# WireProtocol 单元测试

import asyncio
from io import BytesIO
from unittest.mock import MagicMock, AsyncMock, patch

import pytest

from wire import WireProtocol
from models import JsonRpcMessage
from common.exceptions import WireParseError


class TestWireProtocol:
    def test_encode_request(self):
        line = WireProtocol.encode_request("initialize", {"v": "1.0"}, "1")
        assert '"jsonrpc":' in line
        assert '"method":' in line
        assert line.endswith("\n")

    def test_encode_response(self):
        line = WireProtocol.encode_response({"ok": True}, "1")
        assert '"result":' in line

    def test_encode_error(self):
        line = WireProtocol.encode_error(-32600, "Invalid Request", "1")
        assert '"error":' in line

    def test_decode_line(self):
        line = '{"jsonrpc":"2.0","id":"1","result":{}}'
        msg = WireProtocol.decode_line(line)
        assert msg.id == "1"
        assert msg.result == {}

    def test_decode_line_with_nul(self):
        line = '{"jsonrpc":"2.0","id":"1","result":{}}\x00'
        msg = WireProtocol.decode_line(line)
        assert msg.id == "1"

    def test_decode_line_empty(self):
        with pytest.raises(WireParseError):
            WireProtocol.decode_line("   ")

    def test_decode_line_invalid_json(self):
        with pytest.raises(WireParseError):
            WireProtocol.decode_line("not json")

    @pytest.mark.asyncio
    async def test_read_message(self):
        line = b'{"jsonrpc":"2.0","id":"1","result":{}}\n'
        reader = asyncio.StreamReader()
        reader.feed_data(line)
        reader.feed_eof()
        msg = await WireProtocol.read_message(reader)
        assert msg.id == "1"

    @pytest.mark.asyncio
    async def test_read_message_eof(self):
        reader = asyncio.StreamReader()
        reader.feed_eof()
        with pytest.raises(WireParseError):
            await WireProtocol.read_message(reader)

    @pytest.mark.asyncio
    async def test_write_message(self):
        loop = asyncio.get_event_loop()
        reader = asyncio.StreamReader()
        transport = MagicMock()
        protocol = asyncio.Protocol()
        writer = asyncio.StreamWriter(transport, protocol, reader, loop)

        with patch.object(writer, "drain", new_callable=AsyncMock):
            await WireProtocol.write_message(writer, "hello\n")
            assert transport.write.called
