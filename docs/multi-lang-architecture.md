# kimi-bridge 多语言混合架构设计方案

> 探讨 Python + Rust + Node.js 协同设计 kimi-bridge 的可行方案、分层职责与 trade-off。

---

## 1. 核心思想

**没有一门语言能同时做到最好：**

| 语言 | 最强领域 | 最弱领域 |
|------|---------|---------|
| **Python** | 业务编排、快速迭代、丰富生态 | 性能、内存占用、GIL |
| **Rust** | 高性能系统编程、内存安全、子进程管理 | 开发速度、学习曲线 |
| **Node.js** | 前端一致性、实时推送、HTTP 高并发 | CPU 密集型任务、系统级操作 |

**混合架构的核心原则**：

> 让每种语言做自己最擅长的事，通过高性能 IPC（gRPC / Unix Domain Socket / 共享内存）连接。

---

## 2. 推荐方案：三层混合架构

```
┌─────────────────────────────────────────────────────────────┐
│  Layer 3: Node.js Gateway & Dashboard（接入层）              │
│  - WebSocket 实时推送                                        │
│  - 管理面板 / 审批 UI                                        │
│  - 可选：对外暴露 GraphQL                                    │
└───────────────────────┬─────────────────────────────────────┘
                        │ HTTP / WebSocket
┌───────────────────────▼─────────────────────────────────────┐
│  Layer 2: Python Orchestrator（编排层）                      │
│  - FastAPI HTTP API                                          │
│  - 任务状态机 / 审批策略 / 持久化                             │
│  - 配置管理（pydantic-settings）                             │
│  - 通过 gRPC/UDS 调用 Rust Core                              │
└───────────────────────┬─────────────────────────────────────┘
                        │ gRPC / Unix Domain Socket
┌───────────────────────▼─────────────────────────────────────┐
│  Layer 1: Rust Protocol Engine（核心引擎层）                 │
│  - 启动/管理 kimi-cli 子进程                                 │
│  - Wire 协议（JSON-RPC）编解码                               │
│  - 实时 stdio 读写 + 事件流转发                              │
│  - 资源采样（CPU/内存/句柄）                                 │
│  - 进程保活、僵尸清理、信号处理                               │
└─────────────────────────────────────────────────────────────┘
```

---

## 3. 各层详细设计

### Layer 1: Rust Protocol Engine（核心引擎）

**职责**：所有与性能和稳定性直接相关的底层工作。

```rust
// 示意：Rust Core 暴露的 gRPC 服务定义
service BridgeCore {
    rpc Spawn(SpawnRequest) returns (SpawnResponse);
    rpc SendPrompt(SendPromptRequest) returns (stream Event);
    rpc SubmitApproval(ApprovalRequest) returns (ApprovalResponse);
    rpc StopProcess(StopRequest) returns (StopResponse);
    rpc SampleProcess(SampleRequest) returns (SampleResponse);
}

message Event {
    oneof payload {
        TextPart text = 1;
        ApprovalRequest approval = 2;
        StatusUpdate status = 3;
        ErrorEvent error = 4;
    }
}
```

**Rust 优势在这个层级的体现**：

1. **`tokio::process` + `tokio::io::AsyncBufRead`**：比 Python asyncio 更高效的 stdio 处理
2. **`serde_json`**：JSON-RPC 解析比 Python `json` 模块快 10~50 倍
3. **零成本抽象**：事件分发、buffer 管理无 GC 暂停
4. **单二进制部署**：`bridge-core` 编译为一个可执行文件，Python 层直接调用

**关键 crate 选择**：

| 功能 | crate |
|------|-------|
| 异步 runtime | `tokio` |
| gRPC 服务 | `tonic` |
| JSON 处理 | `serde_json` |
| 进程监控 | `sysinfo` |
| 日志 | `tracing` + `tracing-subscriber` |

---

### Layer 2: Python Orchestrator（编排层）

**职责**：业务逻辑、HTTP API、状态持久化、审批策略。

