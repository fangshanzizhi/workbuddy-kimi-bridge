# services/approval_service.py
# 审批业务逻辑：管理审批状态机

import asyncio
import logging
from typing import Optional

from models import ApprovalRequest, ApproveResponse
from storage import SessionStore
from services import TaskService
from common.exceptions import NoPendingApprovalError, SessionNotFoundError

logger = logging.getLogger(__name__)


class ApprovalService:
    """
    审批状态机服务。
    """

    def __init__(self, store: SessionStore, task_service: TaskService):
        self._store = store
        self._task_service = task_service
        self._locks: dict[str, asyncio.Lock] = {}

    async def submit_manual_approval(
        self, session_id: str, approved: bool, reason: Optional[str] = None
    ) -> ApproveResponse:
        """
        校验 pending_request 存在 → 调用 WireSession.submit_approval → 更新状态为 running。
        """
        task = await self._store.get(session_id)
        if task.pending_request is None:
            raise NoPendingApprovalError("no pending approval request")

        lock = self._locks.setdefault(session_id, asyncio.Lock())
        async with lock:
            # 重新获取 task，确保状态未被其他协程修改
            task = await self._store.get(session_id)
            if task.pending_request is None:
                raise NoPendingApprovalError("no pending approval request")

            wire = self._task_service.get_wire_session(session_id)
            if wire is not None:
                await wire.submit_approval(approved=approved, reason=reason)
                await self._store.update(
                    session_id,
                    status="running",
                    pending_request=None,
                )
            else:
                # WireSession 已丢失，降级为 error 但不杀进程，保留恢复可能
                logger.error(f"WireSession missing for {session_id}, marking error without killing process")
                await self._store.update(
                    session_id,
                    status="error",
                    pending_request=None,
                    error_message="approval failed: WireSession lost",
                )
            # 审批完成后清理锁对象，防止内存泄漏
            self._locks.pop(session_id, None)
        return ApproveResponse(approved=approved, status="continued")

    async def get_pending(self, session_id: str) -> Optional[ApprovalRequest]:
        """获取当前挂起的审批请求"""
        task = await self._store.get(session_id)
        return task.pending_request
