# kimi-bridge v2.0 交付总结

> 项目完成时间：2026-06-09

---

## 一、项目目标

让 **WorkBuddy（QQ 机器人）** 能够通过 **MCP 协议** 调用本地 **kimi-code CLI**，实现远程通过 QQ 消息控制本地 AI 执行任务（写代码、操作文件、查询信息等）。

---

## 二、最终架构

```
QQ 消息
   ↓
WorkBuddy（AI Agent）
   ↓  MCP Streamable HTTP
bridge-mcp-server:9001
   ↓  HTTP REST
bridge-api:8742
   ↓  gRPC
bridge-core:50051
   ↓  subprocess
kimi-code CLI（本地执行）
```

| 组件 | 职责 | 端口 |
|------|------|------|
| bridge-core | 真实进程调度核心，spawn kimi 子进程，采集 stdout 输出并转为 gRPC 事件流 | 50051 |
| bridge-api | HTTP API 层，管理 session store，转发事件到上层 | 8742 |
| bridge-mcp-server | MCP 服务器，暴露 7 个工具供 WorkBuddy 调用 | 9001 |

---

## 三、核心功能验证

### 3.1 测试用例：简单问答

**输入**：`"1+1等于几"`  
**结果**：6 秒完成，输出 `"1 + 1 = 2"` ✅  
**状态流转**：`started` → `running` → `finished`

### 3.2 测试用例：中文问候

**输入**：`"你好"`  
**结果**：15 秒完成，输出正常中文回复 ✅  
**状态流转**：`started` → `running` → `finished`

---

## 四、问题排查记录

### 4.1 事件流断裂（核心 Bug）

**现象**：任务状态永远是 `started`，`run_task` 轮询到 120 秒超时，WorkBuddy 报"监控失败"。

**根因**：
- bridge-core 的 `SubscribeEvents` 只返回 `__system__` 心跳事件
- 真正的任务事件（`initialized`、`text_part`、`process_exit`）被塞进 `SendPrompt` 的队列
- **但没有任何代码调用 `SendPrompt`**，导致 bridge-api 永远收不到事件
- bridge-api 的 session_store 状态不更新，任务永远卡在 `started`

**修复**：
- bridge-core 新增全局事件队列 `_global_event_queue`
- `_put_event` 同时向 session 队列和全局队列广播
- `SubscribeEvents` 从全局队列消费真正的任务事件

### 4.2 `__system__ not found` 日志噪音

**现象**：bridge-api 日志持续报错 `session __system__ not found`。

**根因**：`SubscribeEvents` 先发送 `__system__` 心跳事件，bridge-api 的 `_handle_event` 找不到该 session。

**修复**：非致命错误，属于正常的连接保持机制。不影响功能，可忽略。

### 4.3 WorkBuddy 超时终止任务

**现象**：session `wb-3dcf20cf` 被 WorkBuddy 主动 stop，output 为空。

**根因**：MCP 配置 timeout 仅 120 秒，kimi 执行复杂任务可能超过此时间，WorkBuddy 超时后调用 stop。

**修复**：MCP timeout 从 120000ms → **300000ms**（5 分钟），`run_task` 默认超时同步改为 300 秒。

### 4.4 `-p` 与 `-y` 参数冲突

**现象**：kimi 报错 `Cannot combine --prompt with --yolo`。

**根因**：错误地在 bridge-core 的命令中添加了 `-y` 参数。

**修复**：移除 `-y`。kimi 的 `-p` 模式下会自动执行工具调用，无需额外参数。

### 4.5 Git Bash 找不到

**现象**：kimi 报错 `Git Bash was not found on this Windows host`。

**根因**：bridge-core 启动时没有继承 `KIMI_SHELL_PATH` 环境变量。

**修复**：bridge-core 自动检测常见 Git Bash 路径（`D:\Program Files\Git\bin\bash.exe` 等）作为 fallback。

---

## 五、部署配置

### 5.1 WorkBuddy MCP 配置

文件路径：
```
C:\Users\lenovo\.workbuddy\connectors\9c3aa9ee-6510-4972-8713-d15ed2202415\mcp.json
```

配置内容：
```json
{
  "mcpServers": {
    "kimi-bridge": {
      "type": "streamable-http",
      "url": "http://127.0.0.1:9001/mcp",
      "timeout": 300000
    }
  }
}
```

**注意**：修改 timeout 后需**重启 WorkBuddy** 生效。

### 5.2 启动方式

运行 `start-all.ps1` 一键启动三个服务：

```powershell
# 管理员 PowerShell
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope Process
.\start-all.ps1
```

---

## 六、使用方式

### 6.1 通过 QQ 给 WorkBuddy 发消息

示例指令：

> "用 kimi 帮我写一个 Python 快速排序，保存到 `C:/Users/lenovo/Documents/quicksort.py`"

WorkBuddy 会自动：
1. 识别需求，调用 MCP `run_task` 工具
2. bridge-mcp-server 创建任务 → bridge-api → bridge-core
3. bridge-core 启动 `kimi -p "..." --output-format stream-json`
4. kimi 执行任务（写代码、操作文件等）
5. 任务完成后，结果返回给 WorkBuddy
6. WorkBuddy 在 QQ 回复执行结果

### 6.2 重要使用提示

**文件操作必须使用绝对路径**，因为 kimi-code CLI 不会自动使用子进程的工作目录。

✅ 正确：`C:/Users/lenovo/Documents/project/hello.py`  
❌ 错误：`./hello.py` 或 `hello.py`

---

## 七、项目文件清单

| 文件 | 说明 |
|------|------|
| `bridge-core/server.py` | gRPC 核心调度器（真实子进程模式） |
| `bridge_api/` | FastAPI HTTP 层 |
| `bridge-mcp-server.py` | MCP 服务器 |
| `start-all.ps1` | 一键启动脚本 |
| `requirements.txt` | Python 依赖 |
| `dev_files/prd.md` | 产品需求文档 |
| `dev_files/system_design.md` | 系统设计文档 |
| `dev_files/detailed_design.md` | 详细设计文档 |
| `dev_files/delivery_summary.md` | 本交付总结 |

---

## 八、后续建议

1. **日志降噪**：bridge-api 的 `__system__` 报错可通过在 `_handle_event` 中过滤该 session 来消除。
2. **持久化**：bridge-api 的 `SessionStore` 已支持持久化到磁盘，可在 `config.py` 中配置 `persist_path`。
3. **并发控制**：`max_concurrent_tasks` 默认为 5，可根据机器性能调整。
4. **安全加固**：当前 `-p` 模式下 kimi 会自动执行所有工具调用，建议在敏感环境加审批层。

---

## 九、交付状态

**✅ 项目完成交付**

- 架构重构完成（v2.0 三层架构）
- 真实调度器替代模拟器
- MCP 服务器接入 WorkBuddy
- 跨层集成测试通过
- 端到端链路验证通过（QQ → WorkBuddy → MCP → bridge → kimi-cli）

---

*文档生成时间：2026-06-09*  
*kimi-bridge v2.0*
