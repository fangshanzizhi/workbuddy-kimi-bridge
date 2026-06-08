# wire/session.py
# Wire 单会话状态机：维护与 kimi-cli 的完整对话生命周期

import asyncio
import logging
import time
from typing import Optional

from models import (
    TaskInfo,
    TaskStatus,
    JsonRpcMessage,
    ApprovalRequest,
)
from storage import SessionStore
from wire.protocol import WireProtocol
from common.exceptions import WireHandshakeError

logger = logging.getLogger(__name__)


class WireSession:
    """
    单 session 的状态机，管理 initialize → prompt → event 流。
    """

    def __init__(
        self,
        session_id: str,
        process: asyncio.subprocess.Process,
        store: SessionStore,
        task_info: TaskInfo,
        handler: Optional["WireEventHandler"] = None,
        config: Optional["BridgeConfig"] = None,
        process_manager: Optional["ProcessManager"] = None,
    ):
        self.session_id = session_id
        self.process = process
        self.reader = process.stdout
        self.writer = process.stdin
        self.store = store
        self.task_info = task_info
        self.handler = handler
        self.config = config
        self.process_manager = process_manager
        self.protocol = WireProtocol()
        self._reader_task: Optional[asyncio.Task] = None
        self._initialized = asyncio.Event()
        self._approval_event = asyncio.Event()
        self._closed = False
        self._output_lock = asyncio.Lock()
        self._approval_lock = asyncio.Lock()
        self._output_bytes = bytearray(task_info.output_buffer.encode("utf-8"))
        self._output_dirty = True

    def _sync_output_buffer(self) -> None:
        """将 _output_bytes 同步到 task_info.output_buffer"""
        if self._output_dirty:
            self.task_info.output_buffer = self._output_bytes.decode("utf-8", errors="ignore")
            self._output_dirty = False

    async def start(self, prompt: str) -> None:
        """
        发送 initialize → 等待 result → 发送 prompt。
        启动后台 reader_loop。
        """
        if self.writer is None or self.reader is None:
            raise WireHandshakeError("subprocess pipes are not available")

        # 1. 发送 initialize（协议版本从配置读取，支持运行时演进）
        wire_version = self.config.wire_version if self.config is not None else "1.10"
        init_msg = self.protocol.encode_request(
            method="initialize",
            params={"protocolVersion": wire_version, "clientInfo": {"name": "kimi-bridge"}},
            msg_id="init-1",
        )
        await self.protocol.write_message(self.writer, init_msg)

        # 2. 等待 initialize result（带 10 秒超时）
        try:
            resp = await asyncio.wait_for(
                self.protocol.read_message(self.reader), timeout=10
            )
        except asyncio.TimeoutError as exc:
            await self._abort()
            raise WireHandshakeError("initialize handshake timeout") from exc

        if resp.error is not None:
            await self._abort()
            raise WireHandshakeError(f"initialize error: {resp.error}")

        # 协议版本校验：协商制，服务端返回的版本需与请求的主版本一致
        if resp.result and isinstance(resp.result, dict):
            version = resp.result.get("protocolVersion", "")
            req_major = str(wire_version).split(".")[0]
            resp_major = str(version).split(".")[0] if version else ""
            if resp_major and resp_major != req_major:
                await self._abort()
                raise WireHandshakeError(
                    f"incompatible protocol version: requested {wire_version}, got {version}"
                )

        self._initialized.set()
        await self.store.update(self.session_id, status=TaskStatus.RUNNING)

        # 3. 发送 prompt
        prompt_msg = self.protocol.encode_request(
            method="prompt",
            params={"content": prompt},
            msg_id="prompt-1",
        )
        await self.protocol.write_message(self.writer, prompt_msg)

        # 记录实际运行开始时间
        self.task_info.started_at = time.time()
        await self.store.update(self.session_id, started_at=self.task_info.started_at)

        # 4. 启动后台 reader_loop
        self._reader_task = asyncio.create_task(self._reader_loop())
        logger.info(f"WireSession {self.session_id} started")

    async def _reader_loop(self) -> None:
        """后台协程：持续读取 stdout，分发事件"""
        while not self._closed:
            try:
                msg = await self.protocol.read_message(self.reader)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if isinstance(exc, (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError)):
                    logger.debug(f"Session {self.session_id} connection closed: {exc}")
                else:
                    logger.error(f"Session {self.session_id} read error: {exc}")
                break
            try:
                await self._handle_event(msg)
            except Exception as exc:
                logger.error(f"Session {self.session_id} handle event error: {exc}")

        # reader 退出，检查进程状态
        returncode = self.process.returncode
        if returncode is None:
            try:
                returncode = await asyncio.wait_for(self.process.wait(), timeout=5)
            except asyncio.TimeoutError:
                returncode = -1

        # 统一由 WireSession 读取 stderr，避免与 watchdog 竞态
        stderr = ""
        if self.process.stderr is not None:
            try:
                stderr = (await self.process.stderr.read()).decode("utf-8", errors="ignore")
            except Exception:
                pass

        # 同步输出 buffer，确保 store 中保留完整输出
        self._sync_output_buffer()

        final_status = TaskStatus.FINISHED if returncode == 0 else TaskStatus.ERROR
        try:
            await self.store.update(
                self.session_id,
                status=final_status,
                returncode=returncode,
                stderr=stderr,
                output_buffer=self.task_info.output_buffer,
                output_truncated=self.task_info.output_truncated,
            )
        except Exception as exc:
            logger.error(f"update final status failed: {exc}")

        if self.handler:
            await self.handler.on_process_exit(self.session_id, returncode, stderr)

        logger.info(f"WireSession {self.session_id} reader_loop ended, rc={returncode}")

    async def _handle_event(self, msg: JsonRpcMessage) -> None:
        """处理 event / request 类型消息（兼容 Wire / ACP 协议）"""
        if msg.method is not None:
            # 这是一个 request（如 ApprovalRequest）
            if msg.method == "ApprovalRequest" and msg.params:
                await self._handle_approval_request(msg.params, msg.id)
            elif msg.method == "event" and msg.params:
                event_type = msg.params.get("type")
                if event_type == "TextPart":
                    text = msg.params.get("text", "")
                    await self._append_output(text)
                elif event_type == "StatusUpdate":
                    if self.handler:
                        await self.handler.on_status_update(self.session_id, msg.params)
                else:
                    # ACP 或其他协议的未知事件类型，转发给 handler 的 on_unknown_event
                    if self.handler:
                        await self.handler.on_unknown_event(self.session_id, msg.params)
                    else:
                        logger.debug(f"Unknown event type {event_type} for session {self.session_id}")
        elif msg.result is not None or msg.error is not None:
            # 响应消息，目前仅用于 initialize / prompt 响应
            logger.debug(f"Received response id={msg.id}")
        else:
            logger.debug(f"Unknown message structure: {msg.model_dump()}")

    async def _handle_approval_request(self, params: dict, req_id: Optional[str]) -> None:
        """处理 ApprovalRequest：根据 auto_approve 自动回写或挂起"""
        req = ApprovalRequest(
            id=req_id or f"req-{self.task_info.tool_calls_count}",
            command=params.get("command", ""),
            description=params.get("description", ""),
        )
        self.task_info.tool_calls_count += 1
        await self.store.update(
            self.session_id,
            tool_calls_count=self.task_info.tool_calls_count,
        )

        if self.task_info.auto_approve:
            # 自动批准
            result = self.protocol.encode_response(result={"approved": True}, msg_id=req.id)
            await self.protocol.write_message(self.writer, result)
            logger.info(f"Auto-approved request {req.id} for session {self.session_id}")
            if self.handler:
                await self.handler.on_approval_request(self.session_id, req)
        else:
            # 挂起等待人工审批
            self._approval_event.clear()
            await self.store.update(
                self.session_id,
                status=TaskStatus.AWAITING_APPROVAL,
                pending_request=req,
            )
            if self.handler:
                await self.handler.on_approval_request(self.session_id, req)
            logger.info(f"Pending approval request {req.id} for session {self.session_id}")

    async def submit_approval(self, approved: bool, reason: Optional[str] = None) -> None:
        """外部调用：回写审批结果"""
        async with self._approval_lock:
            pending = self.task_info.pending_request
            if pending is None:
                logger.warning(f"No pending approval for session {self.session_id}")
                return
            result = self.protocol.encode_response(
                result={"approved": approved, "reason": reason or ""},
                msg_id=pending.id,
            )
            try:
                await self.protocol.write_message(self.writer, result)
            except (BrokenPipeError, ConnectionResetError) as exc:
                logger.error(f"Broken pipe when writing approval: {exc}")
                return

            await self.store.update(
                self.session_id,
                status=TaskStatus.RUNNING,
                pending_request=None,
            )
            self._approval_event.set()
            logger.info(f"Approval {approved} submitted for session {self.session_id}")

    async def stop(self) -> None:
        """终止 reader_loop，关闭 writer"""
        self._closed = True
        if self._reader_task is not None and not self._reader_task.done():
            self._reader_task.cancel()
            try:
                await self._reader_task
            except asyncio.CancelledError:
                pass
        # 在清理前同步输出 buffer，确保 store 中数据完整
        self._sync_output_buffer()
        if self.writer is not None:
            self.writer.close()
            try:
                await self.writer.wait_closed()
            except Exception:
                pass
        logger.info(f"WireSession {self.session_id} stopped")

    def get_output(self, tail_chars: Optional[int] = None) -> str:
        """获取输出缓冲；支持 tail 截断"""
        self._sync_output_buffer()
        buf = self.task_info.output_buffer
        if tail_chars is not None and tail_chars > 0:
            return buf[-tail_chars:]
        return buf

    async def _append_output(self, text: str) -> None:
        """追加输出并进行截断控制（存储原始输出，不在此处脱敏）

        使用 bytearray 累积字节，仅在截断或外部查询时才全量 decode，
        避免高频小事件追加时的 O(n²) 编码开销。
        """
        max_limit = self.config.output_limit if self.config is not None else 10485760
        truncated_marker = b"\n...[output truncated]\n"

        async with self._output_lock:
            text_bytes = text.encode("utf-8")
            self._output_bytes.extend(text_bytes)
            self._output_dirty = True

            if len(self._output_bytes) > max_limit:
                keep_len = max_limit - len(truncated_marker)
                if keep_len < 0:
                    keep_len = 0
                self._output_bytes = truncated_marker + self._output_bytes[-keep_len:]
                self.task_info.output_truncated = True
                # 截断时立即同步，避免后续重复截断计算
                self._sync_output_buffer()
                await self.store.update(
                    self.session_id,
                    output_buffer=self.task_info.output_buffer,
                    output_truncated=True,
                )
            # 未超限时不再全量 decode/store.update，消除 O(n²)

    async def _abort(self) -> None:
        """握手失败时清理子进程"""
        try:
            self.process.kill()
            await asyncio.wait_for(self.process.wait(), timeout=5)
        except Exception:
            pass
        if self.process_manager is not None and self.process.pid is not None:
            self.process_manager.cleanup(self.process.pid)
        self._cleanup()

    def _cleanup(self) -> None:
        """清理资源"""
        self._closed = True
        if self.writer is not None:
            self.writer.close()
        if self.reader is not None:
            try:
                self.reader.feed_eof()
            except Exception:
                pass
