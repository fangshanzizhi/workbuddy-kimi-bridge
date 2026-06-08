# kimi-bridge 通信方式审计报告

> **审计日期**: 2026-06-07  
> **审计范围**: `wire/`、`process/`、`api/`、`services/`、`storage/`、`models/`、`common/` 全部核心源码  
> **审计依据**: 源码静态分析 + kimi-cli/kimi-code 产品线公开动态  
> **风险等级**: 🔴 P0（阻塞级）/ 🟡 P1（高风险）/ 🟢 P2（中低风险）

---

## 一、外部协议兼容性（🔴 P0 — 阻塞级）

### 1.1 `--wire` 参数在新版 kimi-code 中已移除

**位置**: `process/manager.py:36`、`config.py:28`

```python
args = [self._cli_path, *self._cli_args, "--session", session_id]
# cli_args 默认是 ["--wire"]
```

**问题描述**:
- 旧版 Python `kimi-cli` 支持 `kimi --wire`，但新版 TypeScript `kimi-code` **已移除 `--wire` 参数**。
- 新版主推 `kimi acp`（Agent Client Protocol）或独立的 `kimi-agent`（Rust）。
- 用户在已升级 `kimi-code` 的环境中运行 `kimi-bridge`，子进程启动命令会直接报错或意外进入 TUI 模式，导致握手超时（`WireHandshakeError`）。

**影响**: 项目**无法在新版 kimi-code 环境中运行**，向前兼容性完全断裂。

**建议**:
1. 调研 `kimi acp` 的启动方式和协议格式，评估是否可作为替代入口。
2. 调研 **Kimi Agent (Rust)**（`kimi-agent`），它默认运行 Wire 模式且明确兼容旧协议。
3. 在 `BridgeConfig` 中增加 `cli_mode` 配置项（`wire` / `acp` / `agent`），支持运行时切换。

---

### 1.2 协议版本硬编码，无演进能力

**位置**: `wire/session.py:73`

```python
params={"protocolVersion": "1.10", "clientInfo": {"name": "kimi-bridge"}}
```

**问题描述**:
- 硬编码 Wire Protocol v1.10。若新版协议版本号变化（如升级到 `2.x`）或字段结构变化，`initialize` 握手将失败。
- 当前版本校验仅检查 `startswith("1.")`，过于宽松且无法感知协议语义变化。

**影响**: 任何协议升级都会导致 bridge 握手失败，需发版修复。

**建议**:
- 将 `protocolVersion` 改为可配置项（环境变量 `KIMI_BRIDGE_WIRE_VERSION`）。
- 增加协议协商能力：发送支持的版本列表，由服务端选择兼容版本。

---

### 1.3 未适配 ACP 协议

**位置**: `wire/handler.py`

**问题描述**:
- 新版 `kimi-code` 的 `kimi acp` 使用 **Agent Client Protocol**，官方称与 Wire "非常接近"，但消息类型、方法名、事件结构可能有差异。
- `WireEventHandler` 仅处理 `ApprovalRequest`、`TextPart`、`StatusUpdate` 三种事件。若 ACP 引入新消息类型（如 `ToolCall`、`Thinking`），会被静默丢弃。

**影响**: 功能缺失，上层框架无法感知 kimi-cli 的完整行为流。

**建议**:
- 跟踪 `kimi acp` 的协议文档，建立 ACP 消息类型映射表。
- 在 `wire/handler.py` 中增加 `on_unknown_event` 钩子，记录未识别消息类型以便后续适配。

---

## 二、进程间通信（stdio）：健壮性缺陷（🟡 P1）

### 2.1 stderr 读取竞态，错误诊断信息丢失

**位置**: `wire/session.py:144-148`、`process/watchdog.py:87-111`

**问题描述**:
- `WireSession._reader_loop` 负责读取 stdout 和 stderr。
- `Watchdog._reap_zombies` 明确**不读取 stderr**（注释："stderr 由 WireSession._reader_loop 统一读取，避免竞态"）。
- 如果进程崩溃导致 `_reader_loop` 提前退出（如 `BrokenPipeError`），stderr 可能尚未被读取。此时看门狗扫描到僵尸进程，直接标记状态为 `error`，**stderr 中的关键错误信息永久丢失**。

