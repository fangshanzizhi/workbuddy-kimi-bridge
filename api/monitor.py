# api/monitor.py
# 监控接口：/health, /metrics

import logging

from fastapi import APIRouter, Response, Request

from models import HealthResponse

logger = logging.getLogger(__name__)
router = APIRouter()


def _get_store(request: Request):
    store = request.app.state.store
    if store is None:
        raise RuntimeError("Store not initialized")
    return store


def _get_watchdog(request: Request):
    wd = request.app.state.watchdog
    if wd is None:
        raise RuntimeError("Watchdog not initialized")
    return wd


@router.get("/health", response_model=HealthResponse)
async def health_endpoint(request: Request) -> HealthResponse:
    """健康检查"""
    store = _get_store(request)
    wd = _get_watchdog(request)

    sample = wd.sample_self()
    tasks = await store.list_all()
    active_processes = sum(1 for t in tasks if t.pid is not None)

    return HealthResponse(
        status="ok",
        cpu_percent=sample.cpu_percent,
        memory_percent=sample.memory_percent,
        kimi_processes=active_processes,
        uptime_sec=wd.uptime_sec,
    )


@router.get("/metrics")
async def metrics_endpoint(request: Request) -> Response:
    """Prometheus 文本格式指标（可选）"""
    store = _get_store(request)
    wd = _get_watchdog(request)

    tasks = await store.list_all()
    total = len(tasks)
    active = sum(
        1
        for t in tasks
        if t.status in ("started", "running", "awaiting_approval")
    )

    lines = [
        "# HELP kimi_tasks_total Total number of tasks",
        "# TYPE kimi_tasks_total gauge",
        f'kimi_tasks_total{{status="all"}} {total}',
        f'kimi_tasks_total{{status="active"}} {active}',
        "# HELP kimi_bridge_uptime_seconds Bridge uptime in seconds",
        "# TYPE kimi_bridge_uptime_seconds gauge",
        f"kimi_bridge_uptime_seconds {wd.uptime_sec}",
    ]
    return Response(content="\n".join(lines) + "\n", media_type="text/plain")
