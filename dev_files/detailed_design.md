# kimi-bridge 详细设计文档

> **版本**: v1.0  
> **日期**: 2026-06-04  
> **依据**: [PRD](prd.md) v1.0 + [System Design](system_design.md) v1.0

---

## 1. 类设计

### 1.1 配置层

#### `BridgeConfig` (Pydantic BaseSettings)

**职责**: 统一管理所有环境变量配置，提供类型校验与默认值。

| 属性 | 类型 | 默认值 | 环境变量 |
|------|------|--------|----------|
| `host` | `str` | `"127.0.0.1"` | `KIMI_BRIDGE_HOST` |
| `port` | `int` | `8742` | `KIMI_BRIDGE_PORT` |
| `log_dir` | `Path` | `Path("/tmp/kimi_logs")` | `KIMI_BRIDGE_LOG_DIR` |
| `default_timeout` | `int` | `600` | `KIMI_BRIDGE_DEFAULT_TIMEOUT` |
| `output_limit` | `int` | `10485760` | `KIMI_BRIDGE_OUTPUT_LIMIT` |
| `max_concurrent_tasks` | `int` | `5` | `KIMI_BRIDGE_MAX_CONCURRENT` |
| `kimi_cli_path` | `str` | `"kimi"` | `KIMI_CLI_PATH` |
| `log_level` | `str` | `"INFO"` | `KIMI_BRIDGE_LOG_LEVEL` |
| `watchdog_interval` | `int` | `30` | `KIMI_BRIDGE_WATCHDOG_INTERVAL` |
| `sigkill_delay` | `int` | `5` | `KIMI_BRIDGE_SIGKILL_DELAY` |

**核心方法**:
```python
class BridgeConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="KIMI_BRIDGE_", case_sensitive=False)

    @field_validator("log_dir", mode="before")
    @classmethod
    def ensure_path(cls, v: Any) -> Path: ...

    @property
    def log_file_path(self) -> Path: ...
```

---

### 1.2 数据模型层 (Pydantic Models)

#### `TaskStatus` (Enum)

```python
class TaskStatus(str, Enum):
    STARTED = "started"           # 刚创建，尚未收到 kimi-cli 握手响应
    RUNNING = "running"           # 正常运行中
    AWAITING_APPROVAL = "awaiting_approval"  # 等待工具调用审批
    FINISHED = "finished"         # kimi-cli 正常退出（码 0）
    TIMEOUT = "timeout"           # 超过 timeout 被强制终止
    ERROR = "error"               # 进程异常退出或协议错误
    STOPPED = "stopped"           # 被外部 /stop 终止
```

#### `ApprovalRequest`

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | `str` | Wire 协议中的请求 ID，如 `req-3` |
| `type` | `Literal["ApprovalRequest"]` | 固定类型标识 |
| `command` | `str` | kimi-cli 请求执行的工具命令 |
| `description` | `str` | kimi-cli 给出的可读描述 |
| `created_at` | `float` | 挂起时间戳（time.time()） |

```python
class ApprovalRequest(BaseModel):
    id: str
    type: Literal["ApprovalRequest"] = "ApprovalRequest"
    command: str
    description: str
    created_at: float = Field(default_factory=time.time)
```

#### `TaskInfo`

| 字段 | 类型 | 说明 |
|------|------|------|
| `session_id` | `str` | 全局唯一会话标识 |
| `status` | `TaskStatus` | 当前状态 |
| `prompt` | `str` | 原始 prompt（不对外暴露完整内容，仅用于 preview） |
| `pid` | `int \| None` | kimi-cli 子进程 PID |
| `created_at` | `float` | 创建时间戳 |
| `timeout` | `int` | 超时秒数 |
| `auto_approve` | `bool` | 审批策略 |
| `cwd` | `str \| None` | 工作目录 |
| `output_buffer` | `str` | 累积输出内容 |
| `output_truncated` | `bool` | 是否因超限截断 |
| `tool_calls_count` | `int` | 累计工具调用次数 |
| `pending_request` | `ApprovalRequest \| None` | 当前挂起的审批请求 |
| `returncode` | `int \| None` | 子进程退出码 |
| `stderr` | `str` | 标准错误输出 |

```python
class TaskInfo(BaseModel):
    session_id: str
    status: TaskStatus = TaskStatus.STARTED
    prompt: str
    pid: Optional[int] = None
    created_at: float = Field(default_factory=time.time)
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
    def elapsed_sec(self) -> float: ...
    @property
    def prompt_preview(self) -> str: ...
```

#### `TaskCreateRequest` / `TaskCreateResponse` / `TaskStatusResponse` / `TaskLogsResponse`

