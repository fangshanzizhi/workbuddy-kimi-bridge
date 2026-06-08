# kimi-bridge Rust + Python + Node.js 重构方案

> **版本**: v1.0  
> **目标**: 将当前 Python 单体架构演进为高性能、可扩展、体验现代的多语言分层架构  
> **交付状态**: 设计稿，待评审后实施

---

## 1. 重构背景与目标

### 1.1 当前架构痛点

当前 kimi-bridge 是纯 Python（FastAPI + asyncio）实现，在以下方面存在瓶颈：

| 痛点 | 影响 | 期望改进 |
|------|------|---------|
| JSON 解析性能 | 高频 `TextPart` 事件下 CPU 占用高 | 由 Rust 接管协议解析 |
| 子进程稳定性 | Python 长时间运行后偶发内存增长 | Rust 无 GC，更稳定 |
| 实时推送能力 | WorkBuddy 需要轮询状态 | 增加 WebSocket 主动推送 |
| 管理体验 | 无图形化管理界面 | 增加 Web Dashboard |
| 扩展性 | 单事件循环难以水平扩展 | 核心引擎与业务层解耦 |

### 1.2 重构目标

1. **Rust Core**：高性能、高稳定性的协议引擎和进程管家
2. **Python Orchestrator**：保留业务敏捷性，负责 HTTP API、状态机、持久化
3. **Node.js Gateway**：提供 WebSocket 实时推送和现代化管理面板

---

## 2. 总体架构

```
┌──────────────────────────────────────────────────────────────────────┐
│                         上层调用方                                    │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────────────────────┐  │
│  │  WorkBuddy  │  │   Web 浏览器  │  │      VS Code 插件            │  │
│  │  (HTTP API) │  │  (Dashboard) │  │     (WebSocket)             │  │
│  └──────┬──────┘  └──────┬──────┘  └─────────────┬───────────────┘  │
└─────────┼────────────────┼───────────────────────┼──────────────────┘
          │                │                       │
          │ HTTP           │ HTTP/WebSocket        │ WebSocket
          ▼                ▼                       ▼
┌──────────────────────────────────────────────────────────────────────┐
│                    Node.js Gateway Layer                              │
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────────┐   │
│  │  WebSocket Hub  │  │  Admin Dashboard│  │   API Proxy (opt)   │   │
│  │  (实时事件推送)  │  │  (React/Next.js)│  │  (GraphQL/REST适配)  │   │
│  └────────┬────────┘  └─────────────────┘  └─────────────────────┘   │
└───────────┼──────────────────────────────────────────────────────────┘
            │ Redis Pub/Sub 或 HTTP
            ▼
┌──────────────────────────────────────────────────────────────────────┐
│                 Python Orchestrator Layer                             │
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────────┐   │
│  │   FastAPI       │  │  Task Service   │  │  Approval Service   │   │
│  │   REST API      │  │  (状态机/持久化) │  │   (审批策略)         │   │
│  └────────┬────────┘  └─────────────────┘  └─────────────────────┘   │
│           │                                                           │
│           │ gRPC / Unix Domain Socket / TCP                           │
└───────────┼───────────────────────────────────────────────────────────┘
            │
            ▼
┌──────────────────────────────────────────────────────────────────────┐
│                    Rust Core Layer (bridge-core)                      │
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────────┐   │
│  │ Process Manager │  │  Wire Protocol  │  │   Resource Monitor  │   │
│  │ (spawn/kill/    │  │  (JSON-RPC      │  │  (CPU/mem/fd采样)   │   │
│  │  signal/wait)   │  │   codec)        │  │                     │   │
│  └─────────────────┘  └─────────────────┘  └─────────────────────┘   │
│  ┌─────────────────────────────────────────────────────────────────┐  │
│  │                     Event Bus (tokio mpsc)                       │  │
│  │   将子进程事件转发给 Python Orchestrator (gRPC streaming)        │  │
│  └─────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────┘
            │
            │ stdio (JSON-RPC 2.0)
            ▼
┌──────────────────────────────────────────────────────────────────────┐
│                           kimi-cli                                    │
└──────────────────────────────────────────────────────────────────────┘
```

---

## 3. 分层详细设计

### 3.1 Rust Core Layer (`bridge-core`)

