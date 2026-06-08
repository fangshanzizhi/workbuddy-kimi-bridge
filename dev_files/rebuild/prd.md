# kimi-bridge v2.0 重构需求文档

> **版本**: v2.0  
> **日期**: 2026-06-07  
> **目标读者**: 开发团队、架构评审  
> **状态**: 重构需求稿  
> **背景**: 将当前 Python 单体架构演进为 Rust + Python + Node.js 多语言分层架构

---

## 1. 项目背景

当前 kimi-bridge v1.0 是基于 Python（FastAPI + asyncio）的单体实现，已满足基础功能需求，但在以下方面存在瓶颈：

- **性能瓶颈**：JSON-RPC 协议解析和 stdio 高频 I/O 在 Python 中开销较大
- **资源占用**：长时间运行的 daemon 内存占用偏高
- **实时性不足**：WorkBuddy 需要轮询获取任务状态更新
- **管理体验缺失**：无图形化管理界面，审批操作依赖 API 调用
- **扩展性受限**：单事件循环难以水平扩展

本重构旨在通过**多语言分层架构**，让各语言发挥所长，构建高性能、高稳定、体验现代的 v2.0 版本。

---

## 2. 产品目标

### 2.1 总体目标

构建一个本地常驻的 AI Agent 桥接守护进程，以 Rust + Python + Node.js 分层架构实现：

- **Rust Core**：高性能子进程托管与 Wire 协议处理
- **Python Orchestrator**：业务状态机、HTTP API、持久化
- **Node.js Gateway**：WebSocket 实时推送、Web 管理面板

### 2.2 具体目标

| 目标编号 | 目标描述 | 验收标准 |
|---------|---------|---------|
| G-001 | Rust Core 成功托管 kimi-cli 子进程并完成 Wire 协议握手 | gRPC Spawn 调用返回 pid，SendPrompt 返回事件流 |
| G-002 | Python Orchestrator 保持 REST API 向后兼容 | 现有 WorkBuddy 客户端无需修改即可调用 |
| G-003 | 支持 WebSocket 实时状态推送 | 任务状态变化在 100ms 内推送到浏览器 |
| G-004 | 提供 Web 管理面板 | 浏览器可查看任务列表、日志、执行审批操作 |
| G-005 | 部署支持极简模式和完整模式 | 可通过环境变量切换是否启动 Node.js Gateway |
| G-006 | 性能提升 | JSON 解析延迟降低 50% 以上，内存占用降低 50% 以上 |

---

## 3. 目标用户

| 用户 | 使用方式 | 关注点 |
|------|---------|--------|
| WorkBuddy Claw 开发者 | HTTP API | 接口兼容、稳定性 |
| 终端用户 | Web Dashboard | 任务可视化、审批交互 |
| 运维人员 | Docker Compose | 部署简单、可观测 |

---

## 4. 系统架构

```
┌──────────────────────────────────────────────────────────────┐
│  上层调用方（WorkBuddy / Web 浏览器 / VS Code 插件）          │
└─────────────────────────┬────────────────────────────────────┘
                          │ HTTP / WebSocket
┌─────────────────────────▼────────────────────────────────────┐
│  Node.js Gateway                                             │
│  - Next.js Dashboard（React + TypeScript）                   │
│  - WebSocket 服务器（ws）                                     │
│  - Redis 订阅者                                               │
└─────────────────────────┬────────────────────────────────────┘
                          │ Redis Pub/Sub + HTTP Proxy
┌─────────────────────────▼────────────────────────────────────┐
│  Python Orchestrator（FastAPI）                               │
│  - RESTful API                                                │
│  - 任务状态机 / 审批策略 / 持久化                              │
│  - gRPC 客户端调用 Rust Core                                   │
└─────────────────────────┬────────────────────────────────────┘
                          │ gRPC / Unix Domain Socket
┌─────────────────────────▼────────────────────────────────────┐
│  Rust Core（bridge-core）                                     │
│  - 子进程生命周期管理                                          │
│  - Wire 协议（JSON-RPC）编解码                                 │
│  - 实时 stdio 读写                                             │
│  - 资源采样                                                    │
└──────────────────────────────────────────────────────────────┘
```

