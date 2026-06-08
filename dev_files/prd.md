# kimi-bridge 需求文档

> **版本**: v1.0  
> **日期**: 2026-06-04  
> **目标读者**: kimi-cli 开发团队 / WorkBuddy 集成开发者  
> **状态**: 需求评审稿

---

## 1. 项目概述

### 1.1 背景与场景

在本地 AI Agent 生态中，**kimi-cli** 作为核心推理与执行引擎，通过 `kimi --wire` 暴露底层 Wire 协议（JSON-RPC 2.0 over stdin/stdout）。然而，该协议面向进程间通信设计，无法被外部框架（如腾讯 WorkBuddy、其他本地 Agent 调度器）直接消费。

**kimi-bridge** 是一个本地守护进程（Daemon），负责将 kimi-cli 的 Wire 协议封装为 **HTTP API**，使上层 Agent 框架能够通过标准 HTTP 调用实现：
- 向 kimi-cli 投递任务（Prompt）
- 实时监控任务执行状态与资源占用
- 控制任务生命周期（暂停、恢复、终止）
- 审批或自动放行 kimi-cli 的工具调用请求

### 1.2 产品定位

| 维度 | 定位 |
|------|------|
| **角色** | kimi-cli 的「协议适配层」与「进程管家」 |
| **边界** | 不替代 kimi-cli 的推理能力；不替代 WorkBuddy 的调度能力；只做协议翻译与进程托管 |
| **部署形态** | 本地常驻守护进程（127.0.0.1:8742），不暴露公网 |
| **通信范式** | 上层 → HTTP → bridge → Wire(JSON-RPC) → kimi-cli(stdio) |

### 1.3 核心价值

1. **解耦**: 上层框架无需理解 Wire 协议细节，只需调用 RESTful API。
2. **可观测**: 将 kimi-cli 黑盒执行过程（AI 思考流、工具调用、Token 消耗）转化为结构化监控数据。
3. **可控制**: 支持对 kimi-cli 的工具调用进行人工审批或策略自动审批，防止高危操作。
4. **可托管**: 管理 kimi-cli 子进程生命周期，防止僵尸进程、内存泄漏、无限阻塞。

---

## 2. 目标使用者

| 使用者 | 使用方式 | 关注点 |
|--------|----------|--------|
| **WorkBuddy Claw 开发者** | 通过 HTTP API 调用 bridge | 接口稳定性、延迟、错误码规范 |
| **kimi-cli 终端用户** | 间接使用（通过上层框架） | 任务是否成功、输出是否完整 |
| **kimi-cli 开发团队** | 维护 Wire 协议兼容性 | 协议版本演进、字段变更通知 |
| **本地 Agent 生态开发者** | 集成 bridge 到自己的调度系统 | 文档完整性、SDK 可用性 |

---

## 3. 系统架构

### 3.1 部署拓扑

```
┌─────────────────┐
│   QQ 手机端      │  ── 用户发指令
└────────┬────────┘
         │
┌────────▼────────┐
│   QQ Bot 平台    │  ── Webhook 投递
└────────┬────────┘
         │
┌────────▼────────┐
│   WorkBuddy      │  ── 意图解析、任务调度
│   (本地进程)     │
└────────┬────────┘
         │ HTTP (127.0.0.1:8742)
┌────────▼────────┐
│  kimi-bridge     │  ── 协议适配、进程管理、监控采集
│  (本需求文档)    │
└────────┬────────┘
         │ stdin/stdout (JSON-RPC 2.0)
┌────────▼────────┐
│  kimi-cli        │  ── AI 推理、工具执行、文件操作
│  --wire          │
└─────────────────┘
```

### 3.2 内部模块划分

```
kimi-bridge/
├── api/                  # HTTP 服务层 (FastAPI/Flask)
│   ├── task.py           # 任务管理接口
│   ├── control.py        # 控制接口（停止、审批）
│   └── monitor.py        # 监控查询接口
├── wire/                 # Wire 协议引擎
│   ├── protocol.py       # JSON-RPC 编解码
│   ├── session.py        # 会话状态机
│   └── handler.py        # 事件分发与审批逻辑
├── process/              # 进程管理
│   ├── manager.py        # subprocess 生命周期
│   └── watchdog.py       # 超时、僵尸检测、资源采样
├── storage/              # 本地状态存储
│   └── session_store.py  # 内存 + 可选持久化
└── config.py             # 配置中心
```