```python
# 示意：Python 层通过 gRPC 调用 Rust Core
import grpc
from bridge_core_pb2 import SpawnRequest
from bridge_core_pb2_grpc import BridgeCoreStub

class TaskService:
    def __init__(self, core_addr: str = "unix:/tmp/bridge-core.sock"):
        channel = grpc.insecure_channel(core_addr)
        self.core = BridgeCoreStub(channel)

    async def create_task(self, req: TaskCreateRequest) -> TaskInfo:
        # 1. 业务校验（并发数、session_id 冲突等）
        await self._validate(req)

        # 2. 调用 Rust Core 启动子进程
        resp = self.core.Spawn(SpawnRequest(
            session_id=req.session_id,
            prompt=req.prompt,
            cli_mode=self.config.cli_mode,
        ))

        # 3. 创建 TaskInfo 并持久化
        task = TaskInfo(session_id=req.session_id, pid=resp.pid, ...)
        await self.store.create(task)

        # 4. 启动后台协程：订阅 Rust Core 的事件流
        asyncio.create_task(self._event_consumer(req.session_id))

        return task

    async def _event_consumer(self, session_id: str):
        """消费 Rust Core 转发的事件流"""
        for event in self.core.SendPrompt(SendPromptRequest(session_id=session_id)):
            if event.HasField("text"):
                await self._append_output(session_id, event.text.text)
            elif event.HasField("approval"):
                await self._enter_approval(session_id, event.approval)
            elif event.HasField("error"):
                await self._handle_error(session_id, event.error)
```

**Python 在这个层级的不可替代性**：

1. **pydantic / pydantic-settings**：请求体验证、配置管理仍是一流
2. **FastAPI**：OpenAPI 自动生成、依赖注入、中间件生态
3. **审批策略可配置性**：YAML/代码策略引擎，Python 更易写规则
4. **快速迭代**：业务变化不需要重新编译 Rust

---

### Layer 3: Node.js Gateway & Dashboard（接入层）

**职责**：WebSocket 实时推送、管理面板、可选的对外协议适配。

```typescript
// 示意：Node.js WebSocket 服务器
import { WebSocketServer } from 'ws';
import express from 'express';

const app = express();
const wss = new WebSocketServer({ port: 3000 });

// 订阅 Python 层的任务事件（通过 Redis Pub/Sub 或直接轮询）
wss.on('connection', (ws) => {
  const eventSource = subscribeToBridgeEvents();

  eventSource.on('taskUpdate', (update) => {
    ws.send(JSON.stringify({
      type: 'taskUpdate',
      sessionId: update.session_id,
      status: update.status,
      output: update.output_preview,
    }));
  });

  eventSource.on('approvalRequest', (req) => {
    ws.send(JSON.stringify({
      type: 'approvalRequest',
      sessionId: req.session_id,
      command: req.command,
      description: req.description,
    }));
  });
});

// 管理面板 REST API
app.get('/dashboard/tasks', async (req, res) => {
  const tasks = await fetchFromPythonBridge('/tasks');
  res.json(tasks);
});
```

**Node.js 在这个层级的价值**：

1. **前端一致性**：管理面板用 React/Next.js，API 也用 Node.js，类型共享
2. **WebSocket 实时推送**：Node.js 的 `ws` + `EventEmitter` 模式非常自然
3. **高并发短连接**：如果未来有多个客户端同时查看任务状态，Node.js 的 HTTP 吞吐优于 Python

**注意**：这一层是**可选的**。如果 WorkBuddy 直接调用 Python FastAPI，可以不部署 Node.js 层。

---

## 4. 进程间通信（IPC）选择

| IPC 方案 | 延迟 | 复杂度 | 适用场景 |
|---------|------|--------|---------|
| **Unix Domain Socket + gRPC** | 极低 | 中 | 推荐方案，同机进程通信首选 |
| **TCP localhost + gRPC** | 低 | 中 | Windows 环境替代 UDS |
| **共享内存** | 最低 | 高 | 高频大数据传输，过度设计 |
| **Redis Pub/Sub** | 中 | 低 | Node.js 层订阅事件时最方便 |
| **HTTP/REST** | 中 | 低 | 调试方便，但性能不如 gRPC |

**推荐组合**：

- **Rust Core ↔ Python**：Unix Domain Socket + gRPC（双向流）
- **Python ↔ Node.js**：HTTP REST + Redis Pub/Sub（事件广播）

---

## 5. 数据流示例

### 场景：用户发送 "帮我写个爬虫"

```
用户（浏览器/QQ）
    │
    ▼
Node.js Dashboard / WorkBuddy
    │ ① 转发 prompt 到 Python FastAPI
    ▼
Python Orchestrator
    │ ② 生成 session_id，校验并发
    │ ③ gRPC Spawn → Rust Core
    ▼
Rust Protocol Engine
    │ ④ 启动 kimi-cli 子进程
    │ ⑤ Wire 协议握手（JSON-RPC）
    ▼
kimi-cli
    │ ⑥ AI 推理，请求执行 curl
    ▲
    │ ⑦ ApprovalRequest 事件
Rust Core
    │ ⑧ gRPC 流转发到 Python
    ▼
Python Orchestrator
    │ ⑨ 状态更新为 awaiting_approval
    │ ⑩ Redis 发布事件
    ▼
Node.js Dashboard
    │ ⑪ WebSocket 推送审批卡片到用户界面
    ▼
用户点击「拒绝」
    │ ⑫ Node.js → Python POST /approve
    ▼
Python → Rust Core SubmitApproval(rejected)
    ▼
kimi-cli 收到拒绝，调整方案
    │
    ▼
任务结束，Python 拉取最终日志返回
```