**影响**: 上层框架查询任务状态时，只能看到 `status: error`，无法获取具体崩溃原因，运维排障困难。

**建议**:
- 在 `Watchdog._reap_zombies` 中增加兜底 stderr 读取逻辑：先检查 `_reader_loop` 是否仍在运行，若已退出则尝试读取剩余 stderr。
- 在 `ProcessManager._cleanup` 中确保 stderr 流被完整消费后再关闭。

---

### 2.2 输出缓冲截断策略丢失前置上下文

**位置**: `wire/session.py:284-304`

```python
self._output_bytes = truncated_marker + self._output_bytes[-keep_len:]
```

**问题描述**:
- 输出超限 10MB 后，保留**尾部**、丢弃头部。
- 长任务（如生成大量代码、长对话）的前面部分（可能包含关键错误信息、系统提示、工具调用结果）被永久丢弃。
- 上层框架通过 `/task/{sid}` 只能看到最后 3000 字符，且是截断后的尾部，**上下文完整性被破坏**。

**影响**: 长任务结果不完整，关键诊断信息丢失。

**建议**:
- 提供配置选项，支持 **"保留头部"** 或 **"分段磁盘存储"** 模式。
- 或改为环形缓冲：保留头部摘要 + 尾部详细输出，中间用 `[...truncated...]` 标记。

---

### 2.3 行缓冲读写无单次超时保护

**位置**: `wire/protocol.py:77-86`

```python
async def read_message(reader: asyncio.StreamReader) -> JsonRpcMessage:
    raw = await reader.readline()
```

**问题描述**:
- `readline()` 在 kimi-cli 长时间无输出时（如等待网络响应）会**永久挂起**，没有独立的读取超时。
- 虽然外层有任务级超时（600 秒），但 `_reader_loop` 内的单次 `readline()` 没有超时，可能导致看门狗无法及时检测到真正的僵死状态。

**影响**: 子进程僵死但 `_reader_loop` 仍在等待 `readline()`，看门狗误判为正常运行。

**建议**:
- 为 `read_message` 增加可选的 `read_timeout` 参数（如 60 秒）。
- 在 `_reader_loop` 中使用 `asyncio.wait_for(self.protocol.read_message(self.reader), timeout=60)`。

---

## 三、HTTP API 通信：安全与扩展性缺陷（🟡 P1）

### 3.1 无任何认证机制

**位置**: `api/task.py`、`api/control.py`

**问题描述**:
- `/task`、`/approve`、`/stop` 等接口完全开放，同一机器上的任何用户/进程均可调用。
- 恶意脚本可随意终止他人任务、伪造审批结果、耗尽并发槽位。

**影响**: 本地多用户场景存在严重安全隐患。

**建议**:
- 增加轻量级认证中间件，如：
  - 启动时生成随机 Token 写入环境变量，API 层校验 `X-Bridge-Token` Header。
  - 或绑定 Unix Domain Socket 替代 TCP，配合文件权限控制（`0o600`）。

---

### 3.2 无速率限制

**位置**: `api/task.py:35`

**问题描述**:
- 未对接口做限流（Rate Limiting），快速连续调用 `POST /task` 可瞬间占满 5 个并发槽位。

**影响**: 合法请求收到 `429`，可用性受损。

**建议**:
- 增加 per-IP 或全局速率限制（如每秒最多 2 个 `POST /task`）。
- 使用 `fastapi-limiter` 或自研基于 `asyncio.Lock` 的令牌桶限流器。

---

### 3.3 依赖注入使用全局变量，多 worker 场景失效

**位置**: `api/task.py:27`、`api/control.py:16-17`、`api/monitor.py:16-17`

```python
_task_service: Optional[TaskService] = None  # 全局变量
```

**问题描述**:
- 通过 `set_task_service()` 等函数将服务实例注入 API 层。
- 若未来使用 uvicorn 多 worker 模式（`--workers N`），每个进程有独立的全局变量，注入会失效，API 层将看到 `None` 并抛出 `RuntimeError`。

**影响**: 阻碍水平扩展，架构债务。

**建议**:
- 使用 FastAPI 的 `Depends` 机制替代全局变量注入。
- 或采用 `contextvars` / `app.state` 存储共享依赖。

---

### 3.4 单事件循环瓶颈

**位置**: `main.py`

