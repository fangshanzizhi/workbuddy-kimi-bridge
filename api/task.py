# api/task.py
# 任务管理接口：/task, /task/{sid}, /task/{sid}/logs, /tasks

import logging
from typing import Optional

from fastapi import APIRouter, Query, Request

from models import (
    TaskCreateRequest,
    TaskCreateResponse,
    TaskStatusResponse,
    TaskLogsResponse,
    TaskListResponse,
)
from common.exceptions import (
    SessionNotFoundError,
    SessionConflictError,
    MaxConcurrentError,
)

logger = logging.getLogger(__name__)
router = APIRouter()


def _get_task_service(request: Request):
    """从 app.state 获取 TaskService，替代全局变量注入。"""
    svc = request.app.state.task_service
    if svc is None:
        raise RuntimeError("TaskService not initialized")
    return svc


@router.post("/task", response_model=TaskCreateResponse)
async def create_task_endpoint(req: TaskCreateRequest, request: Request) -> TaskCreateResponse:
    """启动任务"""
    return await _get_task_service(request).create_task(req)


@router.get("/task/{session_id}", response_model=TaskStatusResponse)
async def get_task_endpoint(session_id: str, request: Request) -> TaskStatusResponse:
    """查询任务状态"""
    return await _get_task_service(request).get_task(session_id)


@router.get("/task/{session_id}/logs", response_model=TaskLogsResponse)
async def get_logs_endpoint(
    session_id: str, request: Request, tail: int = Query(50, ge=1, le=10000)
) -> TaskLogsResponse:
    """拉取任务日志"""
    return await _get_task_service(request).get_logs(session_id, tail=tail)


@router.get("/tasks", response_model=TaskListResponse)
async def list_tasks_endpoint(request: Request) -> TaskListResponse:
    """列出所有任务"""
    return await _get_task_service(request).list_tasks()