| 类名 | 关键字段 | 用途 |
|------|----------|------|
| `TaskCreateRequest` | `prompt`, `session_id?`, `timeout?`, `auto_approve?`, `cwd?` | `POST /task` 入参 |
| `TaskCreateResponse` | `session_id`, `status`, `pid` | `POST /task` 出参 |
| `TaskStatusResponse` | `session_id`, `status`, `cpu_percent`, `memory_mb`, `elapsed_sec`, `output`, `tool_calls_count`, `pending_request` | `GET /task/{sid}` 出参 |
| `TaskLogsResponse` | `lines: list[str]`, `total: int` | `GET /task/{sid}/logs` 出参 |
| `TaskListResponse` | `tasks: list[TaskSummary]`, `count: int` | `GET /tasks` 出参 |
| `ApproveRequest` | `approved: bool`, `reason?: str` | `POST /task/{sid}/approve` 入参 |
| `ApproveResponse` | `approved`, `status` | `POST /task/{sid}/approve` 出参 |
| `HealthResponse` | `status`, `cpu_percent`, `memory_percent`, `kimi_processes`, `uptime_sec` | `GET /health` 出参 |

---

### 1.3 存储层

#### `SessionStore`

**职责**: 线程安全地管理所有 `TaskInfo` 的增删改查，支持可选 JSON 文件持久化。

| 核心方法 | 签名 | 说明 |
|----------|------|------|
| `create` | `async def create(task: TaskInfo) -> TaskInfo` | 插入新 session；若已存在且运行中，抛 `SessionConflictError` |
| `get` | `async def get(session_id: str) -> TaskInfo` | 查询；不存在抛 `SessionNotFoundError` |
| `update` | `async def update(session_id: str, **kwargs) -> TaskInfo` | 局部更新字段 |
| `delete` | `async def delete(session_id: str) -> None` | 删除（仅用于僵尸清理后释放） |
| `list_all` | `async def list_all() -> list[TaskInfo]` | 返回全部快照 |
| `count_active` | `async def count_active() -> int` | 统计 `status` 为 running/started/awaiting_approval 的数量 |
| `persist` | `async def persist() -> None` | 将全部数据写 JSON 文件 |
| `load` | `async def load() -> None` | 从 JSON 文件恢复 |

**内部结构**:
```python
class SessionStore:
    _data: dict[str, TaskInfo]
    _lock: asyncio.Lock
    _persist_path: Optional[Path]
```

---

### 1.4 进程管理层

#### `ProcessManager`

**职责**: 封装 `asyncio.create_subprocess_exec`，提供启动、优雅终止、强制杀死能力。

| 核心方法 | 签名 | 说明 |
|----------|------|------|
| `spawn` | `async def spawn(session_id: str, cwd: Optional[str] = None) -> int` | 启动 `kimi --wire --session {session_id}`，返回 PID |
| `terminate` | `async def terminate(pid: int, sigkill_delay: int = 5) -> bool` | 先发 `SIGTERM`，延迟后若仍存在则 `SIGKILL`；返回是否成功 |
| `kill` | `async def kill(pid: int) -> bool` | 直接 `SIGKILL` |
| `is_alive` | `def is_alive(pid: int) -> bool` | 通过 `psutil.pid_exists` 判断 |

**内部结构**:
```python
class ProcessManager:
    _procs: dict[int, asyncio.subprocess.Process]   # pid -> Process 对象
    _cli_path: str
    _cli_args: list[str]
```

#### `Watchdog`

**职责**: 周期性后台协程，检测超时与僵尸进程，采集资源数据。

| 核心方法 | 签名 | 说明 |
|----------|------|------|
| `start` | `async def start() -> None` | 启动后台循环任务 |
| `stop` | `async def stop() -> None` | 取消后台循环 |
| `_tick` | `async def _tick() -> None` | 单次扫描：超时检测 → 僵尸检测 → 资源采样 |
| `sample_process` | `def sample_process(pid: int) -> ProcessSample` | 使用 `psutil.Process(pid)` 获取 CPU、内存、句柄数 |
| `sample_self` | `def sample_self() -> ProcessSample` | 获取 bridge 自身资源占用 |

**数据结构**:
```python
class ProcessSample(BaseModel):
    cpu_percent: float
    memory_mb: float
    num_fds: Optional[int] = None   # 句柄数（Linux/macOS）
```

---

### 1.5 Wire 协议引擎

#### `WireProtocol`

**职责**: JSON-RPC 2.0 的编码、解码、行缓冲读写、非法字符过滤。

| 核心方法 | 签名 | 说明 |
|----------|------|------|
| `encode_request` | `def encode_request(method: str, params: dict, msg_id: str) -> str` | 生成 JSON-RPC Request 单行 |
| `encode_response` | `def encode_response(result: Any, msg_id: str) -> str` | 生成 JSON-RPC Response 单行 |
| `encode_error` | `def encode_error(code: int, message: str, msg_id: str) -> str` | 生成 JSON-RPC Error 单行 |
| `decode_line` | `def decode_line(line: str) -> JsonRpcMessage` | 解析单行；非法字符忽略；解析失败抛 `WireParseError` |
| `read_message` | `async def read_message(reader: asyncio.StreamReader) -> JsonRpcMessage` | 读取一行并 decode |
| `write_message` | `async def write_message(writer: asyncio.StreamWriter, message: str) -> None` | 写入一行并 flush |