**问题描述**:
- 所有 HTTP 请求处理 + Wire 协议读写 + 看门狗定时器 + 文件持久化**共用一个 asyncio 事件循环**。
- 若 kimi-cli 高频输出大量 `TextPart` 事件（如流式生成代码），`_reader_loop` 会频繁触发 `_append_output`（含 `asyncio.Lock` 竞争），可能挤占 HTTP 请求的响应时间。

**影响**: `/health` 或 `/task/{sid}` 查询延迟升高，可能超过 100ms 目标。

**建议**:
- 将 Wire 读写与 HTTP 分层到不同线程/进程（如使用 `asyncio.new_event_loop()` + `Thread`）。
- 或限制 `_append_output` 的更新频率（如批量累积 100ms 再统一写入）。

---

## 四、内部模块通信：设计债务（🟢 P2）

### 4.1 SessionStore 持久化恢复后状态不一致

**位置**: `storage/session_store.py`

**问题描述**:
- 虽然支持 JSON 文件持久化，但**仅保存元数据**，不恢复运行中的子进程。
- bridge 重启后，之前 `running` 状态的会话在存储中仍显示为运行中，但实际子进程已成为孤儿进程。

**影响**: 状态显示错误，上层框架可能误判任务仍在执行。

**建议**:
- 启动恢复后，对所有 `running` / `started` / `awaiting_approval` 状态的任务执行 `is_alive` 校验，自动修正为 `error` 或 `finished`。

---

### 4.2 审批通信的激进降级策略

**位置**: `services/approval_service.py:43-50`

```python
if wire is not None:
    await wire.submit_approval(...)
else:
    # WireSession 已丢失，直接 kill 进程
    await self._task_service.terminate_process(session_id)
```

**问题描述**:
- 当上层框架提交审批时，如果 `WireSession` 已丢失（如 bridge 内部异常），**直接 SIGKILL 子进程**。
- 一个本可通过重启 bridge 或重新建立连接恢复的任务，被永久终止。

**影响**: 对上层框架来说，"静默杀进程"行为不可预期，可用性降级过于激进。

**建议**:
- 改为标记状态为 `error` 并保留子进程（或发送 SIGSTOP 暂停），给上层框架选择恢复或终止的机会。

---

## 五、风险汇总矩阵

| 优先级 | 问题 | 影响 | 建议修复投入 |
|--------|------|------|-------------|
| 🔴 P0 | `--wire` 参数在新版 kimi-code 中已移除 | 项目无法在新版环境运行 | **立即** |
| 🔴 P0 | 协议版本硬编码，未适配 ACP | 未来协议升级即崩溃 | **立即** |
| 🟡 P1 | stderr 读取竞态，错误信息丢失 | 运维排障困难 | 1-2 天 |
| 🟡 P1 | 输出缓冲截断丢失头部上下文 | 长任务结果不完整 | 1-2 天 |
| 🟡 P1 | HTTP 无认证 | 本地多用户安全隐患 | 1 天 |
| 🟡 P1 | 单事件循环瓶颈 | 高频输出时 HTTP 延迟升高 | 3-5 天 |
| 🟢 P2 | 全局变量依赖注入 | 阻碍多 worker 扩展 | 2-3 天 |
| 🟢 P2 | 审批时 WireSession 丢失直接杀进程 | 可用性降级过于激进 | 1 天 |
| 🟢 P2 | 持久化恢复后状态不一致 | 重启后状态显示错误 | 0.5 天 |

---

## 六、总体结论

本项目的通信方式在**当前目标环境（旧版 `kimi-cli`）下可以工作**，但存在明显的：

1. **向前兼容性断裂风险**（🔴 P0）：`--wire` 参数已移除，ACP 协议未适配。
2. **健壮性缺陷**（🟡 P1）：stderr 竞态、输出截断策略、行缓冲超时缺失。
3. **安全与扩展性债务**（🟡 P1 / 🟢 P2）：无认证、无限流、全局变量注入、单事件循环瓶颈。

**如果目标是长期维护或对接新版 `kimi-code`，通信层需要一次协议适配升级。** 建议优先解决 P0 级问题，确保项目在新版环境中可用；随后逐步消化 P1 级健壮性缺陷。

---

*本报告基于源码静态分析（commit 基准：2026-06-07）及 kimi-cli/kimi-code 公开文档动态整理。*