**技术栈**:
- `tokio` — 异步 runtime
- `tonic` — gRPC 服务
- `serde_json` — JSON 处理
- `sysinfo` — 进程/系统监控
- `tracing` — 结构化日志
- `clap` — CLI 参数

**模块结构**:

```
bridge-core/
├── Cargo.toml
├── src/
│   ├── main.rs
│   ├── grpc/
│   │   ├── server.rs          # gRPC 服务启动
│   │   ├── service.rs         # BridgeCore trait 实现
│   │   └── proto/
│   │       └── bridge.proto   # protobuf 定义
│   ├── process/
│   │   ├── manager.rs         # 子进程管理
│   │   ├── monitor.rs         # 资源监控采样
│   │   └── lifecycle.rs       # spawn/kill/wait/signal
│   ├── wire/
│   │   ├── protocol.rs        # JSON-RPC 编解码
│   │   ├── session.rs         # WireSession 状态机
│   │   └── events.rs          # 事件类型定义
│   ├── event_bus.rs           # 内部事件总线
│   └── config.rs              # Rust 侧配置
```

**gRPC 接口定义** (`bridge.proto`):

```protobuf
syntax = "proto3";
package bridge;

service BridgeCore {
  // 进程管理
  rpc Spawn(SpawnRequest) returns (SpawnResponse);
  rpc StopProcess(StopRequest) returns (StopResponse);
  rpc GetProcessStatus(StatusRequest) returns (ProcessStatus);
  rpc SampleProcess(SampleRequest) returns (SampleResponse);

  // Wire 协议交互
  rpc SendPrompt(SendPromptRequest) returns (stream Event);
  rpc SubmitApproval(ApprovalSubmission) returns (ApprovalResponse);

  // 事件订阅（Python 可订阅所有会话的事件）
  rpc SubscribeEvents(SubscribeRequest) returns (stream Event);
}

message SpawnRequest {
  string session_id = 1;
  string prompt = 2;
  string cli_mode = 3;       // wire / acp / agent
  string cli_path = 4;
  repeated string cli_args = 5;
  optional string cwd = 6;
  int32 timeout_sec = 7;
}

message SpawnResponse {
  string session_id = 1;
  int64 pid = 2;
  bool success = 3;
  optional string error = 4;
}

message StopRequest {
  string session_id = 1;
  bool force = 2;            // true = SIGKILL, false = SIGTERM
}

message StopResponse {
  string session_id = 1;
  bool success = 2;
  optional string error = 3;
}

message StatusRequest {
  string session_id = 1;
}

message ProcessStatus {
  string session_id = 1;
  int64 pid = 2;
  bool alive = 3;
  optional int32 exit_code = 4;
}

message SampleRequest {
  int64 pid = 1;
}

message SampleResponse {
  double cpu_percent = 1;
  double memory_mb = 2;
  double memory_percent = 3;
  optional int32 num_fds = 4;
}

message SendPromptRequest {
  string session_id = 1;
  string prompt = 2;
}

message ApprovalSubmission {
  string session_id = 1;
  string request_id = 2;
  bool approved = 3;
  string reason = 4;
}

message ApprovalResponse {
  bool success = 1;
  optional string error = 2;
}

message SubscribeRequest {
  repeated string session_ids = 1;  // 空数组表示订阅所有
}

// 统一事件类型
message Event {
  string session_id = 1;
  int64 timestamp_ms = 2;

  oneof payload {
    InitializedEvent initialized = 10;
    TextPartEvent text_part = 11;
    ApprovalRequestEvent approval_request = 12;
    StatusUpdateEvent status_update = 13;
    ProcessExitEvent process_exit = 14;
    ErrorEvent error = 15;
  }
}

message InitializedEvent {
  string protocol_version = 1;
}

message TextPartEvent {
  string text = 1;
}

message ApprovalRequestEvent {
  string request_id = 1;
  string command = 2;
  string description = 3;
}

message StatusUpdateEvent {
  string status = 1;  // running / awaiting_approval / finished / error
  optional string message = 2;
}

message ProcessExitEvent {
  int32 exit_code = 1;
  string stderr_tail = 2;
}

message ErrorEvent {
  string code = 1;
  string message = 2;
}
```

**Rust Core 的核心循环**:

