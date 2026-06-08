# kimi-bridge v2.0 重构功能测试案例

> **版本**: v1.0  
> **覆盖范围**: Rust Core / Python Orchestrator / Node.js Gateway 三层全部功能  
> **优先级**: P0-核心阻塞 / P1-重要功能 / P2-一般功能

---

## 1. Rust Core 测试

| 编号 | 模块 | 用例标题 | 前置条件 | 测试步骤 | 预期结果 | 优先级 |
|------|------|---------|---------|---------|---------|--------|
| TC-R-001 | 进程管理 | gRPC Spawn 成功启动子进程 | bridge-core 已启动 | 调用 Spawn，传入 cli_path=kimi, cli_mode=wire | 返回 success=true, pid > 0 | P0 |
| TC-R-002 | 进程管理 | gRPC StopProcess 正常终止 | 已启动的子进程在运行 | 调用 StopProcess(session_id, force=false) | 返回 success=true，子进程收到 SIGTERM 后退出 | P0 |
| TC-R-003 | 进程管理 | gRPC StopProcess 强制终止 | SIGTERM 后子进程未退出 | 调用 StopProcess(session_id, force=true) | 返回 success=true，子进程被 SIGKILL | P0 |
| TC-R-004 | 进程管理 | GetProcessStatus 查询存活 | 子进程在运行 | 调用 GetProcessStatus(session_id) | 返回 alive=true | P0 |
| TC-R-005 | 进程管理 | GetProcessStatus 查询已退出 | 子进程已退出 | 调用 GetProcessStatus(session_id) | 返回 alive=false, exit_code 正确 | P0 |
| TC-R-006 | 进程管理 | SampleProcess 采样资源 | 子进程在运行 | 调用 SampleProcess(pid) | 返回 cpu_percent >= 0, memory_mb >= 0 | P1 |
| TC-R-007 | Wire 协议 | SendPrompt 返回事件流 | 已 spawned 并成功 handshake | 调用 SendPrompt(session_id, prompt) | 返回 grpc stream，包含 TextPart / StatusUpdate 等事件 | P0 |
| TC-R-008 | Wire 协议 | 协议版本不兼容拒绝 | mock 返回 protocolVersion=2.0 | 调用 Spawn + SendPrompt | Spawn 成功但 SendPrompt 返回 error 事件 | P0 |
| TC-R-009 | Wire 协议 | 非法 JSON 不崩溃 | 子进程 stdout 输出乱码 | 调用 SendPrompt | 返回 error 事件，Rust Core 不 panic | P1 |
| TC-R-010 | 审批 | SubmitApproval 批准 | 任务处于 awaiting_approval | 调用 SubmitApproval(approved=true) | 返回 success=true，kimi-cli 继续执行 | P0 |
| TC-R-011 | 审批 | SubmitApproval 拒绝 | 任务处于 awaiting_approval | 调用 SubmitApproval(approved=false) | 返回 success=true，kimi-cli 收到拒绝 | P0 |
| TC-R-012 | 事件订阅 | SubscribeEvents 订阅所有 | 多个任务在运行 | 调用 SubscribeEvents(session_ids=[]) | 收到所有任务的事件流 | P1 |
| TC-R-013 | 事件订阅 | SubscribeEvents 按 session 过滤 | 多个任务在运行 | 调用 SubscribeEvents(session_ids=["s1"]) | 只收到 s1 的事件 | P1 |

---

## 2. Python Orchestrator 测试

