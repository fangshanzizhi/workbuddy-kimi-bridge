# kimi-bridge v2.0 系统设计方案

> **版本**: v1.0  
> **日期**: 2026-06-07  
> **目标**: 定义 Rust + Python + Node.js 分层架构的高层设计

---

## 1. 设计原则

1. **单一职责**：每层只负责自己最擅长的领域
2. **向后兼容**：Python REST API 与 v1.0 完全一致
3. **可独立部署**：Rust Core 和 Python 必须能单独运行，Node.js 可选
4. **高性能 IPC**：同机通信优先使用 Unix Domain Socket + gRPC
5. **可观测**：每层都输出结构化日志

---

## 2. 部署拓扑

```
┌────────────────────────────────────────────────────────────────┐
│                         外部用户                               │
│  ┌──────────┐  ┌──────────┐  ┌─────────────────────────────┐  │
│  │ WorkBuddy│  │ 浏览器    │  │     VS Code / 其他插件       │  │
│  │ HTTP     │  │ HTTP/WS  │  │         WebSocket           │  │
│  └────┬─────┘  └────┬─────┘  └─────────────┬───────────────┘  │
└───────┼─────────────┼──────────────────────┼──────────────────┘
        │             │                      │
        │ HTTP        │ HTTP/WebSocket       │ WebSocket
        ▼             ▼                      ▼
┌────────────────────────────────────────────────────────────────┐
│  Node.js Gateway（可选）                                        │
│  - Next.js 14 App Router                                       │
│  - WebSocket 服务器 (ws@8)                                     │
│  - Redis 订阅者                                                │
│  - 端口: 3000 (HTTP), 3001 (WebSocket)                         │
└────────────────────────┬───────────────────────────────────────┘
                         │ Redis Pub/Sub + HTTP Proxy
┌────────────────────────▼───────────────────────────────────────┐
│  Python Orchestrator                                           │
│  - FastAPI 0.110+                                              │
│  - gRPC 客户端 (grpcio)                                        │
│  - Redis 发布者                                                │
│  - SessionStore JSON 持久化                                    │
│  - 端口: 8742 (HTTP)                                           │
└────────────────────────┬───────────────────────────────────────┘
                         │ gRPC / Unix Domain Socket
┌────────────────────────▼───────────────────────────────────────┐
│  Rust Core (bridge-core)                                       │
│  - tokio 1.37+                                                 │
│  - tonic (gRPC)                                                │
│  - serde_json                                                  │
│  - sysinfo                                                     │
│  - 监听: /tmp/bridge-core.sock (默认)                          │
└────────────────────────────────────────────────────────────────┘
            │
            │ stdin/stdout (JSON-RPC 2.0)
            ▼
┌────────────────────────────────────────────────────────────────┐
│                           kimi-cli                             │
└────────────────────────────────────────────────────────────────┘
```

---

## 3. 模块划分

### 3.1 Rust Core 模块

```
bridge-core/
├── src/
│   ├── main.rs              # 入口：启动 gRPC server
│   ├── config.rs            # CLI 参数、环境变量
│   ├── grpc/
│   │   ├── server.rs        # gRPC server 启动
│   │   ├── service.rs       # BridgeCore trait 实现
│   │   └── proto/
│   │       └── bridge.proto # protobuf 接口定义
│   ├── process/
│   │   ├── manager.rs       # 子进程启动/终止/查询
│   │   ├── monitor.rs       # CPU/内存/句柄采样
│   │   └── lifecycle.rs     # spawn/kill/wait/signal 封装
│   ├── wire/
│   │   ├── protocol.rs      # JSON-RPC 编解码
│   │   ├── session.rs       # WireSession 状态机
│   │   └── events.rs        # 事件类型与转换
│   └── event_bus.rs         # tokio mpsc 内部事件总线
```

### 3.2 Python Orchestrator 模块

