from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field


class TaskStatus(str, Enum):
    STARTED = "started"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    FINISHED = "finished"
    ERROR = "error"
    TIMEOUT = "timeout"
    STOPPED = "stopped"


class TaskCreateRequest(BaseModel):
    prompt: str
    session_id: Optional[str] = None
    timeout: int = Field(default=600, ge=1)
    auto_approve: bool = True
    cwd: Optional[str] = None


class TaskCreateResponse(BaseModel):
    session_id: str
    status: TaskStatus
    pid: Optional[int] = None


class TaskStatusResponse(BaseModel):
    session_id: str
    status: TaskStatus
    pid: Optional[int] = None
    cpu_percent: float = 0.0
    memory_mb: float = 0.0
    elapsed_sec: float = 0.0
    output: str = ""
    tool_calls_count: int = 0
    pending_request: Optional[dict] = None


class TaskLogsResponse(BaseModel):
    lines: list[str]
    total: int


class TaskListResponse(BaseModel):
    tasks: list[dict]
    count: int


class ApproveRequest(BaseModel):
    approved: bool
    reason: Optional[str] = None


class ApproveResponse(BaseModel):
    approved: bool
    status: str


class HealthResponse(BaseModel):
    status: str
    cpu_percent: float
    memory_percent: float
    kimi_processes: int
    uptime_sec: float


class TaskInfo(BaseModel):
    session_id: str
    prompt: str
    status: TaskStatus = TaskStatus.STARTED
    pid: Optional[int] = None
    output_buffer: str = ""
    output_truncated: bool = False
    pending_request: Optional[dict] = None
    tool_calls_count: int = 0
    returncode: Optional[int] = None
    error_message: Optional[str] = None
    timeout: int = 600
    auto_approve: bool = True
    created_at: float = Field(default_factory=lambda: __import__("time").time())
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