```rust
// bridge-core/src/wire/session.rs（简化示意）
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::process::{Child, ChildStdin, ChildStdout};

pub struct WireSession {
    session_id: String,
    stdin: ChildStdin,
    stdout_reader: BufReader<ChildStdout>,
    event_tx: mpsc::Sender<Event>,
}

impl WireSession {
    pub async fn start(&mut self, prompt: &str) -> Result<()> {
        // 1. 发送 initialize
        self.send_jsonrpc("initialize", json!({"protocolVersion": "1.10"}), "init-1").await?;

        // 2. 等待 initialize 响应
        self.read_and_validate_init().await?;

        // 3. 发送 prompt
        self.send_jsonrpc(
            "prompt",
            json!({"content": prompt}),
            "prompt-1",
        ).await?;

        // 4. 启动 reader loop
        let session_id = self.session_id.clone();
        let event_tx = self.event_tx.clone();
        tokio::spawn(async move {
            Self::reader_loop(session_id, stdout_reader, event_tx).await;
        });

        Ok(())
    }

    async fn reader_loop(
        session_id: String,
        mut reader: BufReader<ChildStdout>,
        event_tx: mpsc::Sender<Event>,
    ) {
        let mut line = String::new();
        while reader.read_line(&mut line).await.unwrap_or(0) > 0 {
            match parse_jsonrpc(&line) {
                Ok(msg) => {
                    let event = convert_to_event(msg);
                    let _ = event_tx.send(event).await;
                }
                Err(e) => {
                    let _ = event_tx.send(Event::error(&session_id, &e.to_string())).await;
                }
            }
            line.clear();
        }

        // stdout 关闭，通知上层
        let _ = event_tx.send(Event::process_exit(&session_id, 0, "")).await;
    }
}
```

---

### 3.2 Python Orchestrator Layer (`bridge-api`)

**技术栈**:
- FastAPI
- pydantic / pydantic-settings
- grpcio + grpcio-tools
- redis-py（可选，用于 Node.js 层事件订阅）
- aiosqlite / 文件持久化

**模块结构**:

```
bridge-api/
├── main.py
├── api/
│   ├── task.py
│   ├── control.py
│   ├── monitor.py
│   └── websocket.py       # 可选：直接向 WorkBuddy 提供 WS
├── services/
│   ├── task_service.py
│   ├── approval_service.py
│   └── event_processor.py # 消费 Rust Core 事件流
├── storage/
│   └── session_store.py
├── core_client/           # gRPC 客户端
│   ├── client.py
│   └── generated/         # grpcio 生成的代码
├── config.py
└── events/                # 内部事件分发
    └── publisher.py       # Redis Pub/Sub 发布者
```

**Python 层 gRPC 客户端封装**:

```python
# bridge-api/core_client/client.py
import grpc
from typing import AsyncIterator, Optional
from .generated import bridge_pb2, bridge_pb2_grpc

class BridgeCoreClient:
    def __init__(self, addr: str = "unix:/tmp/bridge-core.sock"):
        self.channel = grpc.insecure_channel(addr)
        self.stub = bridge_pb2_grpc.BridgeCoreStub(self.channel)

    async def spawn(
        self,
        session_id: str,
        prompt: str,
        cli_mode: str = "wire",
        cli_path: str = "kimi",
        cli_args: list[str] | None = None,
        cwd: Optional[str] = None,
        timeout_sec: int = 600,
    ) -> bridge_pb2.SpawnResponse:
        req = bridge_pb2.SpawnRequest(
            session_id=session_id,
            prompt=prompt,
            cli_mode=cli_mode,
            cli_path=cli_path,
            cli_args=cli_args or [],
            cwd=cwd or "",
            timeout_sec=timeout_sec,
        )
        return await self.stub.Spawn(req)

    async def subscribe_all_events(self) -> AsyncIterator[bridge_pb2.Event]:
        """订阅所有事件，作为后台任务运行"""
        req = bridge_pb2.SubscribeRequest(session_ids=[])
        async for event in self.stub.SubscribeEvents(req):
            yield event

    async def submit_approval(
        self,
        session_id: str,
        request_id: str,
        approved: bool,
        reason: str = "",
    ) -> bridge_pb2.ApprovalResponse:
        req = bridge_pb2.ApprovalSubmission(
            session_id=session_id,
            request_id=request_id,
            approved=approved,
            reason=reason,
        )
        return await self.stub.SubmitApproval(req)
```

**事件处理器**:

```python
# bridge-api/services/event_processor.py
import asyncio
from typing import Callable
from core_client.client import BridgeCoreClient
from storage.session_store import SessionStore

class EventProcessor:
    def __init__(self, core: BridgeCoreClient, store: SessionStore):
        self.core = core
        self.store = store
        self._handlers: dict[str, Callable] = {
            "initialized": self._on_initialized,
            "text_part": self._on_text_part,
            "approval_request": self._on_approval_request,
            "status_update": self._on_status_update,
            "process_exit": self._on_process_exit,
            "error": self._on_error,
        }

    async def start(self):
        """后台任务：持续消费 Rust Core 事件"""
        async for event in self.core.subscribe_all_events():
            handler = self._handlers.get(event.WhichOneof("payload"))
            if handler:
                asyncio.create_task(handler(event))

    async def _on_approval_request(self, event):
        await self.store.update(
            event.session_id,
            status="awaiting_approval",
            pending_request={
                "id": event.approval_request.request_id,
                "command": event.approval_request.command,
                "description": event.approval_request.description,
            },
        )
        await publish_event("approval_request", event)  # 推给 Node.js

    async def _on_text_part(self, event):
        await self.store.append_output(event.session_id, event.text_part.text)

    async def _on_process_exit(self, event):
        status = "finished" if event.process_exit.exit_code == 0 else "error"
        await self.store.update(
            event.session_id,
            status=status,
            returncode=event.process_exit.exit_code,
        )
        await publish_event("process_exit", event)
```

**REST API 保持兼容**:

```python
# bridge-api/api/task.py
from fastapi import APIRouter, Request
from models import TaskCreateRequest, TaskCreateResponse

router = APIRouter()

@router.post("/task", response_model=TaskCreateResponse)
async def create_task(req: TaskCreateRequest, request: Request):
    svc = request.app.state.task_service
    return await svc.create_task(req)

# 其他接口与当前实现保持一致...
```

---

### 3.3 Node.js Gateway Layer (`bridge-gateway`)

**技术栈**:
- Next.js 14 (App Router)
- `ws` 或 Socket.io
- `ioredis`
- Tailwind CSS / shadcn/ui
- TypeScript

**模块结构**:

```
bridge-gateway/
├── app/
│   ├── page.tsx              # Dashboard 首页
│   ├── tasks/
│   │   └── [id]/page.tsx     # 任务详情页
│   ├── api/
│   │   ├── health/route.ts
│   │   └── events/route.ts   # SSE 或 WebSocket 握手
│   └── layout.tsx
├── server/
│   ├── websocket.ts          # WebSocket 服务器
│   ├── redis-subscriber.ts   # 订阅 Python 发布的事件
│   └── proxy.ts              # 转发请求到 Python FastAPI
├── components/
│   ├── TaskList.tsx
│   ├── TaskDetail.tsx
│   ├── ApprovalCard.tsx
│   └── LogViewer.tsx
├── lib/
│   └── bridge-client.ts      # 调用 Python API 的客户端
├── package.json
└── next.config.js
```

**WebSocket 服务器**:

```typescript
// bridge-gateway/server/websocket.ts
import { WebSocketServer, WebSocket } from 'ws';
import { createRedisSubscriber } from './redis-subscriber';

const wss = new WebSocketServer({ port: 3001 });
const clients = new Map<string, WebSocket>();

wss.on('connection', (ws, req) => {
  const sessionId = new URL(req.url!, `http://${req.headers.host}`).searchParams.get('session');
  if (sessionId) clients.set(sessionId, ws);

  ws.on('close', () => {
    if (sessionId) clients.delete(sessionId);
  });
});

// 订阅 Redis 事件
const subscriber = createRedisSubscriber();
subscriber.on('message', (channel: string, message: string) => {
  const event = JSON.parse(message);
  const { session_id } = event;

  // 广播给关注该 session 的客户端
  const ws = clients.get(session_id);
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(event));
  }

  // 同时广播给所有全局监听器
  clients.get('__all__')?.send(JSON.stringify(event));
});

subscriber.subscribe('bridge:events');
```

**管理面板组件**:

```tsx
// bridge-gateway/components/ApprovalCard.tsx
'use client';

import { useState } from 'react';

interface ApprovalCardProps {
  sessionId: string;
  requestId: string;
  command: string;
  description: string;
  onDecide: (approved: boolean, reason: string) => void;
}