---

## 4. 功能需求

### 4.1 任务管理（Task Lifecycle）

#### FR-001: 任务启动
- **描述**: 接收上层 HTTP 请求，启动一个 `kimi --wire` 子进程，并发送初始化握手与 Prompt。
- **输入**: `POST /task`
  ```json
  {
    "prompt": "分析中富电路基本面",
    "session_id": "wb-001",          // 可选，默认自动生成
    "timeout": 600,                 // 可选，默认 600 秒
    "auto_approve": true,            // 可选，默认 true
    "cwd": "~/kimi-workspace"        // 可选，工作目录
  }
  ```
- **输出**:
  ```json
  {
    "session_id": "wb-001",
    "status": "started",
    "pid": 38421
  }
  ```
- **异常**: 同 session_id 已有运行中任务时返回 `409 Conflict`。

#### FR-002: 状态查询
- **描述**: 查询指定任务的实时状态、资源占用、输出缓冲。
- **输入**: `GET /task/{session_id}`
- **输出**:
  ```json
  {
    "session_id": "wb-001",
    "status": "running",              // running | finished | timeout | error | awaiting_approval | stopped
    "cpu_percent": 12.5,
    "memory_mb": 156.3,
    "elapsed_sec": 45.2,
    "output": "...",                  // 最近 3000 字符输出
    "tool_calls_count": 3,
    "pending_request": null           // 如有挂起审批，展示详情
  }
  ```

#### FR-003: 日志拉取
- **描述**: 获取任务完整输出日志，支持 tail 截断。
- **输入**: `GET /task/{session_id}/logs?tail=50`
- **输出**:
  ```json
  {
    "lines": ["line1", "line2", "..."],
    "total": 128
  }
  ```

#### FR-004: 任务停止
- **描述**: 强制终止指定任务的 kimi-cli 子进程。
- **输入**: `POST /task/{session_id}/stop`
- **流程**: 先 `SIGTERM`，5 秒后未退出则 `SIGKILL`。
- **输出**:
  ```json
  {
    "session_id": "wb-001",
    "status": "stopped"
  }
  ```

#### FR-005: 任务列表
- **描述**: 查询当前所有会话的摘要信息。
- **输入**: `GET /tasks`
- **输出**:
  ```json
  {
    "tasks": [
      {
        "session_id": "wb-001",
        "status": "running",
        "prompt_preview": "分析中富电路...",
        "elapsed_sec": 45.2
      }
    ],
    "count": 1
  }
  ```

### 4.2 工具调用审批（Tool Approval）

#### FR-006: 审批模式切换
- **描述**: 任务启动时通过 `auto_approve` 参数控制审批策略。
  - `true`: 自动批准所有工具调用请求（监控模式）。
  - `false`: 挂起并等待外部显式审批（控制模式）。

#### FR-007: 挂起审批查询
- **描述**: 当任务状态为 `awaiting_approval` 时，`/task/{sid}` 返回 `pending_request` 字段。
  ```json
  {
    "pending_request": {
      "id": "req-3",
      "type": "ApprovalRequest",
      "command": "curl -s https://finance.example.com/api/stock/300814",
      "description": "获取中富电路财务数据"
    }
  }
  ```

#### FR-008: 显式审批提交
- **描述**: 上层框架对挂起请求进行批准或拒绝。
- **输入**: `POST /task/{session_id}/approve`
  ```json
  {
    "approved": true,               // true 批准，false 拒绝
    "reason": "数据来源可信"          // 可选
  }
  ```
- **输出**:
  ```json
  {
    "approved": true,
    "status": "continued"
  }
  ```

### 4.3 监控与告警（Observability）

#### FR-009: 进程资源采样
- **描述**: 通过 `psutil` 对 kimi-cli 子进程进行 CPU、内存、句柄数采样，随状态查询返回。
- **频率**: 状态查询时即时采样（非轮询常驻）。

