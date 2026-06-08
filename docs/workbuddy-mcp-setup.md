# WorkBuddy MCP 接入指南

> 让 WorkBuddy 通过标准 MCP 协议发现和使用 kimi-bridge 的能力。

---

## 1. 为什么用 MCP？

刚才检查了你的 WorkBuddy 配置后，发现它**原生支持 MCP (Model Context Protocol)**：

- `~/.workbuddy/settings.json` 里已经配置了 **QQ 连接器**
- `~/.workbuddy/.mcp.json` 里已经有一个 `connector-proxy`
- `~/.workbuddy/connectors/<id>/mcp.json` 里有各种腾讯系 connector 的 MCP 配置

这意味着：WorkBuddy 本身就是你的 QQ 消息入口 + AI 决策大脑。我们不需要再写 QQ Bot 转发器，只需要**把 bridge 包装成一个 MCP 服务器**，WorkBuddy 就能自动"了解" bridge 的能力并在对话中调用它。

---

## 2. 架构链路

```
你（手机 QQ）
    │
    │ 发消息："帮我写个爬虫"
    ▼
┌─────────────────────────────────────┐
│  WorkBuddy（已配置 QQ 连接器）       │
│  - AI 理解你的意图                   │
│  - 发现 MCP 工具：create_task        │
│  - 调用 MCP 工具把 prompt 传给 bridge│
└─────────────────────────────────────┘
    │ MCP over HTTP
    ▼
┌─────────────────────────────────────┐
│  bridge-mcp-server (port 9001)       │
│  - 把 MCP 调用翻译为 bridge_api HTTP │
└─────────────────────────────────────┘
    │ HTTP
    ▼
┌─────────────────────────────────────┐
│  bridge_api (port 8742)              │
│  - 任务管理、持久化、审批流           │
└─────────────────────────────────────┘
    │ gRPC
    ▼
┌─────────────────────────────────────┐
│  bridge-core (port 50051)            │
│  - 启动 kimi-code CLI 子进程         │
│  - 采集 stdout 输出                  │
└─────────────────────────────────────┘
    │ stdin/stdout
    ▼
┌─────────────────────────────────────┐
│  kimi-code CLI                       │
│  - AI 推理、代码生成、文件操作         │
└─────────────────────────────────────┘
```

---

## 3. 启动全部服务

### 3.1 启动 bridge-core

```powershell
cd E:\work\kimi-bridge
set KIMI_SHELL_PATH=D:\Program Files\Git\bin\bash.exe
py bridge-core/server.py tcp:127.0.0.1:50051
```

### 3.2 启动 bridge_api

```powershell
cd E:\work\kimi-bridge
set BRIDGE_API_CORE_ADDR=127.0.0.1:50051
py -m uvicorn bridge_api.main:create_app --factory --host 127.0.0.1 --port 8742
```

### 3.3 启动 MCP 服务器

```powershell
cd E:\work\kimi-bridge
py -m uvicorn bridge-mcp-server:app --host 127.0.0.1 --port 9001
```

启动后，MCP 服务器会暴露在 `http://127.0.0.1:9001/mcp`。

### 3.4 启动 WorkBuddy

正常启动你的 WorkBuddy 桌面应用，确保 QQ 连接器在线。

---

## 4. 在 WorkBuddy 中注册 MCP 服务器

### 4.1 找到你的 connector ID

```powershell
dir C:\Users\lenovo\.workbuddy\connectors\
```

你会看到一个类似 `9c3aa9ee-6510-4972-8713-d15ed2202415` 的目录。

### 4.2 编辑 MCP 配置

打开：

```
C:\Users\lenovo\.workbuddy\connectors\<你的ID>\mcp.json
```

添加 kimi-bridge：

```json
{
  "mcpServers": {
    "kimi-bridge": {
      "type": "streamable-http",
      "url": "http://127.0.0.1:9001/mcp",
      "timeout": 120000
    }
  }
}
```

### 4.3 重启 WorkBuddy

关闭并重新打开 WorkBuddy，让它加载新的 MCP 工具。

---