**数据结构**:
```python
class JsonRpcMessage(BaseModel):
    jsonrpc: Literal["2.0"] = "2.0"
    id: Optional[str] = None
    method: Optional[str] = None
    params: Optional[dict] = None
    result: Optional[Any] = None
    error: Optional[dict] = None
```

#### `WireSession`

**职责**: 单 session 的状态机，维护与 kimi-cli 的完整对话生命周期。

| 核心方法 | 签名 | 说明 |
|----------|------|------|
| `start` | `async def start(prompt: str) -> None` | 发送 initialize → 等待 result → 发送 prompt |
| `_reader_loop` | `async def _reader_loop() -> None` | 后台协程：持续读取 stdout，分发事件 |
| `_handle_event` | `async def _handle_event(msg: JsonRpcMessage) -> None` | 处理 `event` 类型消息：TextPart、StatusUpdate、ApprovalRequest |
| `_handle_approval_request` | `async def _handle_approval_request(params: dict) -> None` | 根据 `auto_approve` 自动回写或挂起 |
| `submit_approval` | `async def submit_approval(approved: bool, reason: Optional[str] = None) -> None` | 外部调用：回写审批结果 |
| `stop` | `async def stop() -> None` | 终止 reader_loop，关闭 writer |
| `get_output` | `def get_output(tail_chars: Optional[int] = None) -> str` | 获取输出缓冲；支持 tail 截断 |

**内部状态**:
```python
class WireSession:
    session_id: str
    process: asyncio.subprocess.Process
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    protocol: WireProtocol
    store: SessionStore
    task_info: TaskInfo
    _reader_task: Optional[asyncio.Task] = None
    _initialized: asyncio.Event = asyncio.Event()
    _approval_event: asyncio.Event = asyncio.Event()   # 人工审批时使用
```

#### `WireEventHandler`

**职责**: 将 Wire 事件桥接到业务逻辑，解耦协议层与服务层。

| 核心方法 | 签名 | 说明 |
|----------|------|------|
| `on_text_part` | `async def on_text_part(session_id: str, text: str) -> None` | 追加到 `output_buffer`，超限截断 |
| `on_status_update` | `async def on_status_update(session_id: str, status: dict) -> None` | 更新内部状态字段 |
| `on_approval_request` | `async def on_approval_request(session_id: str, req: ApprovalRequest) -> None` | 转发到 `ApprovalService` |
| `on_process_exit` | `async def on_process_exit(session_id: str, returncode: int, stderr: str) -> None` | 更新最终状态 |

---

### 1.6 业务服务层

#### `TaskService`

**职责**: 编排任务生命周期，处理启动、停止、查询、列表。

| 核心方法 | 签名 | 说明 |
|----------|------|------|
| `create_task` | `async def create_task(req: TaskCreateRequest) -> TaskCreateResponse` | 校验并发上限 → 创建 TaskInfo → ProcessManager.spawn → WireSession.start → 持久化 |
| `get_task` | `async def get_task(session_id: str) -> TaskStatusResponse` | 查询 TaskInfo → Watchdog.sample_process → 组装响应 |
| `get_logs` | `async def get_logs(session_id: str, tail: Optional[int] = None) -> TaskLogsResponse` | 按行分割输出缓冲，支持 tail 行数 |
| `stop_task` | `async def stop_task(session_id: str) -> TaskStatusResponse` | 幂等终止：先更新状态为 stopped，再调用 ProcessManager.terminate |
| `list_tasks` | `async def list_tasks() -> TaskListResponse` | 聚合全部 TaskSummary |

#### `ApprovalService`

**职责**: 管理审批状态机，处理自动审批与人工审批。

| 核心方法 | 签名 | 说明 |
|----------|------|------|
| `handle_incoming_request` | `async def handle_incoming_request(session_id: str, req: ApprovalRequest, auto_approve: bool) -> None` | auto_approve=True 时直接调用 `WireSession.submit_approval(True)`；否则挂起 |
| `submit_manual_approval` | `async def submit_manual_approval(session_id: str, approved: bool, reason: Optional[str] = None) -> ApproveResponse` | 校验 pending_request 存在 → 调用 `WireSession.submit_approval` → 更新状态为 running |
| `get_pending` | `async def get_pending(session_id: str) -> Optional[ApprovalRequest]` | 获取当前挂起的审批请求 |

---

### 1.7 API 层 (FastAPI Routers)