#### FR-010: 超时自动终止
- **描述**: 任务运行超过 `timeout` 后，bridge 自动发送 `SIGTERM` → `SIGKILL` 终止子进程，并标记状态为 `timeout`。

#### FR-011: 僵尸进程清理
- **描述**: 定期扫描 SESSIONS 表，若子进程已退出但状态未更新，自动同步状态并释放资源。

#### FR-012: 健康检查
- **描述**: `GET /health` 返回 bridge 自身及系统状态。
  ```json
  {
    "status": "ok",
    "cpu_percent": 2.1,
    "memory_percent": 45.3,
    "kimi_processes": 1,
    "uptime_sec": 3600
  }
  ```

---

## 5. Wire 协议对接规范

### 5.1 协议版本
- **当前适配版本**: Wire Protocol v1.10（与 `kimi --wire` 对齐）。
- **兼容性策略**: bridge 启动时发送 `initialize` 握手，若 kimi-cli 返回不兼容版本，应报错并拒绝启动。

### 5.2 消息类型映射

| Wire 消息类型 | 方向 | bridge 处理逻辑 |
|--------------|------|----------------|
| `initialize` | ← bridge | 启动时发送，携带 client 信息 |
| `prompt` | ← bridge | 投递用户任务 |
| `event` (TextPart) | → bridge | 追加到 `output_buffer` |
| `event` (StatusUpdate) | → bridge | 更新 `status_info` |
| `request` (ApprovalRequest) | → bridge | 根据 `auto_approve` 策略：自动回写 `approved: true` 或挂起等待 `/approve` |
| `response` (result/error) | → bridge | 握手响应，记录日志 |

### 5.3 标准交互序列

```
bridge          kimi-cli
  |  initialize  →
  |  ←  result   |
  |  prompt      →
  |  ←  event(TextPart)    ── 持续流式推送
  |  ←  request(ApprovalRequest)
  |  result(approved) →    ── 自动或人工审批
  |  ←  event(TextPart)
  |  ...
  |  ←  (进程退出)
```

### 5.4 关键字段约定

- **session_id**: bridge 与 kimi-cli 的 `--session` 参数保持一致，用于会话隔离与日志归档。
- **行缓冲**: stdin/stdout 必须设置为行缓冲（`bufsize=1`），确保 JSON-RPC 消息边界清晰。
- **编码**: UTF-8，遇到非法字符应 `errors='ignore'` 丢弃，避免解析崩溃。

---

## 6. 非功能需求

### 6.1 性能

| 指标 | 目标值 | 说明 |
|------|--------|------|
| 任务启动延迟 | < 500ms | 从 HTTP 请求到 kimi-cli 子进程启动完成 |
| 状态查询延迟 | < 100ms | 含资源采样 |
| 日志拉取延迟 | < 200ms | tail=50 场景 |
| 并发任务数 | ≥ 5 | 单实例同时运行 5 个独立 session |
| 输出缓冲上限 | 10MB/任务 | 防止内存无限增长，超限应截断或转储磁盘 |

### 6.2 可靠性

- **进程崩溃恢复**: 若 kimi-cli 子进程异常退出（非 0 退出码），bridge 应捕获并标记状态为 `error`，保留 stderr 输出。
- **bridge 自身高可用**: 建议由 systemd/pm2 托管，崩溃后自动重启，重启后应恢复持久化的会话状态（如已持久化）。
- **幂等性**: `POST /task/stop` 对同一 session 多次调用应返回相同结果，不抛异常。

### 6.3 安全性

- **绑定地址**: 仅监听 `127.0.0.1`，禁止 `0.0.0.0` 暴露。
- **命令注入防护**: `prompt` 字段仅作为 Wire 协议的 `content` 参数传递，不进入 shell 拼接。
- **工具调用沙箱**: bridge 不直接执行命令，仅转发审批结果；命令执行由 kimi-cli 自身负责。
- **日志脱敏**: 输出缓冲中若检测到疑似 API Key、Token 等模式，应自动掩码处理。

### 6.4 可维护性

