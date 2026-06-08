# wire/protocol.py
# JSON-RPC 2.0 编解码、行缓冲读写、非法字符过滤

import asyncio
import json
import logging
from typing import Any, Optional

from models import JsonRpcMessage
from common.exceptions import WireParseError

logger = logging.getLogger(__name__)


class WireProtocol:
    """
    JSON-RPC 2.0 协议编解码器。
    """

    @staticmethod
    def encode_request(method: str, params: dict, msg_id: str) -> str:
        """生成 JSON-RPC Request 单行"""
        payload = {
            "jsonrpc": "2.0",
            "id": msg_id,
            "method": method,
            "params": params,
        }
        return json.dumps(payload, ensure_ascii=False) + "\n"

    @staticmethod
    def encode_response(result: Any, msg_id: str) -> str:
        """生成 JSON-RPC Response 单行"""
        payload = {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": result,
        }
        return json.dumps(payload, ensure_ascii=False) + "\n"

    @staticmethod
    def encode_error(code: int, message: str, msg_id: str) -> str:
        """生成 JSON-RPC Error 单行"""
        payload = {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": code, "message": message},
        }
        return json.dumps(payload, ensure_ascii=False) + "\n"

    @staticmethod
    def decode_line(line: str) -> JsonRpcMessage:
        """
        解析单行 JSON-RPC 消息。
        非法字符忽略；解析失败抛 WireParseError。
        """
        # 过滤非法字符：先通过 utf-8 重新编码丢弃无效字节，再去掉 NUL
        cleaned = line.encode("utf-8", "ignore").decode("utf-8")
        cleaned = cleaned.replace("\0", "")
        if not cleaned.strip():
            raise WireParseError("empty line")
        try:
            obj = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise WireParseError(f"json decode error: {exc}") from exc

        return JsonRpcMessage(
            jsonrpc=obj.get("jsonrpc", "2.0"),
            id=obj.get("id"),
            method=obj.get("method"),
            params=obj.get("params"),
            result=obj.get("result"),
            error=obj.get("error"),
        )

    @staticmethod
    async def read_message(
        reader: asyncio.StreamReader, read_timeout: Optional[float] = None
    ) -> JsonRpcMessage:
        """读取一行并 decode，支持单次读取超时保护。"""
        try:
            if read_timeout is not None and read_timeout > 0:
                raw = await asyncio.wait_for(reader.readline(), timeout=read_timeout)
            else:
                raw = await reader.readline()
        except asyncio.TimeoutError as exc:
            raise WireParseError(f"read line timeout after {read_timeout}s") from exc
        except Exception as exc:
            raise WireParseError(f"read line error: {exc}") from exc
        if not raw:
            raise WireParseError("eof reached")
        line = raw.decode("utf-8", errors="ignore")
        return WireProtocol.decode_line(line)

    @staticmethod
    async def write_message(writer: asyncio.StreamWriter, message: str) -> None:
        """写入一行并 flush"""
        try:
            data = message.encode("utf-8")
            writer.write(data)
            await writer.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise WireParseError(f"write message error: {exc}") from exc