```
bridge-api/
├── main.py                  # FastAPI 应用工厂
├── config.py                # BridgeConfig (pydantic-settings)
├── api/
│   ├── task.py              # /task 相关接口
│   ├── control.py           # /stop /approve
│   ├── monitor.py           # /health /metrics
│   └── websocket.py         # 可选：直接向客户端暴露 WS
├── services/
│   ├── task_service.py      # 任务生命周期
│   ├── approval_service.py  # 审批状态机
│   └── event_processor.py   # 消费 Rust Core 事件流
├── core_client/
│   ├── client.py            # BridgeCore gRPC 客户端封装
│   └── generated/           # grpcio 生成代码
├── storage/
│   └── session_store.py     # 内存 + JSON 持久化
└── events/
    └── publisher.py         # Redis Pub/Sub 发布者
```

### 3.3 Node.js Gateway 模块

```
bridge-gateway/
├── app/
│   ├── page.tsx             # Dashboard 首页
│   ├── layout.tsx
│   ├── tasks/
│   │   └── page.tsx         # 任务列表
│   ├── tasks/[id]/
│   │   └── page.tsx         # 任务详情
│   └── api/
│       └── proxy/
│           └── route.ts     # 转发 API 到 Python
├── server/
│   ├── websocket.ts         # WebSocket 服务器
│   ├── redis-subscriber.ts  # Redis 订阅
│   └── proxy.ts             # API 代理
├── components/
│   ├── TaskList.tsx
│   ├── TaskDetail.tsx
│   ├── ApprovalCard.tsx
│   └── LogViewer.tsx
└── lib/
    └── bridge-client.ts     # 调用 Python API 的客户端
```

---

## 4. 接口设计

### 4.1 Rust Core gRPC 接口

详见 `bridge-core/src/grpc/proto/bridge.proto`，核心方法：

| 方法 | 输入 | 输出 | 说明 |
|------|------|------|------|
| Spawn | session_id, prompt, cli_mode, cli_path, cli_args, cwd, timeout_sec | pid, success, error | 启动子进程 |
| StopProcess | session_id, force | success, error | 终止子进程 |
| GetProcessStatus | session_id | pid, alive, exit_code | 查询状态 |
| SampleProcess | pid | cpu_percent, memory_mb, memory_percent, num_fds | 采样资源 |
| SendPrompt | session_id, prompt | stream<Event> | 发送 prompt 并订阅事件 |
| SubmitApproval | session_id, request_id, approved, reason | success, error | 提交审批 |
| SubscribeEvents | session_ids[] | stream<Event> | 订阅事件 |

### 4.2 Python REST API

与 v1.0 完全一致，保持向后兼容：

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/task` | 创建任务 |
| GET | `/task/{sid}` | 查询任务 |
| GET | `/task/{sid}/logs` | 拉取日志 |
| POST | `/task/{sid}/stop` | 停止任务 |
| POST | `/task/{sid}/approve` | 提交审批 |
| GET | `/tasks` | 任务列表 |
| GET | `/health` | 健康检查 |
| GET | `/metrics` | Prometheus 指标 |

### 4.3 Node.js WebSocket 协议

连接: `ws://localhost:3001/ws?session={session_id}`

客户端消息：

```json
{"action": "subscribe", "session_id": "s1"}
{"action": "unsubscribe", "session_id": "s1"}
{"action": "approve", "session_id": "s1", "request_id": "r1", "approved": true, "reason": "ok"}
```

服务器消息：

```json
{"type": "taskUpdate", "session_id": "s1", "status": "running", "output_preview": "..."}
{"type": "approvalRequest", "session_id": "s1", "request_id": "r1", "command": "ls", "description": "..."}
{"type": "processExit", "session_id": "s1", "exit_code": 0}
```

---

## 5. 数据流设计

### 5.1 任务创建