---

## 6. 混合架构的 Trade-off

### 优势

| 优势 | 说明 |
|------|------|
| **性能最优** | Rust 处理协议，彻底消除 Python 的 GIL 和 JSON 性能瓶颈 |
| **业务灵活** | Python 负责变化快的业务逻辑，无需每次编译 |
| **体验现代** | Node.js 层可以做出漂亮的 WebSocket 实时管理界面 |
| **稳定性高** | Rust Core 崩溃不会直接影响 Python HTTP API；可独立重启 |
| **团队分工清晰** | 系统工程师写 Rust，后端工程师写 Python，前端工程师写 Node.js |

### 劣势

| 劣势 | 说明 |
|------|------|
| **部署复杂度翻倍** | 需要同时部署 2~3 个进程，配置管理更复杂 |
| **调试链路变长** | 一个问题可能涉及 Rust → gRPC → Python → Redis → Node.js 全链路 |
| **接口契约成本** | Rust/Python/Node.js 三端需要维护 proto / OpenAPI / 类型定义 |
| **版本同步困难** | Rust Core 升级后，Python 和 Node.js 客户端需同步更新 |
| **本地守护进程过重** | 原本一个 Python 进程就能跑，现在变成 3 个进程 + Redis |

---

## 7. 渐进式迁移路径

如果当前 Python 实现已经稳定，不必一次性重写，建议按以下路径演进：

### Phase 1: Python 单体（当前状态）

- 全部逻辑在 Python 中
- 通过 profiling 识别性能瓶颈（通常是 JSON 解析和 stdio 读写）

### Phase 2: Rust 扩展模块

- 用 **PyO3 + maturin** 将 Wire 协议解析器写成 Python 扩展
- Python 层仍然主导业务，但 JSON-RPC 编解码交给 Rust

```python
# Phase 2 示意
from bridge_core_rust import decode_wire_message, encode_wire_message

raw = await reader.readline()
msg = decode_wire_message(raw)  # Rust 加速
```

### Phase 3: Rust 独立进程 + gRPC

- 将子进程管理和事件流完全下沉到 Rust Core
- Python 通过 gRPC 调用，保留 HTTP API 和业务逻辑

### Phase 4: Node.js 接入层（可选）

- 当需要 WebSocket 管理面板或高并发外部接入时，增加 Node.js Gateway

---

## 8. 最小可行混合方案（MVP）

如果不想引入过多复杂度，最简单的混合方式是：

```
Python FastAPI（主框架，保留全部业务）
    │
    ├── PyO3 Rust 扩展模块：加速 Wire 协议 JSON 解析
    │
    └── 可选：Node.js 独立管理面板（只读展示，不侵入核心链路）
```

**这个方案的优点**：

- 保持单一部署单元（主要还是 Python 进程）
- 性能瓶颈（JSON 解析）得到 Rust 加速
- Node.js 层完全可选，不影响核心功能
- 开发团队不需要同时掌握三门语言的全栈能力

---

## 9. 总结

| 方案 | 复杂度 | 性能 | 适用阶段 |
|------|--------|------|---------|
| **纯 Python** | ⭐ | ⭐⭐ | MVP / 内部工具 |
| **Python + Rust PyO3 扩展** | ⭐⭐ | ⭐⭐⭐⭐ | 需要提升协议性能，但不想拆分进程 |
| **Python + Rust Core + gRPC** | ⭐⭐⭐ | ⭐⭐⭐⭐⭐ | 生产级 daemon，长期稳定运行 |
| **Python + Rust + Node.js 三层** | ⭐⭐⭐⭐ | ⭐⭐⭐⭐⭐ | 大型企业级部署，需要 Web 管理面板 |

**最终建议**：

- 如果目标是**快速交付**：维持当前纯 Python 实现。
- 如果目标是**性能提升但控制复杂度**：走 **Python + Rust PyO3 扩展** 路线。
- 如果目标是**下一代生产级架构**：采用 **Rust Core + Python Orchestrator + 可选 Node.js Gateway** 的三层架构。
