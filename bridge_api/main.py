#!/usr/bin/env python3
"""
bridge-api: Python Orchestrator for kimi-bridge v2.0
"""

import asyncio
import logging
from contextlib import asynccontextmanager

import grpc
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

import os
import sys

# 让直接 python bridge-api/main.py 也能找到 generated 模块
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(SCRIPT_DIR, "core_client", "generated"))
sys.path.insert(0, os.path.dirname(SCRIPT_DIR))

from bridge_api.config import BridgeApiConfig
from bridge_api.core_client.client import BridgeCoreClient
from bridge_api.services.task_service import TaskService
from bridge_api.services.approval_service import ApprovalService
from bridge_api.services.event_processor import EventProcessor
from bridge_api.storage.session_store import SessionStore
from bridge_api.events.publisher import EventPublisher
from bridge_api.api import task, control, monitor

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


def create_app(config: BridgeApiConfig = None) -> FastAPI:
    if config is None:
        config = BridgeApiConfig()

    store = SessionStore(persist_path=config.persist_path)
    core_client = BridgeCoreClient(config.core_addr)
    event_publisher = EventPublisher(config.redis_url) if config.redis_url else None

    task_service = TaskService(
        store=store,
        core_client=core_client,
        max_concurrent_tasks=config.max_concurrent_tasks,
    )
    approval_service = ApprovalService(store=store, core_client=core_client)
    event_processor = EventProcessor(
        core_client=core_client,
        store=store,
        publisher=event_publisher,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await store.load()
        event_task = asyncio.create_task(event_processor.start())
        logger.info("bridge-api started, core_addr=%s", config.core_addr)
        yield
        event_task.cancel()
        try:
            await event_task
        except asyncio.CancelledError:
            pass
        await store.persist()
        logger.info("bridge-api shutting down")

    app = FastAPI(title="kimi-bridge-api", version="2.0.0", lifespan=lifespan)

    app.state.config = config
    app.state.store = store
    app.state.core_client = core_client
    app.state.task_service = task_service
    app.state.approval_service = approval_service
    app.state.event_publisher = event_publisher

    @app.exception_handler(Exception)
    async def generic_exception_handler(request: Request, exc: Exception):
        logger.exception("Unhandled exception: %s", exc)
        return JSONResponse(
            status_code=500,
            content={"error": "internal_error", "message": str(exc)},
        )

    app.include_router(task.router, tags=["task"])
    app.include_router(control.router, tags=["control"])
    app.include_router(monitor.router, tags=["monitor"])

    return app


if __name__ == "__main__":
    import uvicorn

    config = BridgeApiConfig()
    app = create_app(config)
    uvicorn.run(app, host=config.host, port=config.port)
