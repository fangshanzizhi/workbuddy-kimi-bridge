# kimi-bridge v2.0 详细设计方案

> **版本**: v1.0  
> **对应**: `system_design.md` 的细化实现方案

---

## 1. Rust Core 详细设计

### 1.1 Cargo.toml

```toml
[package]
name = "bridge-core"
version = "2.0.0"
edition = "2021"

[dependencies]
tokio = { version = "1.37", features = ["full"] }
tokio-util = { version = "0.7", features = ["codec"] }
tonic = "0.11"
prost = "0.12"
serde = { version = "1.0", features = ["derive"] }
serde_json = "1.0"
sysinfo = "0.30"
tracing = "0.1"
tracing-subscriber = { version = "0.3", features = ["env-filter"] }
clap = { version = "4.5", features = ["derive"] }
thiserror = "1.0"
anyhow = "1.0"

[build-dependencies]
tonic-build = "0.11"
```

### 1.2 核心数据结构

```rust
// process/manager.rs
pub struct ProcessManager {
    procs: Arc<Mutex<HashMap<String, ChildProcess>>>,
}

pub struct ChildProcess {
    pub pid: u32,
    pub child: Child,
    pub stdin: ChildStdin,
    pub stdout: BufReader<ChildStdout>,
    pub stderr: BufReader<ChildStderr>,
}

// wire/protocol.rs
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JsonRpcMessage {
    pub jsonrpc: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub method: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub params: Option<Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub result: Option<Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<JsonRpcError>,
}

// wire/events.rs
pub enum WireEvent {
    Initialized { version: String },
    TextPart { text: String },
    ApprovalRequest { id: String, command: String, description: String },
    StatusUpdate { status: String, message: Option<String> },
    ProcessExit { code: i32, stderr_tail: String },
    Error { code: String, message: String },
}
```

### 1.3 gRPC Service 实现要点

`grpc/service.rs` 需要实现以下核心逻辑：

1. **Spawn**：
   - 构建启动命令（根据 cli_mode: wire/acp/agent）
   - `tokio::process::Command` 启动子进程
   - 发送 initialize 请求，等待响应
   - 发送 prompt
   - 启动 reader_loop 后台任务
   - 返回 pid

2. **SendPrompt**（stream）：
   - 从 session 的 `mpsc::Receiver<Event>` 接收事件
   - 通过 gRPC streaming 发送

3. **SubmitApproval**：
   - 找到对应 session
   - 构造 JSON-RPC response
   - 写入 stdin

4. **SubscribeEvents**：
   - 全局事件总线订阅
   - 按 session_ids 过滤

### 1.4 错误处理策略

```rust
#[derive(Debug, thiserror::Error)]
pub enum CoreError {
    #[error("process spawn failed: {0}")]
    SpawnFailed(String),
    #[error("wire handshake failed: {0}")]
    HandshakeFailed(String),
    #[error("session not found: {0}")]
    SessionNotFound(String),
    #[error("process not alive: {0}")]
    ProcessNotAlive(String),
    #[error("io error: {0}")]
    Io(#[from] std::io::Error),
}
```

---

## 2. Python Orchestrator 详细设计

### 2.1 项目结构

```
bridge-api/
├── pyproject.toml           # 可选，用于包管理
├── requirements.txt
├── main.py                  # FastAPI 工厂
├── config.py
├── api/
│   ├── __init__.py
│   ├── task.py
│   ├── control.py
│   ├── monitor.py
│   └── websocket.py
├── services/
│   ├── __init__.py
│   ├── task_service.py
│   ├── approval_service.py
│   └── event_processor.py
├── core_client/
│   ├── __init__.py
│   ├── client.py
│   └── generated/
│       ├── bridge_pb2.py
│       └── bridge_pb2_grpc.py
├── storage/
│   ├── __init__.py
│   └── session_store.py
├── models/
│   └── schemas.py
└── events/
    ├── __init__.py
    └── publisher.py
```

### 2.2 gRPC 代码生成

