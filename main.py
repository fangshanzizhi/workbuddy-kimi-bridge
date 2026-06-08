# main.py
# FastAPI 应用工厂、生命周期管理、全局异常处理器

import logging
from contextlib import asynccontextmanager

import asyncio
import secrets

from fastapi import FastAPI, Request, Header, HTTPException, status
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError

from config import BridgeConfig
from storage import SessionStore
from process import ProcessManager, Watchdog
from wire import WireEventHandler
from services import TaskService, ApprovalService
from api import task_router, control_router, monitor_router
from api import task as task_api
from api import control as control_api
from api import monitor as monitor_api
from common.exceptions import BridgeException

logger = logging.getLogger(__name__)


def create_app(config: BridgeConfig) -> FastAPI:
    """
    应用工厂：创建 FastAPI 实例并注入依赖。
    """
    config.setup_logging()

    # 初始化各层组件
    store = SessionStore(persist_path=config.log_dir / "sessions.json")
    process_manager = ProcessManager(
        cli_path=config.kimi_cli_path,
        cli_args=config.kimi_cli_args,
        cli_mode=config.cli_mode,
        agent_path=config.kimi_agent_path,
    )
    event_handler = WireEventHandler(store=store)
    task_service = TaskService(
        store=store,
        process_manager=process_manager,
        event_handler=event_handler,
        default_timeout=config.default_timeout,
        max_concurrent_tasks=config.max_concurrent_tasks,
        config=config,
    )
    approval_service = ApprovalService(store=store, task_service=task_service)
    watchdog = Watchdog(
        store=store,
        process_manager=process_manager,
        interval=config.watchdog_interval,
        sigkill_delay=config.sigkill_delay,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # 启动时加载持久化数据
        await store.load()
        await watchdog.start()
        logger.info("kimi-bridge started")
        yield
        # 关闭时按初始化逆序显式释放各组件资源
        for ws in list(task_service._sessions.values()):
            await ws.stop()
        for pid in list(process_manager._procs.keys()):
            await process_manager.terminate(pid)
        await watchdog.stop()
        await store.persist()
        logger.info("kimi-bridge shutting down")

    app = FastAPI(title="kimi-bridge", version="1.0.0", lifespan=lifespan)

    # 生成或复用 API Token（轻量级认证）；None 表示不启用
    app.state.api_token = getattr(config, "api_token", None)
    if app.state.api_token:
        logger.info(f"Bridge API Token: {app.state.api_token[:8]}... (验证 X-Bridge-Token Header)")

    # 将服务实例存储到 app.state，替代全局变量注入
    app.state.task_service = task_service
    app.state.approval_service = approval_service
    app.state.store = store
    app.state.watchdog = watchdog

    # 简单速率限制器：全局 asyncio.Lock + 时间窗口
    app.state._rate_limit_lock = asyncio.Lock()
    app.state._rate_limit_timestamps: list[float] = []
    app.state._rate_limit_max = 10  # 每 10 秒最多 10 个请求
    app.state._rate_limit_window = 10.0

    @app.middleware("http")
    async def auth_and_rate_limit_middleware(request: Request, call_next):
        # 认证校验（排除 /health；未配置 token 时跳过）
        if app.state.api_token is not None and request.url.path not in ("/health", "/"):
            token = request.headers.get("x-bridge-token")
            if token != app.state.api_token:
                return JSONResponse(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    content={"error": "unauthorized", "message": "Invalid or missing X-Bridge-Token"},
                )

        # 速率限制（仅针对 POST /task）
        if request.method == "POST" and request.url.path == "/task":
            now = asyncio.get_event_loop().time()
            async with app.state._rate_limit_lock:
                # 清理过期时间戳
                app.state._rate_limit_timestamps = [
                    ts for ts in app.state._rate_limit_timestamps
                    if now - ts < app.state._rate_limit_window
                ]
                if len(app.state._rate_limit_timestamps) >= app.state._rate_limit_max:
                    return JSONResponse(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        content={"error": "rate_limited", "message": "Too many requests, please slow down"},
                    )
                app.state._rate_limit_timestamps.append(now)

        response = await call_next(request)
        return response

    # 注册全局异常处理器
    @app.exception_handler(BridgeException)
    async def bridge_exception_handler(request: Request, exc: BridgeException):
        return JSONResponse(
            status_code=exc.http_status,
            content={"error": exc.error_code, "message": str(exc)},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ):
        return JSONResponse(
            status_code=400,
            content={"error": "invalid_parameter", "message": exc.errors()},
        )

    @app.exception_handler(Exception)
    async def generic_exception_handler(request: Request, exc: Exception):
        logger.exception("Unhandled exception: %s", exc)
        return JSONResponse(
            status_code=500,
            content={"error": "internal_error", "message": "An internal error occurred"},
        )

    # 依赖已通过 app.state 注入，不再使用全局变量

    # 注册路由
    app.include_router(task_router, tags=["task"])
    app.include_router(control_router, tags=["control"])
    app.include_router(monitor_router, tags=["monitor"])

    return app