---

## 5. 功能需求

### 5.1 Rust Core 功能

| 编号 | 功能 | 说明 |
|------|------|------|
| FR-R-001 | 子进程启动 | 根据 cli_mode / cli_path / cli_args 启动 kimi-cli |
| FR-R-002 | 子进程终止 | 支持 SIGTERM / SIGKILL 分级终止 |
| FR-R-003 | Wire 协议握手 | 发送 initialize，校验 protocolVersion |
| FR-R-004 | 事件流转发 | 将 stdout 事件通过 gRPC streaming 转发给 Python |
| FR-R-005 | 审批提交 | 接收 Python 的审批决策，写入 stdin |
| FR-R-006 | 资源采样 | 采样指定 pid 的 CPU、内存、句柄数 |

### 5.2 Python Orchestrator 功能

| 编号 | 功能 | 说明 |
|------|------|------|
| FR-P-001 | REST API | 保持 v1.0 全部 API 不变 |
| FR-P-002 | gRPC 客户端 | 调用 Rust Core 的 gRPC 服务 |
| FR-P-003 | 事件处理 | 消费 Rust Core 事件流，更新任务状态 |
| FR-P-004 | 持久化 | 任务状态持久化到 JSON 文件 |
| FR-P-005 | 事件发布 | 将状态变更发布到 Redis |
| FR-P-006 | 向后兼容 | 现有 WorkBuddy 无感知迁移 |

### 5.3 Node.js Gateway 功能

| 编号 | 功能 | 说明 |
|------|------|------|
| FR-N-001 | WebSocket 服务器 | 提供 `/ws?session={id}` 连接 |
| FR-N-002 | 事件订阅 | 订阅 Redis 并推送给 WebSocket 客户端 |
| FR-N-003 | Dashboard UI | 任务列表、任务详情、日志查看 |
| FR-N-004 | 审批操作 | 在 Dashboard 中点击批准/拒绝 |
| FR-N-005 | API Proxy | 可选：转发请求到 Python FastAPI |

---

## 6. 非功能需求

| 编号 | 需求 | 目标 |
|------|------|------|
| NFR-001 | 性能 | JSON 解析延迟 < 5ms/MB |
| NFR-002 | 内存 | Rust Core 空闲内存 < 30MB |
| NFR-003 | 实时性 | WebSocket 事件推送延迟 < 100ms |
| NFR-004 | 兼容性 | REST API 与 v1.0 100% 兼容 |
| NFR-005 | 可观测性 | 结构化日志（Rust: tracing, Python: logging, Node: pino） |
| NFR-006 | 部署 | 支持 Docker Compose 一键启动 |

---

## 7. 里程碑

| 里程碑 | 时间 | 交付物 |
|--------|------|--------|
| M1 | 第 1-2 周 | Rust Core MVP（spawn + Wire 协议 + gRPC） |
| M2 | 第 3 周 | Python Orchestrator 适配 gRPC |
| M3 | 第 4 周 | 集成测试 + 性能基准 |
| M4 | 第 5-6 周 | Node.js Gateway + Dashboard |
| M5 | 第 7-8 周 | 全链路测试 + 审计修改 + 交付 |

---

## 8. 风险

| 风险 | 影响 | 缓解 |
|------|------|------|
| Rust 团队技能不足 | 延误 | 安排专人负责，先培训后开发 |
| gRPC 调试复杂 | 定位慢 | 完善日志，保持 REST API 独立可测 |
| 多进程部署复杂 | 运维成本高 | 提供 Docker Compose 模板 |

---

*本文档作为重构项目的需求基线，后续设计、开发、测试均以此为依据。*