#### `task_router` (`api/task.py`)

| 端点 | 处理器函数 | 主要逻辑 |
|------|-----------|----------|
| `POST /task` | `create_task_endpoint(req: TaskCreateRequest)` | 调用 `TaskService.create_task`，捕获 `SessionConflictError` 转 409，`MaxConcurrentError` 转 429 |
| `GET /task/{session_id}` | `get_task_endpoint(session_id: str)` | 调用 `TaskService.get_task`，捕获 `SessionNotFoundError` 转 404 |
| `GET /task/{session_id}/logs` | `get_logs_endpoint(session_id: str, tail: int = Query(50))` | 调用 `TaskService.get_logs` |
| `GET /tasks` | `list_tasks_endpoint()` | 调用 `TaskService.list_tasks` |

#### `control_router` (`api/control.py`)

| 端点 | 处理器函数 | 主要逻辑 |
|------|-----------|----------|
| `POST /task/{session_id}/stop` | `stop_task_endpoint(session_id: str)` | 调用 `TaskService.stop_task`，幂等 |
| `POST /task/{session_id}/approve` | `approve_endpoint(session_id: str, req: ApproveRequest)` | 调用 `ApprovalService.submit_manual_approval`，无 pending 时 400 |

#### `monitor_router` (`api/monitor.py`)

| 端点 | 处理器函数 | 主要逻辑 |
|------|-----------|----------|
| `GET /health` | `health_endpoint()` | 调用 `Watchdog.sample_self`，统计活跃进程数 |
| `GET /metrics` | `metrics_endpoint()` | 可选：Prometheus 文本格式指标 |

---

## 2. 核心流程时序图

### 2.1 任务启动

```
Client           FastAPI        TaskService    ProcessManager    WireSession    SessionStore    WireProtocol    kimi-cli
  │                │                │                │                │               │               │              │
  │ POST /task     │                │                │                │               │               │              │
  │───────────────>│                │                │                │               │               │              │
  │                │ create_task()  │                │                │               │               │              │
  │                │───────────────>│                │                │               │               │              │
  │                │                │ count_active() │                │               │               │              │
  │                │                │───────────────>│                │               │               │              │
  │                │                │ < 5 ?          │                │               │               │              │
  │                │                │<───────────────│                │               │               │              │
  │                │                │ spawn(cwd)     │                │               │               │              │
  │                │                │───────────────>│                │               │               │              │
  │                │                │ pid            │                │               │               │              │
  │                │                │<───────────────│                │               │               │              │
  │                │                │                │ 创建 WireSession│               │               │              │
  │                │                │─────────────────────────────────>│               │               │              │
  │                │                │                │                │ store.create()│               │              │
  │                │                │                │                │──────────────>│               │              │
  │                │                │                │                │<──────────────│               │              │
  │                │                │                │                │ initialize()  │               │              │
  │                │                │                │                │──────────────────────────────>│  stdin       │
  │                │                │                │                │               │               │─────────────>│
  │                │                │                │                │               │               │ result       │
  │                │                │                │                │               │               │<─────────────│
  │                │                │                │                │<──────────────────────────────│              │
  │                │                │                │                │ prompt()      │               │              │
  │                │                │                │                │──────────────────────────────>│  stdin       │
  │                │                │                │                │               │               │─────────────>│
  │                │                │                │                │ _reader_loop()│               │              │
  │                │                │                │                │ (后台协程)     │               │              │
  │                │<───────────────│                │                │               │               │              │
  │ 200 + sid      │                │                │                │               │               │              │
  │<───────────────│                │                │                │               │               │              │
```

### 2.2 状态查询

```
Client           FastAPI        TaskService    SessionStore    Watchdog      psutil
  │                │                │                │              │             │
  │ GET /task/sid  │                │                │              │             │
  │───────────────>│                │                │              │             │
  │                │ get_task(sid)  │                │              │             │
  │                │───────────────>│                │              │             │
  │                │                │ store.get(sid) │              │             │
  │                │                │───────────────>│              │             │
  │                │                │ TaskInfo       │              │             │
  │                │                │<───────────────│              │             │
  │                │                │ sample(pid)    │              │             │
  │                │                │──────────────────────────────>│             │
  │                │                │                │              │ Process(pid)│
  │                │                │                │              │────────────>│
  │                │                │                │              │ cpu_percent │
  │                │                │                │              │ memory_info │
  │                │                │                │              │<────────────│
  │                │                │                │              │ ProcessSample│
  │                │                │<──────────────────────────────│             │
  │                │                │ sanitize_output()             │             │
  │                │                │ truncate_output()             │             │
  │                │<───────────────│                │              │             │
  │ 200 + status   │                │                │              │             │
  │<───────────────│                │                │              │             │
```

### 2.3 工具审批（人工模式）