```bash
python -m grpc_tools.protoc \
  -I../bridge-core/src/grpc/proto \
  --python_out=./core_client/generated \
  --grpc_python_out=./core_client/generated \
  bridge.proto
```

### 2.3 启动流程

```python
# main.py 生命周期
@asynccontextmanager
async def lifespan(app: FastAPI):
    # 1. 加载持久化数据
    await store.load()

    # 2. 连接 Rust Core
    core_client = BridgeCoreClient(app.state.config.core_addr)
    app.state.core_client = core_client

    # 3. 启动事件处理器
    event_processor = EventProcessor(core_client, store, publisher)
    app.state.event_task = asyncio.create_task(event_processor.start())

    # 4. 启动 WebSocket 服务器（可选）
    if app.state.config.enable_websocket:
        app.state.ws_server = await start_ws_server()

    yield

    # 5. 关闭
    app.state.event_task.cancel()
    await store.persist()
```

### 2.4 TaskService.create_task 改造

```python
async def create_task(self, req: TaskCreateRequest) -> TaskCreateResponse:
    # 1. 校验
    if await self.store.count_active() >= self.max_concurrent:
        raise MaxConcurrentError("max")

    # 2. 生成 session_id
    session_id = req.session_id or generate_session_id()

    # 3. 创建 TaskInfo
    task = TaskInfo(session_id=session_id, prompt=req.prompt, ...)
    await self.store.create(task)

    # 4. 调用 Rust Core 启动
    resp = await self.core_client.spawn(
        session_id=session_id,
        prompt=req.prompt,
        cli_mode=self.config.cli_mode,
        cli_path=self.config.kimi_cli_path,
        cli_args=self.config.kimi_cli_args,
        cwd=req.cwd,
        timeout_sec=req.timeout,
    )

    if not resp.success:
        task.status = TaskStatus.ERROR
        task.error_message = resp.error
        await self.store.update(session_id, ...)
        raise BridgeException(resp.error)

    # 5. 更新 pid
    await self.store.update(session_id, pid=resp.pid, status=TaskStatus.STARTED)

    return TaskCreateResponse(session_id=session_id, status=TaskStatus.STARTED, pid=resp.pid)
```

### 2.5 EventProcessor 事件映射

| Rust Event | Python 处理 | 输出 |
|------------|------------|------|
| Initialized | 更新 status=running | - |
| TextPart | append_output | Redis pub taskUpdate |
| ApprovalRequest | 更新 pending_request, status=awaiting_approval | Redis pub approvalRequest |
| StatusUpdate | 更新 status | Redis pub taskUpdate |
| ProcessExit | 更新 status=finished/error, returncode | Redis pub processExit |
| Error | 更新 status=error, error_message | Redis pub error |

---

## 3. Node.js Gateway 详细设计

### 3.1 package.json

```json
{
  "name": "bridge-gateway",
  "version": "2.0.0",
  "scripts": {
    "dev": "next dev",
    "build": "next build",
    "start": "next start"
  },
  "dependencies": {
    "next": "14.2.0",
    "react": "^18",
    "react-dom": "^18",
    "ws": "^8",
    "ioredis": "^5",
    "tailwindcss": "^3",
    "typescript": "^5"
  }
}
```

### 3.2 WebSocket 消息协议

**客户端 → 服务器**:

```typescript
type ClientMessage =
  | { action: 'subscribe'; session_id: string }
  | { action: 'unsubscribe'; session_id: string }
  | { action: 'approve'; session_id: string; request_id: string; approved: boolean; reason?: string }
  | { action: 'ping' };
```

**服务器 → 客户端**:

```typescript
type ServerMessage =
  | { type: 'connected'; client_id: string }
  | { type: 'subscribed'; session_id: string }
  | { type: 'taskUpdate'; session_id: string; status: string; output_preview?: string; timestamp: number }
  | { type: 'approvalRequest'; session_id: string; request_id: string; command: string; description: string; timestamp: number }
  | { type: 'processExit'; session_id: string; exit_code: number; timestamp: number }
  | { type: 'error'; message: string }
  | { type: 'pong' };
```

