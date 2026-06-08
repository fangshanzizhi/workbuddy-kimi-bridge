from fastapi import APIRouter, Request

from bridge_api.models.schemas import (
    TaskStatusResponse,
    ApproveRequest,
    ApproveResponse,
)

router = APIRouter()


def _get_task_service(request: Request):
    return request.app.state.task_service


def _get_approval_service(request: Request):
    return request.app.state.approval_service


@router.post("/task/{session_id}/stop", response_model=TaskStatusResponse)
async def stop_task_endpoint(session_id: str, request: Request) -> TaskStatusResponse:
    return await _get_task_service(request).stop_task(session_id)


@router.post("/task/{session_id}/approve", response_model=ApproveResponse)
async def approve_endpoint(session_id: str, req: ApproveRequest, request: Request) -> ApproveResponse:
    return await _get_approval_service(request).submit_manual_approval(
        session_id=session_id, approved=req.approved, reason=req.reason
    )
