# tests/test_api.py
# API 层单元测试（使用 FastAPI TestClient）

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from main import create_app
from config import BridgeConfig
from models import TaskStatus, TaskInfo, ApprovalRequest
from storage import SessionStore
from process import ProcessManager
from wire import WireEventHandler
from services import TaskService, ApprovalService
from api import task as task_api
from api import control as control_api
from api import monitor as monitor_api


@pytest.fixture
def app():
    """创建测试用 FastAPI 应用，注入 mock 依赖"""
    cfg = BridgeConfig(
        host="127.0.0.1",
        port=8742,
        log_dir="/tmp/test_kimi_logs",
    )
    app = create_app(cfg)
    return app


@pytest.fixture
def client(app):
    return TestClient(app)


class TestTaskApi:
    def test_create_task(self, client):
        with patch("services.TaskService.create_task", new_callable=AsyncMock) as mock:
            mock.return_value = MagicMock(
                session_id="s1", status=TaskStatus.STARTED, pid=123
            )
            resp = client.post("/task", json={"prompt": "hello"})
            assert resp.status_code == 200
            data = resp.json()
            assert data["session_id"] == "s1"

    def test_create_task_missing_prompt(self, client):
        """TC-004: 缺少必填参数 prompt"""
        resp = client.post("/task", json={})
        assert resp.status_code == 400
        data = resp.json()
        assert "error" in data

    def test_create_task_conflict(self, client):
        from common.exceptions import SessionConflictError
        with patch("services.TaskService.create_task", new_callable=AsyncMock) as mock:
            mock.side_effect = SessionConflictError("session already running")
            resp = client.post("/task", json={"prompt": "hello"})
            assert resp.status_code == 409

    def test_create_task_max_concurrent(self, client):
        from common.exceptions import MaxConcurrentError
        with patch("services.TaskService.create_task", new_callable=AsyncMock) as mock:
            mock.side_effect = MaxConcurrentError("max")
            resp = client.post("/task", json={"prompt": "hello"})
            assert resp.status_code == 429

    def test_get_task(self, client):
        with patch("services.TaskService.get_task", new_callable=AsyncMock) as mock:
            mock.return_value = MagicMock(
                session_id="s1",
                status=TaskStatus.RUNNING,
                cpu_percent=5.0,
                memory_mb=10.0,
                elapsed_sec=1.0,
                output="out",
                tool_calls_count=0,
                pending_request=None,
                model_dump=lambda **kw: {
                    "session_id": "s1",
                    "status": "running",
                    "cpu_percent": 5.0,
                    "memory_mb": 10.0,
                    "elapsed_sec": 1.0,
                    "output": "out",
                    "tool_calls_count": 0,
                    "pending_request": None,
                },
            )
            resp = client.get("/task/s1")
            assert resp.status_code == 200
            data = resp.json()
            assert data["session_id"] == "s1"

    def test_get_task_not_found(self, client):
        from common.exceptions import SessionNotFoundError
        with patch("services.TaskService.get_task", new_callable=AsyncMock) as mock:
            mock.side_effect = SessionNotFoundError("not found")
            resp = client.get("/task/s1")
            assert resp.status_code == 404

    def test_get_logs(self, client):
        with patch("services.TaskService.get_logs", new_callable=AsyncMock) as mock:
            mock.return_value = MagicMock(lines=["a", "b"], total=2)
            resp = client.get("/task/s1/logs?tail=2")
            assert resp.status_code == 200
            data = resp.json()
            assert data["total"] == 2

    def test_get_logs_not_found(self, client):
        """TC-014: 查询不存在 session 的日志返回 404"""
        from common.exceptions import SessionNotFoundError
        with patch("services.TaskService.get_logs", new_callable=AsyncMock) as mock:
            mock.side_effect = SessionNotFoundError("not found")
            resp = client.get("/task/not-exist/logs")
            assert resp.status_code == 404

    def test_list_tasks(self, client):
        with patch("services.TaskService.list_tasks", new_callable=AsyncMock) as mock:
            mock.return_value = MagicMock(tasks=[], count=0)
            resp = client.get("/tasks")
            assert resp.status_code == 200


class TestControlApi:
    def test_stop_task(self, client):
        with patch("services.TaskService.stop_task", new_callable=AsyncMock) as mock:
            mock.return_value = MagicMock(
                session_id="s1",
                status=TaskStatus.STOPPED,
                cpu_percent=0.0,
                memory_mb=0.0,
                elapsed_sec=0.0,
                output="",
                tool_calls_count=0,
                pending_request=None,
                model_dump=lambda **kw: {
                    "session_id": "s1",
                    "status": "stopped",
                    "cpu_percent": 0.0,
                    "memory_mb": 0.0,
                    "elapsed_sec": 0.0,
                    "output": "",
                    "tool_calls_count": 0,
                    "pending_request": None,
                },
            )
            resp = client.post("/task/s1/stop")
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "stopped"

    def test_stop_task_not_found(self, client):
        """TC-017: 停止不存在的 session 返回 404"""
        from common.exceptions import SessionNotFoundError
        with patch("services.TaskService.stop_task", new_callable=AsyncMock) as mock:
            mock.side_effect = SessionNotFoundError("not found")
            resp = client.post("/task/not-exist/stop")
            assert resp.status_code == 404

    def test_approve(self, client):
        with patch(
            "services.ApprovalService.submit_manual_approval", new_callable=AsyncMock
        ) as mock:
            mock.return_value = MagicMock(approved=True, status="continued")
            resp = client.post("/task/s1/approve", json={"approved": True, "reason": "ok"})
            assert resp.status_code == 200
            data = resp.json()
            assert data["approved"] is True

    def test_approve_reject(self, client):
        """TC-024: 拒绝挂起的工具调用请求"""
        with patch(
            "services.ApprovalService.submit_manual_approval", new_callable=AsyncMock
        ) as mock:
            mock.return_value = MagicMock(approved=False, status="continued")
            resp = client.post("/task/s1/approve", json={"approved": False, "reason": "风险过高"})
            assert resp.status_code == 200
            data = resp.json()
            assert data["approved"] is False

    def test_approve_no_pending(self, client):
        from common.exceptions import NoPendingApprovalError
        with patch(
            "services.ApprovalService.submit_manual_approval", new_callable=AsyncMock
        ) as mock:
            mock.side_effect = NoPendingApprovalError("none")
            resp = client.post("/task/s1/approve", json={"approved": True})
            assert resp.status_code == 400

    def test_approve_not_found(self, client):
        """TC-025: 对不存在 session 提交审批返回 404"""
        from common.exceptions import SessionNotFoundError
        with patch(
            "services.ApprovalService.submit_manual_approval", new_callable=AsyncMock
        ) as mock:
            mock.side_effect = SessionNotFoundError("not found")
            resp = client.post("/task/not-exist/approve", json={"approved": True})
            assert resp.status_code == 404


class TestMonitorApi:
    def test_health(self, client):
        with patch("process.Watchdog.sample_self", return_value=MagicMock(cpu_percent=1.0, memory_mb=50.0)):
            resp = client.get("/health")
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "ok"
            assert "uptime_sec" in data

    def test_metrics(self, client):
        resp = client.get("/metrics")
        assert resp.status_code == 200
        assert "kimi_tasks_total" in resp.text
