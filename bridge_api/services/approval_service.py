import logging
from typing import Optional

from bridge_api.core_client.client import BridgeCoreClient
from bridge_api.models.schemas import ApproveRequest, ApproveResponse, TaskStatus
from bridge_api.storage.session_store import SessionStore

logger = logging.getLogger(__name__)


class ApprovalService:
    def __init__(self, store: SessionStore, core_client: BridgeCoreClient):
        self._store = store
        self._core = core_client

    async def submit_manual_approval(
        self, session_id: str, approved: bool, reason: Optional[str] = None
    ) -> ApproveResponse:
        task = await self._store.get(session_id)
        if task.pending_request is None:
            raise Exception("no pending approval request")

        request_id = task.pending_request.get("id", "")
        try:
            resp = await self._core.submit_approval(
                session_id=session_id,
                request_id=request_id,
                approved=approved,
                reason=reason or "",
            )
        except Exception as e:
            logger.error("submit approval failed: %s", e)
            raise

        if not resp.success:
            raise Exception(resp.error)

        await self._store.update(
            session_id,
            status=TaskStatus.RUNNING,
            pending_request=None,
        )
        return ApproveResponse(approved=approved, status="continued")