| 编号 | 模块 | 用例标题 | 前置条件 | 测试步骤 | 预期结果 | 优先级 |
|------|------|---------|---------|---------|---------|--------|
| TC-P-001 | API | POST /task 创建任务 | Python + Rust Core 已启动 | 发送 POST /task {prompt, session_id} | 返回 200，status=started，pid 有效 | P0 |
| TC-P-002 | API | GET /task/{sid} 查询状态 | 任务已创建 | 发送 GET /task/s1 | 返回 200，包含 session_id/status/output | P0 |
| TC-P-003 | API | POST /task/{sid}/stop 停止 | 任务在运行 | 发送 POST /task/s1/stop | 返回 200，status=stopped | P0 |
| TC-P-004 | API | GET /task/{sid}/logs | 任务有输出 | 发送 GET /task/s1/logs | 返回 lines 数组和 total | P0 |
| TC-P-005 | API | POST /task/{sid}/approve | 任务 awaiting_approval | 发送 POST /task/s1/approve {approved:true} | 返回 200，approved=true | P0 |
| TC-P-006 | API | GET /tasks 任务列表 | 存在任务 | 发送 GET /tasks | 返回 tasks 数组和 count | P0 |
| TC-P-007 | API | GET /health 健康检查 | 服务已启动 | 发送 GET /health | 返回 status=ok | P0 |
| TC-P-008 | 兼容性 | REST API 与 v1.0 一致 | 使用 v1.0 测试用例 | 运行 v1.0 test_api.py | 全部通过 | P0 |
| TC-P-009 | 事件处理 | 收到 Rust TextPart 后更新 output | Rust 发送 TextPart 事件 | 订阅事件并查询 GET /task | output 字段包含新增文本 | P0 |
| TC-P-010 | 事件处理 | 收到 ApprovalRequest 后更新状态 | Rust 发送 ApprovalRequest | 查询 GET /task | status=awaiting_approval，pending_request 非空 | P0 |
| TC-P-011 | 事件处理 | 收到 ProcessExit 后标记最终状态 | 子进程退出 | 查询 GET /task | status=finished/error，returncode 正确 | P0 |
| TC-P-012 | 持久化 | 重启后恢复任务状态 | 已创建任务并持久化 | 重启 Python 服务 | 能查询到历史任务 | P1 |
| TC-P-013 | Redis | 状态变更发布到 Redis | 任务状态变化 | 订阅 Redis bridge:events 频道 | 收到 JSON 格式事件 | P1 |

---

## 3. Node.js Gateway 测试

| 编号 | 模块 | 用例标题 | 前置条件 | 测试步骤 | 预期结果 | 优先级 |
|------|------|---------|---------|---------|---------|--------|
| TC-N-001 | WebSocket | 建立连接 | Node.js Gateway 已启动 | ws = new WebSocket("ws://localhost:3001/ws") | 连接成功 | P0 |
| TC-N-002 | WebSocket | 订阅 session 事件 | 已建立 ws 连接 | 发送 {action:"subscribe", session_id:"s1"} | 服务器确认订阅 | P0 |
| TC-N-003 | WebSocket | 收到任务状态更新 | s1 任务状态变化 | 等待 Python 发布事件 | ws 收到 taskUpdate 消息 | P0 |
| TC-N-004 | WebSocket | 收到审批请求 | s1 进入 awaiting_approval | 等待 Python 发布事件 | ws 收到 approvalRequest 消息 | P0 |
| TC-N-005 | Dashboard | 任务列表页面渲染 | Dashboard 可访问 | 打开 /dashboard/tasks | 页面显示任务列表 | P1 |
| TC-N-006 | Dashboard | 任务详情页面 | 存在任务 s1 | 打开 /dashboard/tasks/s1 | 页面显示状态、输出、日志 | P1 |
| TC-N-007 | Dashboard | 点击批准/拒绝 | s1 处于 awaiting_approval | 点击批准按钮 | 调用 Python API，状态更新 | P1 |
| TC-N-008 | Redis | Node.js 订阅 Redis 事件 | Redis 已启动 | 启动 Node.js Gateway | 成功订阅 bridge:events | P0 |

---

## 4. 端到端集成测试

| 编号 | 场景 | 用例标题 | 前置条件 | 测试步骤 | 预期结果 | 优先级 |
|------|------|---------|---------|---------|---------|--------|
| TC-E-001 | 完整链路 | 创建任务 → 完成 → WebSocket 推送 | 三层全部启动 | 1. POST /task 创建<br>2. 监听 ws<br>3. 等待 finished 事件 | ws 收到 started → running → finished 完整事件流 | P0 |
| TC-E-002 | 完整链路 | 创建任务 → 审批 → 完成 | 三层全部启动，auto_approve=false | 1. POST /task<br>2. ws 收到 approvalRequest<br>3. Dashboard 点击批准<br>4. 等待 finished | 任务最终 finished，日志完整 | P0 |
| TC-E-003 | 性能 | JSON 解析延迟基准 | 使用 1MB JSON payload | 对比 Rust vs Python 解析耗时 | Rust < 5ms，比 Python 快 50% 以上 | P1 |
| TC-E-004 | 稳定性 | 8 小时长稳测试 | 持续创建/停止任务 | 运行 8 小时 | 无内存泄漏，无崩溃 | P1 |
| TC-E-005 | 兼容性 | v1.0 WorkBuddy 客户端对接 | 使用旧客户端 | 执行全部 v1.0 e2e 测试 | 全部通过 | P0 |

---

## 5. 测试通过标准

- Rust Core 单元测试：≥ 95% 覆盖率
- Python Orchestrator 单元测试：≥ 90% 覆盖率
- Node.js Gateway 单元测试：≥ 80% 覆盖率
- 端到端测试：100% 通过
- 性能基准：JSON 解析延迟 < 5ms/MB，内存占用 < 30MB