### 3.3 Dashboard 页面设计

| 页面 | 路径 | 功能 |
|------|------|------|
| 首页/任务列表 | `/` | 展示所有任务，支持筛选 |
| 任务详情 | `/tasks/[id]` | 状态、资源、输出、日志、审批 |
| 系统监控 | `/monitor` | CPU/内存/任务数趋势 |

### 3.4 Redis 消息格式

```json
{
  "type": "taskUpdate",
  "session_id": "s1",
  "timestamp": 1717756800000,
  "payload": {
    "status": "running",
    "output_preview": "...",
    "cpu_percent": 5.2,
    "memory_mb": 128.5
  }
}
```

---

## 4. IPC 详细设计

### 4.1 gRPC 连接参数

```rust
// Rust Core 启动参数
struct CoreConfig {
    listen: ListenAddr,  // unix:/tmp/bridge-core.sock 或 tcp:127.0.0.1:50051
    log_level: String,
}

enum ListenAddr {
    Unix(PathBuf),
    Tcp(SocketAddr),
}
```

### 4.2 Unix Domain Socket 权限

```rust
// 创建 UDS 后设置权限 0o600
#[cfg(unix)]
fn set_socket_permissions(path: &Path) -> std::io::Result<()> {
    use std::os::unix::fs::PermissionsExt;
    let mut perms = std::fs::metadata(path)?.permissions();
    perms.set_mode(0o600);
    std::fs::set_permissions(path, perms)
}
```

### 4.3 流控策略

- gRPC streaming 使用 `tokio::sync::mpsc::channel(1024)` 缓冲事件
- Python 消费侧使用 `async for` 异步拉取
- 如果 Python 消费慢，Rust Core 的 channel 满时会阻塞，避免内存无限增长

---

## 5. 测试策略

### 5.1 Rust Core 测试

```rust
#[tokio::test]
async fn test_spawn_and_subscribe_events() {
    let core = BridgeCoreService::new();

    // Spawn a mock process
    let resp = core.spawn(Request::new(SpawnRequest {
        session_id: "s1".into(),
        prompt: "hello".into(),
        cli_path: "cat".into(),  // 用 cat 作为 mock
        cli_args: vec![],
        ..Default::default()
    })).await.unwrap().into_inner();

    assert!(resp.success);
    assert!(resp.pid > 0);
}
```

### 5.2 Python 层测试

```python
@pytest.mark.asyncio
async def test_create_task_calls_rust_core():
    with patch("core_client.client.BridgeCoreClient.spawn", new_callable=AsyncMock) as mock_spawn:
        mock_spawn.return_value = SpawnResponse(pid=12345, success=True)
        # ... 测试创建任务
```

### 5.3 Node.js 层测试

```typescript
// 使用 ws 测试 WebSocket
import WebSocket from 'ws';

test('websocket receives taskUpdate event', async () => {
  const ws = new WebSocket('ws://localhost:3001/ws');
  await waitForOpen(ws);

  ws.send(JSON.stringify({ action: 'subscribe', session_id: 's1' }));

  // 触发 Python 发布事件
  await redis.publish('bridge:events', JSON.stringify({
    type: 'taskUpdate',
    session_id: 's1',
    status: 'running',
  }));

  const msg = await waitForMessage(ws);
  expect(JSON.parse(msg).type).toBe('taskUpdate');
});
```

---

## 6. 性能优化点

1. **Rust JSON 解析**：使用 `serde_json::from_slice` 直接解析 bytes，避免 String 转换
2. **批量事件刷新**：Python EventProcessor 批量 flush 到 Redis（每 50ms 或 100 个事件）
3. **WebSocket 压缩**：启用 `permessage-deflate`
4. **日志采样**：高频 TextPart 事件使用 debug 级别，避免日志 IO 成为瓶颈

---

*本详细设计文档作为开发实现的直接依据，开发过程中如有调整需同步更新。*