```
kimi-cli       WireSession    WireEventHandler    ApprovalService    SessionStore    FastAPI       Client
  │                │                │                    │                  │              │             │
  │ request(Approval)               │                    │                  │              │             │
  │───────────────>│                │                    │                  │              │             │
  │                │ _handle_event()│                    │                  │              │             │
  │                │───────────────>│                    │                  │              │             │
  │                │                │ on_approval_request()                  │              │             │
  │                │                │───────────────────>│                  │              │             │
  │                │                │                    │ auto_approve=False│             │             │
  │                │                │                    │ update(pending=req)               │             │
  │                │                │                    │─────────────────>│              │             │
  │                │                │                    │<─────────────────│              │             │
  │                │                │<───────────────────│                  │              │             │
  │                │                │                    │                  │ GET /task/sid│             │
  │                │                │                    │                  │<─────────────│             │
  │                │                │                    │                  │ status: awaiting│            │
  │                │                │                    │                  │ pending_request│             │
  │                │                │                    │                  │─────────────>│             │
  │                │                │                    │                  │              │ 200         │
  │                │                │                    │                  │              │────────────>│
  │                │                │                    │                  │              │             │
  │                │                │                    │                  │ POST /approve│             │
  │                │                │                    │                  │<─────────────│             │
  │                │                │                    │ submit_manual()  │              │             │
  │                │                │                    │<─────────────────│              │             │
  │                │                │                    │ get(sid)         │              │             │
  │                │                │                    │─────────────────>│              │             │
  │                │                │                    │<─────────────────│              │             │
  │                │                │                    │ session.submit_approval()       │             │
  │                │                │                    │─────────────────>│              │             │
  │                │                │                    │                  │ encode_response│            │
  │                │                │                    │                  │─────────────>│             │
  │                │                │                    │                  │  result       │             │
  │                │                │                    │                  │<─────────────│             │
  │ result(approved)│               │                    │                  │              │             │
  │<───────────────│                │                    │                  │              │             │
  │                │                │                    │ update(status=running, pending=None)            │
  │                │                │                    │─────────────────>│              │             │
  │                │                │                    │<─────────────────│              │             │
  │                │                │                    │                  │ 200          │             │
  │                │                │                    │                  │─────────────>│             │
  │                │                │                    │                  │              │ 200         │
  │                │                │                    │                  │              │────────────>│
```

### 2.4 任务停止

```
Client           FastAPI        TaskService    SessionStore    ProcessManager    WireSession    Watchdog
  │                │                │                │                │                │              │
  │ POST /task/sid/stop             │                │                │                │              │
  │───────────────>│                │                │                │                │              │
  │                │ stop_task()    │                │                │                │              │
  │                │───────────────>│                │                │                │              │
  │                │                │ store.get(sid) │                │                │              │
  │                │                │───────────────>│                │                │              │
  │                │                │ TaskInfo       │                │                │              │
  │                │                │<───────────────│                │                │              │
  │                │                │ 幂等: 已是stopped?               │                │              │
  │                │                │ yes → 直接返回                   │                │              │
  │                │                │ no → 继续                       │                │              │
  │                │                │ update(status=stopped)           │                │              │
  │                │                │───────────────>│                │                │              │
  │                │                │<───────────────│                │                │              │
  │                │                │ terminate(pid) │                │                │              │
  │                │                │───────────────────────────────>│                │              │
  │                │                │                │                │ SIGTERM         │              │
  │                │                │                │                │ sleep(5s)       │              │
  │                │                │                │                │ is_alive?       │              │
  │                │                │                │                │ yes → SIGKILL   │              │
  │                │                │                │                │ session.stop()  │              │
  │                │                │                │                │────────────────>│ reader cancel│
  │                │                │ true           │                │                │              │
  │                │                │<───────────────────────────────│                │              │
  │                │<───────────────│                │                │                │              │
  │ 200 + stopped  │                │                │                │                │              │
  │<───────────────│                │                │                │                │              │
```

---

## 3. 数据结构设计

### 3.1 运行时内存结构

```python
# SessionStore 内部主表
_sessions: dict[str, TaskInfo]

# ProcessManager 内部进程表
_procs: dict[int, asyncio.subprocess.Process]

# WireSession 挂起等待表（ApprovalService 内部）
_pending_approvals: dict[str, ApprovalRequest]
```

### 3.2 可选持久化 JSON 结构

```json
{
  "version": "1.0",
  "saved_at": 1717500000.0,
  "sessions": [
    {
      "session_id": "wb-001",
      "status": "running",
      "prompt": "分析中富电路基本面",
      "pid": 38421,
      "created_at": 1717499000.0,
      "timeout": 600,
      "auto_approve": true,
      "cwd": "~/kimi-workspace",
      "output_buffer": "...",
      "output_truncated": false,
      "tool_calls_count": 3,
      "pending_request": null,
      "returncode": null,
      "stderr": ""
    }
  ]
}
```

