# tests/test_models.py
# 数据模型单元测试

import time

import pytest
from models import (
    TaskStatus,
    ApprovalRequest,
    TaskInfo,
    TaskCreateRequest,
    TaskCreateResponse,
    TaskStatusResponse,
    TaskLogsResponse,
    TaskSummary,
    TaskListResponse,
    ApproveRequest,
    ApproveResponse,
    HealthResponse,
    ProcessSample,
    JsonRpcMessage,
)


class TestTaskStatus:
    def test_task_status_values(self):
        assert TaskStatus.STARTED == "started"
        assert TaskStatus.RUNNING == "running"
        assert TaskStatus.AWAITING_APPROVAL == "awaiting_approval"
        assert TaskStatus.FINISHED == "finished"
        assert TaskStatus.TIMEOUT == "timeout"
        assert TaskStatus.ERROR == "error"
        assert TaskStatus.STOPPED == "stopped"


class TestApprovalRequest:
    def test_default_created_at(self):
        req = ApprovalRequest(id="r1", command="cmd", description="desc")
        assert req.type == "ApprovalRequest"
        assert req.created_at > 0


class TestTaskInfo:
    def test_elapsed_sec_fallback_created_at(self):
        task = TaskInfo(session_id="s1", prompt="hello", created_at=time.time() - 10)
        assert task.elapsed_sec >= 10

    def test_elapsed_sec_priority_started_at(self):
        now = time.time()
        task = TaskInfo(
            session_id="s1",
            prompt="hello",
            created_at=now - 20,
            started_at=now - 5,
        )
        assert task.elapsed_sec >= 5
        assert task.elapsed_sec < 10

    def test_prompt_preview_short(self):
        task = TaskInfo(session_id="s1", prompt="short")
        assert task.prompt_preview == "short"

    def test_prompt_preview_long(self):
        task = TaskInfo(session_id="s1", prompt="a" * 50)
        assert task.prompt_preview == "a" * 30 + "..."

    def test_defaults(self):
        task = TaskInfo(session_id="s1", prompt="p")
        assert task.status == TaskStatus.STARTED
        assert task.timeout == 600
        assert task.auto_approve is True
        assert task.output_buffer == ""
        assert task.tool_calls_count == 0


class TestJsonRpcMessage:
    def test_defaults(self):
        msg = JsonRpcMessage()
        assert msg.jsonrpc == "2.0"
        assert msg.id is None
        assert msg.method is None

    def test_full(self):
        msg = JsonRpcMessage(
            id="1", method="initialize", params={"a": 1}, result="ok"
        )
        assert msg.id == "1"
        assert msg.params == {"a": 1}


class TestOtherModels:
    def test_task_create_request(self):
        req = TaskCreateRequest(prompt="hi")
        assert req.prompt == "hi"
        assert req.session_id is None

    def test_task_create_response(self):
        resp = TaskCreateResponse(session_id="s1", status=TaskStatus.STARTED, pid=123)
        assert resp.pid == 123

    def test_task_status_response(self):
        resp = TaskStatusResponse(session_id="s1", status=TaskStatus.RUNNING)
        assert resp.cpu_percent == 0.0

    def test_task_logs_response(self):
        resp = TaskLogsResponse(lines=["a", "b"], total=2)
        assert resp.total == 2

    def test_task_summary(self):
        ts = TaskSummary(
            session_id="s1",
            status=TaskStatus.RUNNING,
            prompt_preview="p...",
            elapsed_sec=1.0,
        )
        assert ts.status == TaskStatus.RUNNING

    def test_task_list_response(self):
        tl = TaskListResponse(tasks=[], count=0)
        assert tl.count == 0

    def test_approve_request(self):
        ar = ApproveRequest(approved=True, reason="ok")
        assert ar.reason == "ok"

    def test_approve_response(self):
        ar = ApproveResponse(approved=False, status="continued")
        assert ar.status == "continued"

    def test_health_response(self):
        hr = HealthResponse(
            status="ok",
            cpu_percent=1.0,
            memory_percent=50.0,
            kimi_processes=2,
            uptime_sec=60.0,
        )
        assert hr.status == "ok"

    def test_process_sample(self):
        ps = ProcessSample(cpu_percent=5.0, memory_mb=100.0, num_fds=10)
        assert ps.num_fds == 10

    def test_process_sample_optional_fds(self):
        ps = ProcessSample(cpu_percent=0.0, memory_mb=0.0)
        assert ps.num_fds is None
