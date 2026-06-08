# api/control.py
# 控制接口：/task/{sid}/stop, /task/{sid}/approve

import logging
from typing import Optional

from fastapi import APIRouter, Request

from models import TaskStatusResponse, ApproveRequest, ApproveResponse
from common.exceptions import SessionNotFoundError, NoPendingApprovalError

logger = logging.getLogger(__name__)
router = APIRouter()


def _get_task_service(request: Request):
    svc = request.app.state.task_service
    if svc is None:
        raise RuntimeError("TaskService not initialized")
    return svc


def _get_approval_service(request: Request):
    svc = request.app.state.approval_service
    if svc is None:
        raise RuntimeError("ApprovalService not initialized")
    return svc


@router.post("/task/{session_id}/stop", response_model=TaskStatusResponse)
async def stop_task_endpoint(session_id: str, request: Request) -> TaskStatusResponse:
    """停止任务"""
    return await _get_task_service(request).stop_task(session_id)


@router.post("/task/{session_id}/approve", response_model=ApproveResponse)
async def approve_endpoint(session_id: str, req: ApproveRequest, request: Request) -> ApproveResponse:
    """审批工具调用"""
    return await _get_approval_service(request).submit_manual_approval(
        session_id=session_id, approved=req.approved, reason=req.reason
    )