### 3.3 HTTP API 请求/响应结构

#### `POST /task`

```json
// Request
{
  "prompt": "分析中富电路基本面",
  "session_id": "wb-001",
  "timeout": 600,
  "auto_approve": true,
  "cwd": "~/kimi-workspace"
}

// Response 200
{
  "session_id": "wb-001",
  "status": "started",
  "pid": 38421
}

// Response 409
{"error": "session already running"}

// Response 429
{"error": "max concurrent tasks exceeded"}
```

#### `GET /task/{session_id}`

```json
// Response 200
{
  "session_id": "wb-001",
  "status": "running",
  "cpu_percent": 12.5,
  "memory_mb": 156.3,
  "elapsed_sec": 45.2,
  "output": "...",
  "tool_calls_count": 3,
  "pending_request": null
}

// Response 404
{"error": "session not found"}
```

#### `POST /task/{session_id}/approve`

```json
// Request
{
  "approved": true,
  "reason": "数据来源可信"
}

// Response 200
{
  "approved": true,
  "status": "continued"
}

// Response 400 (无挂起审批)
{"error": "no pending approval request"}
```

---

## 4. 错误码与异常处理设计

### 4.1 领域异常类

```python
class BridgeException(Exception):
    """基类"""
    http_status: int = 500
    error_code: str = "internal_error"

class SessionNotFoundError(BridgeException):
    http_status = 404
    error_code = "session_not_found"

class SessionConflictError(BridgeException):
    http_status = 409
    error_code = "session_already_running"

class MaxConcurrentError(BridgeException):
    http_status = 429
    error_code = "max_concurrent_tasks_exceeded"

class InvalidParameterError(BridgeException):
    http_status = 400
    error_code = "invalid_parameter"

class WireHandshakeError(BridgeException):
    http_status = 500
    error_code = "wire_protocol_handshake_failed"

class WireParseError(BridgeException):
    http_status = 500
    error_code = "wire_protocol_parse_error"

class NoPendingApprovalError(BridgeException):
    http_status = 400
    error_code = "no_pending_approval"
```

### 4.2 FastAPI 全局异常处理器

```python
@app.exception_handler(BridgeException)
async def bridge_exception_handler(request: Request, exc: BridgeException):
    return JSONResponse(
        status_code=exc.http_status,
        content={"error": exc.error_code, "message": str(exc)}
    )

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=400,
        content={"error": "invalid_parameter", "message": exc.errors()}
    )
```

### 4.3 HTTP 状态码映射表

| HTTP 状态码 | 领域异常 | 场景 |
|------------|----------|------|
| 200 | — | 正常响应 |
| 400 | `InvalidParameterError` / `NoPendingApprovalError` / `RequestValidationError` | 参数缺失、格式错误、无挂起审批 |
| 404 | `SessionNotFoundError` | Session 不存在 |
| 409 | `SessionConflictError` | 同 session_id 已有运行中任务 |
| 429 | `MaxConcurrentError` | 并发任务数达到上限 |
| 500 | `WireHandshakeError` / `WireParseError` / 其他 | 协议握手失败、解析崩溃、未预期异常 |

### 4.4 进程/协议层错误处理策略

| 错误场景 | 处理策略 | 状态标记 |
|----------|----------|----------|
| kimi-cli 启动失败（文件不存在） | 抛 `WireHandshakeError`，HTTP 500 | 不创建 session |
| initialize 握手超时（10s） | 杀死子进程，抛 `WireHandshakeError` | 不创建 session |
| initialize 返回不兼容版本 | 杀死子进程，抛 `WireHandshakeError` | 不创建 session |
| stdout 解析到非法 JSON | 记录 ERROR 日志，忽略该行，继续读取 | 保持 running |
| stdout 读取 EOF（进程崩溃） | 捕获 returncode，更新为 `error`，保留 stderr | `error` |
| 子进程 exit code ≠ 0 | 同上 | `error` |
| 子进程 exit code = 0 | 正常结束 | `finished` |
| 写入 stdin 时 BrokenPipe | 视为进程已死，触发 on_process_exit | `error` |

---

## 5. 配置项设计（环境变量映射）

### 5.1 配置表