export function ApprovalCard({ sessionId, command, description, onDecide }: ApprovalCardProps) {
  const [reason, setReason] = useState('');

  return (
    <div className="border rounded-lg p-4 bg-yellow-50">
      <h3 className="font-semibold text-yellow-900">⚠️ 工具调用审批请求</h3>
      <p className="text-sm text-gray-600 mt-1">会话: {sessionId}</p>
      <code className="block bg-gray-100 p-2 rounded mt-2 text-sm">{command}</code>
      <p className="text-sm mt-2">{description}</p>
      <input
        type="text"
        placeholder="审批理由（可选）"
        className="w-full mt-3 p-2 border rounded"
        value={reason}
        onChange={(e) => setReason(e.target.value)}
      />
      <div className="flex gap-2 mt-3">
        <button
          className="px-4 py-2 bg-green-600 text-white rounded"
          onClick={() => onDecide(true, reason)}
        >
          批准
        </button>
        <button
          className="px-4 py-2 bg-red-600 text-white rounded"
          onClick={() => onDecide(false, reason)}
        >
          拒绝
        </button>
      </div>
    </div>
  );
}
```

---

## 4. 数据流转图

### 4.1 任务创建流程

```
WorkBuddy
    │ POST /task {prompt, session_id}
    ▼
Python FastAPI ──验证──┐
    │                  │
    ▼                  │
gRPC Spawn ────────────┤ 创建 TaskInfo 并持久化
    │                  │
    ▼                  │
Rust Core ──启动子进程─┘
    │
    ▼
kimi-cli
```

### 4.2 事件推送流程

```
kimi-cli stdout
    │ JSON-RPC
    ▼
Rust Core 解析事件
    │
    ▼
gRPC stream Event
    │
    ▼
Python EventProcessor 更新状态
    │
    ├──► Redis Pub/Sub "bridge:events"
    │
    ▼
Node.js WebSocket Server
    │
    ▼
Web 浏览器 / WorkBuddy 实时收到事件
```

### 4.3 审批流程

```
Web 浏览器用户
    │ 点击「批准」
    ▼
Node.js Dashboard
    │ POST /task/{sid}/approve
    ▼
Python FastAPI
    │ gRPC SubmitApproval
    ▼
Rust Core
    │ 向 kimi-cli stdin 写入 approval response
    ▼
kimi-cli 继续执行
```

---

## 5. 部署方案

### 5.1 极简模式（默认）

只启动 Rust Core + Python，不启动 Node.js Gateway。WorkBuddy 直接调用 Python FastAPI。

```bash
# Terminal 1
./bridge-core --listen unix:/tmp/bridge-core.sock

# Terminal 2
python bridge-api/main.py --core-addr unix:/tmp/bridge-core.sock
```

### 5.2 完整模式

启动全部三层，包含 WebSocket 和管理面板。

```bash
# Terminal 1: Rust Core
./bridge-core --listen unix:/tmp/bridge-core.sock

# Terminal 2: Redis（事件总线）
redis-server

# Terminal 3: Python API
python bridge-api/main.py \
  --core-addr unix:/tmp/bridge-core.sock \
  --redis-url redis://localhost:6379/0

# Terminal 4: Node.js Gateway
 cd bridge-gateway
 npm run dev
```

### 5.3 Docker Compose 部署

```yaml
# docker-compose.yml
version: '3.8'

services:
  bridge-core:
    build: ./bridge-core
    volumes:
      - /tmp/bridge-core.sock:/tmp/bridge-core.sock
    environment:
      - RUST_LOG=info

  bridge-api:
    build: ./bridge-api
    ports:
      - "8742:8742"
    environment:
      - BRIDGE_CORE_ADDR=unix:/tmp/bridge-core.sock
      - REDIS_URL=redis://redis:6379/0
    volumes:
      - /tmp/bridge-core.sock:/tmp/bridge-core.sock
    depends_on:
      - bridge-core
      - redis

  redis:
    image: redis:7-alpine

  bridge-gateway:
    build: ./bridge-gateway
    ports:
      - "3000:3000"
      - "3001:3001"
    environment:
      - BRIDGE_API_URL=http://bridge-api:8742
      - REDIS_URL=redis://redis:6379/0
    depends_on:
      - bridge-api
      - redis
