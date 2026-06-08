from fastapi import APIRouter, Request, Response

from bridge_api.models.schemas import HealthResponse

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
async def health_endpoint(request: Request) -> HealthResponse:
    store = request.app.state.store
    tasks = await store.list_all()
    active = sum(
        1
        for t in tasks
        if t.status in ("started", "running", "awaiting_approval")
    )

    return HealthResponse(
        status="ok",
        cpu_percent=0.0,
        memory_percent=0.0,
        kimi_processes=active,
        uptime_sec=0.0,
    )


@router.get("/metrics")
async def metrics_endpoint(request: Request) -> Response:
    store = request.app.state.store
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
        "kimi_bridge_uptime_seconds 0",
    ]
    return Response(content="\n".join(lines) + "\n", media_type="text/plain")