| 环境变量 | 配置属性 | 类型 | 默认值 | 必填 | 校验规则 |
|----------|----------|------|--------|------|----------|
| `KIMI_BRIDGE_HOST` | `host` | `str` | `127.0.0.1` | 否 | 必须为合法 IP；禁止 `0.0.0.0` |
| `KIMI_BRIDGE_PORT` | `port` | `int` | `8742` | 否 | 1-65535 |
| `KIMI_BRIDGE_LOG_DIR` | `log_dir` | `Path` | `/tmp/kimi_logs` | 否 | 自动创建目录 |
| `KIMI_BRIDGE_DEFAULT_TIMEOUT` | `default_timeout` | `int` | `600` | 否 | ≥ 1 |
| `KIMI_BRIDGE_OUTPUT_LIMIT` | `output_limit` | `int` | `10485760` | 否 | ≥ 1024 |
| `KIMI_BRIDGE_MAX_CONCURRENT` | `max_concurrent_tasks` | `int` | `5` | 否 | 1-20 |
| `KIMI_CLI_PATH` | `kimi_cli_path` | `str` | `kimi` | 否 | 启动时验证可执行 |
| `KIMI_BRIDGE_LOG_LEVEL` | `log_level` | `str` | `INFO` | 否 | DEBUG/INFO/WARNING/ERROR |
| `KIMI_BRIDGE_WATCHDOG_INTERVAL` | `watchdog_interval` | `int` | `30` | 否 | ≥ 5 |
| `KIMI_BRIDGE_SIGKILL_DELAY` | `sigkill_delay` | `int` | `5` | 否 | ≥ 1 |

### 5.2 配置加载时序

```
1. 进程启动
2. BridgeConfig() 实例化（Pydantic 自动读取环境变量）
3. 校验 host ≠ "0.0.0.0"，否则抛 ValueError 并退出
4. 校验 kimi_cli_path 在 PATH 中可执行，否则 WARNING
5. 创建 log_dir（如果不存在）
6. 初始化 logging 模块（级别、文件路径、轮转策略）
7. 启动 uvicorn
```

---

## 6. 关键算法/逻辑设计

### 6.1 超时检测算法

**触发**: Watchdog 每 `watchdog_interval` 秒执行一次 `_tick()`。

```python
async def _tick(self):
    now = time.time()
    for task in await self._store.list_all():
        # 超时检测
        if task.status in (TaskStatus.RUNNING, TaskStatus.AWAITING_APPROVAL):
            elapsed = now - task.created_at
            if elapsed > task.timeout:
                logger.warning(f"Task {task.session_id} timeout after {elapsed}s")
                await self._task_service.stop_task(
                    task.session_id,
                    forced=True,
                    final_status=TaskStatus.TIMEOUT
                )
```

**关键点**:
- 超时以 `created_at` 为基准，非 CPU 时间。
- 仅检测 `running` 和 `awaiting_approval` 状态的任务；`started` 也纳入（防止握手阶段死锁）。
- `stop_task(forced=True)` 会跳过 `SIGTERM` 直接 `SIGKILL` 以加速终止（可选策略）。

### 6.2 僵尸进程清理算法

**触发**: 同 Watchdog `_tick()`，在超时检测之后执行。

```python
async def _reap_zombies(self):
    for task in await self._store.list_all():
        if task.status in (TaskStatus.RUNNING, TaskStatus.STARTED, TaskStatus.AWAITING_APPROVAL):
            # 进程实际已死，但状态未更新
            if task.pid and not self._process_manager.is_alive(task.pid):
                # 尝试获取退出码（可能已无法获取，记为 -1）
                returncode = -1
                stderr = ""
                proc = self._process_manager.get_proc(task.pid)
                if proc:
                    returncode = proc.returncode if proc.returncode is not None else -1
                logger.warning(f"Zombie detected: {task.session_id} pid={task.pid}")
                await self._store.update(
                    task.session_id,
                    status=TaskStatus.ERROR if returncode != 0 else TaskStatus.FINISHED,
                    returncode=returncode,
                    stderr=stderr
                )
                await self._process_manager.cleanup(task.pid)
```

**关键点**:
- 检测条件：`status` 为活跃态，但 `pid_exists` 为 False。
- 对 `awaiting_approval` 状态的僵尸也要处理（kimi-cli 可能在挂起期间崩溃）。
- 清理后释放 `_procs` 中引用，避免内存泄漏。

### 6.3 日志脱敏算法

**职责**: 在 `WireEventHandler.on_text_part()` 追加输出前，以及 HTTP 接口返回 `output` 字段前，统一经过脱敏。

```python
import re

_SENSITIVE_PATTERNS = [
    # OpenAI / Kimi / 通用 API Key
    (re.compile(r'(sk-[a-zA-Z0-9]{48})'), r'\1<SECRET_KEY>***'),
    # Bearer Token
    (re.compile(r'(Bearer\s+)[a-zA-Z0-9_\-\.]+'), r'\1***'),
    # 阿里云 / 腾讯云 AccessKey
    (re.compile(r'(LTAI[a-zA-Z0-9]{12,20})'), r'***'),
    (re.compile(r'(AKID[a-zA-Z0-9]{32,})'), r'***'),
    # 密码字段
    (re.compile(r'("password"\s*[:=]\s*")[^"]*(")'), r'\1***\2'),
    # 私钥片段
    (re.compile(r'(-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----)'), r'***'),
]

def sanitize(text: str) -> str:
    for pattern, repl in _SENSITIVE_PATTERNS:
        text = pattern.sub(repl, text)
    return text
```

