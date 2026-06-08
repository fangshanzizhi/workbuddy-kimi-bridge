from fastapi import APIRouter, Query, Request

from bridge_api.models.schemas import (
    TaskCreateRequest,
    TaskCreateResponse,
    TaskStatusResponse,
    TaskLogsResponse,
    TaskListResponse,
)

router = APIRouter()


def _get_task_service(request: Request):
    return request.app.state.task_service


@router.post("/task", response_model=TaskCreateResponse)
async def create_task_endpoint(req: TaskCreateRequest, request: Request) -> TaskCreateResponse:
    return await _get_task_service(request).create_task(req)


@router.get("/task/{session_id}", response_model=TaskStatusResponse)
async def get_task_endpoint(session_id: str, request: Request) -> TaskStatusResponse:
    return await _get_task_service(request).get_task(session_id)


@router.get("/task/{session_id}/logs", response_model=TaskLogsResponse)
async def get_logs_endpoint(
    session_id: str, request: Request, tail: int = Query(50, ge=1, le=10000)
) -> TaskLogsResponse:
    return await _get_task_service(request).get_logs(session_id, tail=tail)


@router.get("/tasks", response_model=TaskListResponse)
async def list_tasks_endpoint(request: Request) -> TaskListResponse:
    return await _get_task_service(request).list_tasks()