```

---

## 6. 迁移路径（推荐）

### Phase 1: 提取 Rust Core（3 周）

1. 定义 `bridge.proto` 接口
2. 实现 `ProcessManager`（spawn/kill/wait）
3. 实现 `WireProtocol`（JSON-RPC 编解码）
4. 实现 `WireSession` 状态机
5. 实现 `BridgeCore` gRPC 服务
6. 单元测试覆盖 Rust Core

### Phase 2: Python 适配 gRPC（1 周）

1. 生成 Python gRPC 客户端代码
2. 将 `services/task_service.py` 中的 subprocess 调用改为 gRPC 调用
3. 将 `services/approval_service.py` 中的 approval 提交改为 gRPC 调用
4. 将事件消费从直接监听 stdout 改为订阅 gRPC stream
5. 保持 REST API 不变，确保 WorkBuddy 无感知迁移

### Phase 3: 增加事件总线（1 周）

1. 在 Python 层集成 Redis Pub/Sub
2. 定义事件消息格式
3. 确保所有状态变更都发布事件

### Phase 4: Node.js Gateway（2 周）

1. 搭建 Next.js 项目
2. 实现 WebSocket 服务器
3. 实现 Redis 订阅者
4. 开发 Dashboard UI（任务列表、详情、日志、审批）
5. 实现 API Proxy（可选）

### Phase 5: 集成测试 & 性能基准（1 周）

1. 端到端测试覆盖完整链路
2. 对比 Python 单体 vs 混合架构的性能
3. 调优 gRPC buffer 大小、WebSocket 心跳等

**总工期估计**: **8 周**（2 人全职）

---

## 7. 接口兼容性保证

重构后的 Python FastAPI 层**保持与当前完全一致的 REST API**：

| 方法 | 路径 | 兼容性 |
|------|------|--------|
| POST | `/task` | ✅ 完全一致 |
| GET | `/task/{sid}` | ✅ 完全一致 |
| GET | `/task/{sid}/logs` | ✅ 完全一致 |
| POST | `/task/{sid}/stop` | ✅ 完全一致 |
| POST | `/task/{sid}/approve` | ✅ 完全一致 |
| GET | `/tasks` | ✅ 完全一致 |
| GET | `/health` | ✅ 完全一致 |
| GET | `/metrics` | ✅ 完全一致 |

这意味着 WorkBuddy 侧**不需要任何修改**即可接入重构后的系统。

---

## 8. 预期收益

| 指标 | 当前 Python | 重构后 | 预期提升 |
|------|------------|--------|---------|
| JSON 解析延迟 | ~20ms/MB | ~4ms/MB | **5x** |
| 内存占用（idle） | ~80MB | ~25MB | **3x** |
| 子进程崩溃恢复 | Python GC 延迟 | Rust 即时 | **显著** |
| 实时状态推送 | 轮询 1~3s | WebSocket 毫秒级 | **质的飞跃** |
| 管理体验 | 无 | Web Dashboard | **新增** |
| 部署复杂度 | 单一进程 | 2~3 进程 | 增加 |
| 开发维护成本 | 低 | 中 | 增加 |

---

## 9. 风险与缓解

| 风险 | 影响 | 缓解措施 |
|------|------|---------|
| Rust Core 开发周期长 | 延误交付 | 先实现最小可用版本，再迭代优化 |
| gRPC 调试复杂 | 定位问题困难 | 增加结构化日志（tracing），保持 REST API 层可独立测试 |
| 多进程部署复杂 | 运维成本上升 | 提供 Docker Compose + systemd 单元文件 |
| 团队技能门槛 | Rust 学习曲线 | 安排 1~2 名工程师专职负责 Rust Core |
| 事件顺序问题 | WebSocket 乱序 | Redis Stream 替代 Pub/Sub，或使用事件 ID 客户端重排 |

---

## 10. 总结

这套重构方案的核心是**"分层解耦、扬长避短"**：

- **Rust Core** 做性能敏感、稳定性要求高的底层工作
- **Python Orchestrator** 做业务变化快、需要丰富生态的中层工作
- **Node.js Gateway** 做用户体验、实时交互、管理界面的上层工作

对于 kimi-bridge 这个特定场景，这是一套**面向生产级、长期演进**的架构设计。如果当前阶段资源有限，也可以先从 **Phase 1 + Phase 2** 开始（只做 Rust Core + Python 适配），Node.js Gateway 作为未来扩展项延后实施。