- **日志分级**: DEBUG（Wire 原始消息）、INFO（任务状态变更）、WARNING（超时、僵尸）、ERROR（进程崩溃、协议解析失败）。
- **配置外置**: 端口、超时默认值、缓冲上限、日志路径等应通过环境变量或配置文件注入，不硬编码。
- **指标暴露**: 可选支持 Prometheus `/metrics` 端点，暴露 `kimi_tasks_total`、`kimi_task_duration_seconds` 等指标。

---

## 7. 接口汇总

| 方法 | 路径 | 描述 |
|------|------|------|
| POST | `/task` | 启动任务 |
| GET | `/task/{session_id}` | 查询任务状态 |
| GET | `/task/{session_id}/logs` | 拉取日志 |
| POST | `/task/{session_id}/stop` | 停止任务 |
| POST | `/task/{session_id}/approve` | 审批工具调用 |
| GET | `/tasks` | 列出所有任务 |
| GET | `/health` | 健康检查 |
| GET | `/metrics` | Prometheus 指标（可选） |

---

## 8. 部署与启动

### 8.1 依赖

- Python 3.10+
- `fastapi`, `uvicorn`, `psutil`
- 本地已安装 `kimi-cli` 且 `kimi --wire` 可用

### 8.2 启动命令

```bash
pip install fastapi uvicorn psutil
python kimi-bridge.py
# 默认监听 127.0.0.1:8742
```

### 8.3 环境变量

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `KIMI_BRIDGE_HOST` | `127.0.0.1` | HTTP 监听地址 |
| `KIMI_BRIDGE_PORT` | `8742` | HTTP 监听端口 |
| `KIMI_BRIDGE_LOG_DIR` | `/tmp/kimi_logs` | 日志持久化目录 |
| `KIMI_BRIDGE_DEFAULT_TIMEOUT` | `600` | 默认任务超时（秒） |
| `KIMI_BRIDGE_OUTPUT_LIMIT` | `10485760` | 单任务输出缓冲上限（字节） |

### 8.4 进程托管建议（systemd）

```ini
# /etc/systemd/system/kimi-bridge.service
[Unit]
Description=Kimi CLI Bridge for WorkBuddy
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/opt/kimi-bridge
ExecStart=/usr/bin/python3 /opt/kimi-bridge/kimi-bridge.py
Restart=always
RestartSec=5
Environment="KIMI_BRIDGE_PORT=8742"

[Install]
WantedBy=multi-user.target
```

---

## 9. 里程碑与验收标准

| 里程碑 | 交付物 | 验收标准 |
|--------|--------|----------|
| M1 | 基础桥接 | `POST /task` + `GET /task/{sid}` 可完整跑通一次 `kimi -p "hello"` 等价任务 |
| M2 | 监控完备 | 资源采样、日志 tail、超时终止、僵尸清理全部可用 |
| M3 | 审批控制 | `auto_approve=false` 模式下，工具调用正确挂起并等待 `/approve` |
| M4 | 稳定性 | 连续 72h 压测（5 并发任务），无内存泄漏、无僵尸进程 |
| M5 | 文档与 SDK | 提供 OpenAPI 文档、Python SDK 示例、WorkBuddy 集成配置模板 |

---

## 10. 附录

### A. 错误码规范

| HTTP 状态码 | 场景 | 响应体 |
|-------------|------|--------|
| 200 | 成功 | 正常 JSON |
| 400 | 参数缺失/非法 | `{"error": "missing field: prompt"}` |
| 404 | Session 不存在 | `{"error": "session not found"}` |
| 409 | Session 冲突 | `{"error": "session already running"}` |
| 429 | 并发超限 | `{"error": "max concurrent tasks exceeded"}` |
| 500 | 内部错误 | `{"error": "wire protocol handshake failed"}` |

### B. 参考文档

- kimi-cli Wire Protocol 官方文档（内部）
- JSON-RPC 2.0 Specification: https://www.jsonrpc.org/specification
- WorkBuddy Claw Skill 开发手册（腾讯内部）

---

*本文档由需求方与 kimi-cli 开发团队共同评审后定稿。*
