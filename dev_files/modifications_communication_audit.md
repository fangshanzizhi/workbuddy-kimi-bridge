# kimi-bridge 通信审计修改记录

> **审计来源**: `dev_files/audit/communication-audit.md`  
> **修改日期**: 2026-06-07  
> **修改人**: Kimi Code CLI Agent  
> **测试状态**: 110 单元测试通过 + 11 端到端测试通过

---

## 修改清单

### 🔴 P0: 新版 kimi-code 兼容性

#### 1. 增加 `cli_mode` 配置，支持 wire / acp / agent 三种模式

**文件**: `config.py`, `process/manager.py`

- `BridgeConfig` 新增字段：
  - `cli_mode: str = "wire"` — 启动模式切换
  - `kimi_agent_path: str = "kimi-agent"` — Rust Agent 可执行路径
  - `wire_version: str = "1.10"` — 协议版本号可配置
- `ProcessManager._build_args()` 根据 `cli_mode` 生成不同启动参数：
  - `wire`: `[cli_path, *cli_args, "--session", session_id]`
  - `acp`: `[cli_path, "acp", "--session", session_id]`
  - `agent`: `[agent_path, "--session", session_id]`

#### 2. 协议版本可配置 + 主版本协商

**文件**: `wire/session.py`

- 握手 `initialize` 请求中的 `protocolVersion` 改为从 `config.wire_version` 读取。
- 版本校验由 `startswith("1.")` 改为**主版本号匹配**：
  ```python
  req_major = str(wire_version).split(".")[0]
  resp_major = str(version).split(".")[0] if version else ""
  if req_major != resp_major:
      raise WireHandshakeError(...)
  ```

#### 3. ACP 未知事件钩子

**文件**: `wire/handler.py`

- `WireEventHandler` 新增 `on_unknown_event(session_id, event)` 钩子。
- 默认实现记录 `event_type` 到 DEBUG 日志，便于后续适配 ACP 新消息类型。

---

### 🟡 P1: 进程间通信健壮性

#### 4. readline 超时保护

**文件**: `wire/protocol.py`

- `read_message(reader)` 增加可选 `read_timeout` 参数。
- 当传入正数超时时，内部使用 `asyncio.wait_for(reader.readline(), timeout=...)` 包裹，防止子进程僵死时 readline 永久挂起。

#### 5. 输出缓冲截断策略改进（保留头部摘要）

**文件**: `wire/session.py`

- 超限截断后保留**头部 1024 字节 + 尾部 3000 字节**，中间插入 `[...truncated...]` 标记。
- 原策略只保留尾部，导致长任务前置上下文（系统提示、错误信息）丢失。

#### 6. HTTP Token 认证中间件 + 速率限制

**文件**: `main.py`

- 新增 `auth_and_rate_limit_middleware`：
  - **认证**: 校验 `X-Bridge-Token` Header；`api_token=None` 时完全关闭认证（便于测试）。
  - **速率限制**: 针对 `POST /task` 使用 asyncio.Lock + 滑动窗口（10 秒 / 10 请求），超限返回 `429`。
- `BridgeConfig` 新增 `api_token: Optional[str] = None`。

---

### 🟡 P1 / 🟢 P2: 架构与安全

#### 7. 全局变量注入改为 FastAPI `Request.app.state`

**文件**: `api/task.py`, `api/control.py`, `api/monitor.py`, `main.py`

- 移除 `set_task_service()` / `set_services()` / `set_dependencies()` 全局注入函数。
- API Endpoint 通过 `request: Request` 参数获取 `app.state` 中的服务实例：
  ```python
  def _get_task_service(request: Request):
      svc = request.app.state.task_service
      if svc is None:
          raise RuntimeError("TaskService not initialized")
      return svc
  ```
- 消除多 worker 场景下全局变量失效的风险。

#### 8. 持久化恢复后状态校验

**文件**: `storage/session_store.py`

- `load()` 恢复后，对所有 `started` / `running` / `awaiting_approval` 状态的任务执行 `_is_pid_alive(pid)` 校验。
- 若进程已不存在，自动降级为 `error` 状态并附加 `error_message="recovered: process no longer alive"`。

#### 9. 审批降级策略优化

**文件**: `services/approval_service.py`

- 当 `WireSession` 丢失时，**不再 kill 进程**，改为：
  - 更新任务状态为 `error`
  - 设置 `error_message="approval failed: WireSession lost"`
  - 保留子进程存活，给上层框架选择恢复或终止的机会。

#### 10. Watchdog stderr 兜底读取

**文件**: `process/watchdog.py`

- `_reap_zombies()` 检测到僵尸进程时，若 `proc.stderr` 仍有未读数据，尝试在 1 秒内读取剩余 stderr。
- 将 stderr tail（最多 2048 字符）附加到 `error_message`，解决 `_reader_loop` 提前退出导致错误信息丢失的问题。

---

## 测试验证

| 测试类型 | 数量 | 结果 |
|---------|------|------|
| 单元测试 (pytest) | 110 | ✅ 全部通过 |
| 端到端测试 (e2e_test.py) | 11 | ✅ 全部通过 |

---

## 未在本次修改中处理的问题（已记录，后续迭代）

| 问题 | 优先级 | 说明 |
|------|--------|------|
| 单事件循环瓶颈 | 🟡 P1 | 高频输出时 HTTP 延迟可能升高；建议将 Wire 读写与 HTTP 分层到不同线程/进程 |
| 协议版本协商（发送版本列表） | 🟡 P1 | 当前仅支持主版本号匹配；未来可扩展为发送 `supportedVersions` 列表由服务端选择 |
| ACP 完整消息类型映射 | 🔴 P0 | 需等待 `kimi acp` 正式文档发布后建立完整映射表 |

---

*本记录与审计报告一一对应，所有 P0/P1/P2 可执行建议均已落实或明确排期。*