## 5. WorkBuddy 能发现哪些工具？

注册成功后，WorkBuddy 的 AI 会自动了解以下工具：

| 工具名 | 用途 |
|--------|------|
| `create_task` | 创建新任务，让 kimi 执行 prompt |
| `get_task_status` | 查询任务状态 |
| `get_task_logs` | 获取任务输出日志 |
| `list_tasks` | 列出所有任务 |
| `stop_task` | 停止任务 |
| `approve_task` | 审批任务 |
| `run_task` | 创建并轮询任务直到完成 |

---

## 6. 用户交互示例

### 场景 1：简单问答

**你（QQ）**：`帮我解释一下什么是协程`

**WorkBuddy 内部决策**：
- 用户想获取知识
- 调用 `run_task(prompt="帮我解释一下什么是协程")`
- 等待任务完成
- 把结果发回 QQ

**WorkBuddy 回复**：
> 协程是一种可以暂停和恢复的函数，类似于线程但更加轻量……

### 场景 2：代码生成

**你（QQ）**：`帮我写一个 Python 爬虫抓取 example.com 的标题`

**WorkBuddy 内部决策**：
- 调用 `create_task(prompt="...")`
- 轮询 `get_task_status`
- 如果状态是 `finished`，调用 `get_task_logs` 获取代码
- 把代码发回 QQ

### 场景 3：文件操作（使用绝对路径）

**你（QQ）**：`在 C:/Users/lenovo/Documents 创建一个 hello.txt，内容为 hello world`

**WorkBuddy 内部决策**：
- 调用 `create_task(prompt="在 C:/Users/lenovo/Documents 创建一个 hello.txt，内容为 hello world")`
- 轮询状态
- 任务完成后把结果发回 QQ

> **重要**：kimi-code CLI 不会自动使用子进程的工作目录。如果要求创建/修改文件，**必须在 prompt 中使用绝对路径**（如 `C:/Users/lenovo/Documents/project/hello.py`），否则文件可能写到不可预期的位置。

---

## 7. 故障排查

| 现象 | 检查项 |
|------|--------|
| WorkBuddy 说找不到工具 | 检查 MCP 配置 JSON 语法；确认 `url` 是 `http://127.0.0.1:9001/mcp` |
| MCP 服务器连不上 | 确认 `bridge-mcp-server` 已启动；确认端口 9001 没被占用 |
| bridge_api 报错 | 确认 `bridge-core` 已启动；确认 `BRIDGE_API_CORE_ADDR=127.0.0.1:50051` |
| kimi 不执行 | 确认 `KIMI_SHELL_PATH` 环境变量指向有效的 `bash.exe` |
| QQ 消息没触发 | 在 WorkBuddy 里检查 QQ 连接器是否在线 |

---

## 8. 当前局限

1. **文件操作需使用绝对路径**：kimi-code CLI 的 `Write` 等工具不会自动使用子进程的 `cwd`。如果用户要求创建文件，必须在 prompt 中写绝对路径（如 `C:/Users/lenovo/Documents/hello.txt`）。

2. **审批流是通知性质的**：`kimi -p` 会自动执行工具，bridge 只会在事后发送 `approval_request` 事件。真正的"先审批再执行"需要 `kimi acp` 模式。

3. **不支持长会话**：每次 `create_task` 都是独立的 `kimi -p` 调用，没有上下文记忆。如需上下文，需要实现 session 复用。

4. **输出不是逐字流式**：`kimi --output-format stream-json` 返回的是最终结果，bridge 会把它拆成多个 `text_part` 片段模拟流式效果。

---

## 9. 与传统 QQ Bot 方案对比

| 方案 | 复杂度 | 推荐度 |
|------|--------|--------|
| **MCP 接入（本文）** | 低 | ⭐⭐⭐ 推荐 |
| 自己写 QQ Bot 转发器 | 中 | 备选 |

MCP 接入的优势：
- WorkBuddy 已经帮你接好了 QQ
- AI 自动决定什么时候调用 bridge
- 不需要维护额外的 QQ Bot 进程
- 标准协议，未来可扩展更多工具