1. WorkBuddy `POST /task` → Python FastAPI
2. Python 生成 `TaskInfo`，校验并发
3. Python `gRPC Spawn` → Rust Core
4. Rust Core `spawn` kimi-cli 子进程
5. Rust Core 完成 Wire handshake
6. Rust Core `SendPrompt` 发送 prompt
7. Rust Core 返回 `SpawnResponse` 给 Python
8. Python 返回 200 给 WorkBuddy

### 5.2 事件推送

1. kimi-cli stdout 输出 JSON-RPC 消息
2. Rust Core 解析为内部事件
3. Rust Core 通过 gRPC stream 发送给 Python
4. Python 更新 `SessionStore`
5. Python 发布事件到 Redis `bridge:events`
6. Node.js Gateway 订阅 Redis
7. Node.js Gateway 通过 WebSocket 推送给浏览器

### 5.3 审批流程

1. kimi-cli 发送 `ApprovalRequest`
2. Rust Core 转发给 Python
3. Python 更新任务状态为 `awaiting_approval`
4. Python 发布 Redis 事件
5. Node.js Dashboard 显示审批卡片
6. 用户点击「批准」
7. Node.js 调用 Python `POST /approve`
8. Python `gRPC SubmitApproval` → Rust Core
9. Rust Core 向 kimi-cli stdin 写入 approval response
10. kimi-cli 继续执行

---

## 6. 存储设计

Python 层维护 `SessionStore`，数据结构保持与 v1.0 一致：

```json
{
  "version": "2.0",
  "saved_at": 1717756800.0,
  "sessions": [
    {
      "session_id": "s1",
      "status": "running",
      "pid": 12345,
      "prompt": "hello",
      "output_buffer": "output...",
      "output_truncated": false,
      "pending_request": null,
      "tool_calls_count": 0,
      "returncode": null,
      "error_message": null,
      "timeout": 600,
      "created_at": 1717756700.0,
      "started_at": 1717756701.0,
      "finished_at": null
    }
  ]
}
```

---

## 7. 部署模式

### 7.1 极简模式

只启动 Rust Core + Python，适合 WorkBuddy 直接集成。

```bash
./bridge-core --listen unix:/tmp/bridge-core.sock
python bridge-api/main.py
```

### 7.2 完整模式

启动全部三层 + Redis。

```bash
docker-compose -f deploy/docker-compose.yml up
```

### 7.3 开发模式

Rust Core 单独编译运行，Python 热重载，Node.js dev server。

```bash
# Terminal 1
cd bridge-core && cargo run -- --listen tcp:127.0.0.1:50051

# Terminal 2
cd bridge-api && python main.py --core-addr tcp:127.0.0.1:50051

# Terminal 3
cd bridge-gateway && npm run dev
```

---

## 8. 非功能设计

### 8.1 性能目标

| 指标 | 目标 |
|------|------|
| JSON 解析延迟（1MB） | < 5ms |
| Rust Core 内存占用（idle） | < 30MB |
| WebSocket 推送延迟 | < 100ms |
| gRPC 调用延迟（同机 UDS） | < 1ms |

### 8.2 可靠性

- Rust Core 崩溃不影响 Python 层持久化数据
- Python 层崩溃后 Rust Core 继续运行子进程，重启 Python 可重新订阅事件
- 所有异常都有结构化日志
- 进程退出时保证资源释放

### 8.3 安全性

- gRPC Unix Domain Socket 文件权限 `0o600`
- Python REST API 保持 v1.0 的 token 认证
- Node.js Gateway 不对公网暴露

---

## 9. 迁移策略

1. **并行开发**：新架构在 `bridge-v2/` 目录开发，不影响 v1.0 运行
2. **API 兼容测试**：使用 v1.0 的 `tests/` 验证 Python Orchestrator
3. **灰度切换**：通过环境变量 `BRIDGE_V2=1` 启用新架构
4. **完整替换**：v2.0 稳定后删除 v1.0 代码

---

*本设计文档作为重构的架构基线，详细实现请参考 `detailed_design.md`。*
