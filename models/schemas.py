# models/schemas.py
# Pydantic 数据模型定义

import time
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field
from typing_extensions import Literal


class TaskStatus(str, Enum):
    """任务状态枚举"""
    STARTED = "started"               # 刚创建，尚未收到 kimi-cli 握手响应
    RUNNING = "running"               # 正常运行中
    AWAITING_APPROVAL = "awaiting_approval"  # 等待工具调用审批
    FINISHED = "finished"             # kimi-cli 正常退出（码 0）
    TIMEOUT = "timeout"               # 超过 timeout 被强制终止
    ERROR = "error"                   # 进程异常退出或协议错误
    STOPPED = "stopped"               # 被外部 /stop 终止


class ApprovalRequest(BaseModel):
    """工具调用审批请求模型"""
    id: str
    type: Literal["ApprovalRequest"] = "ApprovalRequest"
    command: str
    description: str
    created_at: float = Field(default_factory=time.time)


class TaskInfo(BaseModel):
    """任务运行时信息模型"""
    session_id: str
    status: TaskStatus = TaskStatus.STARTED
    prompt: str
    pid: Optional[int] = None
    created_at: float = Field(default_factory=time.time)
    started_at: Optional[float] = None
    timeout: int = 600
    auto_approve: bool = True
    cwd: Optional[str] = None
    output_buffer: str = ""
    output_truncated: bool = False
    tool_calls_count: int = 0
    pending_request: Optional[ApprovalRequest] = None
    returncode: Optional[int] = None
    stderr: str = ""

    @property
    def elapsed_sec(self) -> float:
        """计算任务已运行时间（秒）；优先基于 started_at，无则回退到 created_at"""
        base = self.started_at if self.started_at is not None else self.created_at
        return time.time() - base

    @property
    def prompt_preview(self) -> str:
        """生成 prompt 预览（前 30 字符）"""
        if len(self.prompt) <= 30:
            return self.prompt
        return self.prompt[:30] + "..."


class TaskCreateRequest(BaseModel):
    """创建任务请求模型"""
    prompt: str
    session_id: Optional[str] = None
    timeout: Optional[int] = None
    auto_approve: Optional[bool] = None
    cwd: Optional[str] = None


class TaskCreateResponse(BaseModel):
    """创建任务响应模型"""
    session_id: str
    status: TaskStatus
    pid: int


class TaskStatusResponse(BaseModel):
    """任务状态查询响应模型"""
    session_id: str
    status: TaskStatus
    cpu_percent: float = 0.0
    memory_mb: float = 0.0
    elapsed_sec: float = 0.0
    output: str = ""
    tool_calls_count: int = 0
    pending_request: Optional[ApprovalRequest] = None


class TaskLogsResponse(BaseModel):
    """任务日志响应模型"""
    lines: list[str]
    total: int


class TaskSummary(BaseModel):
    """任务摘要模型（用于列表接口）"""
    session_id: str
    status: TaskStatus
    prompt_preview: str
    elapsed_sec: float


class TaskListResponse(BaseModel):
    """任务列表响应模型"""
    tasks: list[TaskSummary]
    count: int


class ApproveRequest(BaseModel):
    """审批提交请求模型"""
    approved: bool
    reason: Optional[str] = None


class ApproveResponse(BaseModel):
    """审批提交响应模型"""
    approved: bool
    status: str


class HealthResponse(BaseModel):
    """健康检查响应模型"""
    status: str
    cpu_percent: float
    memory_percent: float
    kimi_processes: int
    uptime_sec: float


class ProcessSample(BaseModel):
    """进程资源采样模型"""
    cpu_percent: float
    memory_mb: float
    memory_percent: float = 0.0
    num_fds: Optional[int] = None


class JsonRpcMessage(BaseModel):
    """JSON-RPC 2.0 消息模型"""
    jsonrpc: Literal["2.0"] = "2.0"
    id: Optional[str] = None
    method: Optional[str] = None
    params: Optional[dict] = None
    result: Optional[Any] = None
    error: Optional[dict] = None