**关键点**:
- 正则采用非贪婪匹配，避免过度掩码。
- 掩码后长度与原始长度无关，统一替换为 `***`。
- 脱敏在写入 `output_buffer` 时执行一次，避免重复计算；HTTP 返回时直接读取已脱敏内容。
- 敏感模式列表可扩展，后续通过配置文件注入。

### 6.4 输出缓冲截断算法

**触发**: `WireEventHandler.on_text_part()` 每次追加文本时。

```python
MAX_OUTPUT_LIMIT = config.output_limit  # 默认 10MB
TRUNCATIONReserve = 1024  # 保留最后 1KB 用于指示截断

def append_output(self, session_id: str, text: str):
    task = self._store.get_sync(session_id)  # 实际为 async
    new_buffer = task.output_buffer + text
    if len(new_buffer.encode("utf-8")) > MAX_OUTPUT_LIMIT:
        # 已超限：保留尾部，并插入截断标记
        truncated_marker = "\n...[output truncated]\n"
        # 从尾部截断，保留 TRUNCATIONReserve 字节
        encoded = new_buffer.encode("utf-8")
        keep = encoded[-(MAX_OUTPUT_LIMIT - len(truncated_marker.encode("utf-8"))):]
        new_buffer = truncated_marker + keep.decode("utf-8", errors="ignore")
        task.output_truncated = True
    task.output_buffer = new_buffer
```

**关键点**:
- 以 **UTF-8 字节长度** 计算，非字符数（中文字符占 3 字节）。
- 截断后保留尾部最新内容（而非头部），因为调试时更关心最近输出。
- 设置 `output_truncated` 标志，接口返回时告知客户端。

### 6.5 分级终止算法

**触发**: `TaskService.stop_task()` 或 Watchdog 超时检测。

```python
async def terminate(self, pid: int, sigkill_delay: int = 5, force: bool = False) -> bool:
    if not self.is_alive(pid):
        return True
    proc = self._procs.get(pid)
    if not proc:
        return False
    if force:
        proc.kill()
    else:
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=sigkill_delay)
            return True
        except asyncio.TimeoutError:
            logger.warning(f"PID {pid} did not exit in {sigkill_delay}s, sending SIGKILL")
            proc.kill()
            await proc.wait()
    return True
```

**关键点**:
- 正常停止走 `SIGTERM → 等待 → SIGKILL`；超时强制停止可直接 `SIGKILL`。
- 等待子进程退出使用 `asyncio.wait_for(proc.wait(), timeout)`，避免阻塞事件循环。
- 终止后清理 `self._procs[pid]`，释放文件描述符。

### 6.6 并发控制算法

**触发**: `TaskService.create_task()` 开始时。

```python
async def create_task(self, req: TaskCreateRequest) -> TaskCreateResponse:
    active = await self._store.count_active()
    if active >= self._config.max_concurrent_tasks:
        raise MaxConcurrentError(
            f"max concurrent tasks ({self._config.max_concurrent_tasks}) exceeded"
        )
    # ... 继续创建
```

**关键点**:
- `count_active()` 仅统计 `started`, `running`, `awaiting_approval`；`finished`/`error`/`timeout`/`stopped` 不计入。
- 在 `create_task` 入口处加锁（`SessionStore` 的 `create` 方法内部也有锁），防止竞态条件导致超卖。

---

## 7. 模块文件结构（最终代码树）

```
kimi-bridge/
├── api/
│   ├── __init__.py
│   ├── task.py              # 任务管理端点
│   ├── control.py           # 控制端点（停止、审批）
│   └── monitor.py           # 监控端点（health、metrics）
├── services/
│   ├── __init__.py
│   ├── task_service.py      # 任务业务逻辑
│   └── approval_service.py  # 审批业务逻辑
├── wire/
│   ├── __init__.py
│   ├── protocol.py          # JSON-RPC 编解码
│   ├── session.py           # 单会话状态机
│   └── handler.py           # 事件分发
├── process/
│   ├── __init__.py
│   ├── manager.py           # subprocess 生命周期
│   └── watchdog.py          # 超时、僵尸、采样
├── storage/
│   ├── __init__.py
│   └── session_store.py     # 内存+持久化存储
├── common/
│   ├── __init__.py
│   ├── exceptions.py        # 异常类定义
│   └── sanitizer.py         # 日志脱敏
├── models/
│   ├── __init__.py
│   └── schemas.py           # Pydantic 数据模型
├── config.py                # BridgeConfig
├── main.py                  # FastAPI 应用工厂、生命周期管理
└── kimi-bridge.py           # 入口脚本（解析配置并启动 uvicorn）
```

---

*文档结束*
