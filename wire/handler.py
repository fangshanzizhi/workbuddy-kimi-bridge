# wire/handler.py
# 事件分发与审批逻辑：将 Wire 事件桥接到业务逻辑

import logging
from typing import Optional

from models import ApprovalRequest
from storage import SessionStore

logger = logging.getLogger(__name__)


class WireEventHandler:
    """
    Wire 事件扩展点（可选）。

    当前版本仅作日志记录，业务逻辑由 WireSession 与 ApprovalService 直接处理。
    后续如需在协议层外接自定义处理器（如指标上报、Webhook 通知），可在此扩展。
    """

    def __init__(self, store: SessionStore):
        self._store = store

    async def on_text_part(self, session_id: str, text: str) -> None:
        """TextPart 事件钩子（业务逻辑由 WireSession._append_output 处理）"""
        logger.debug(f"Session {session_id} text part ({len(text)} chars)")

    async def on_status_update(self, session_id: str, status: dict) -> None:
        """StatusUpdate 事件钩子"""
        logger.debug(f"Session {session_id} status update: {status}")

    async def on_approval_request(self, session_id: str, req: ApprovalRequest) -> None:
        """ApprovalRequest 事件钩子（业务逻辑由 WireSession._handle_approval_request 处理）"""
        logger.debug(f"Session {session_id} approval request: {req.id}")

    async def on_unknown_event(self, session_id: str, event: dict) -> None:
        """未知事件类型钩子（ACP 协议兼容扩展点）"""
        event_type = event.get("type", "unknown")
        logger.debug(f"Session {session_id} unknown event type: {event_type}")

    async def on_process_exit(
        self, session_id: str, returncode: int, stderr: str
    ) -> None:
        """进程退出事件钩子"""
        logger.info(f"Session {session_id} process exited with code {returncode}")
