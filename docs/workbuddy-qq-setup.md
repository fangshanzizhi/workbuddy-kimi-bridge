# WorkBuddy + QQ 操作手册：从 QQ 消息指挥 kimi-cli 干活

> 本文档描述如何搭建完整链路：**QQ 消息 → QQ Bot → WorkBuddy → bridge_api → bridge-core → kimi-cli**，实现通过手机/电脑 QQ 远程指挥本地 AI 执行任务。

---

## 1. 当前状态说明

### 1.1 已就绪的组件

| 组件 | 状态 | 说明 |
|------|------|------|
| bridge-core | ✅ 可用 | Python gRPC Core（当前为模拟器，用于开发和联调） |
| bridge_api | ✅ 可用 | FastAPI HTTP 服务，已跑通集成测试 |
| bridge-gateway | ✅ 可用 | Dashboard + WebSocket 可启动 |
| kimi-code CLI | ✅ 已安装 | 路径：`C:/Users/lenovo/.kimi-code/bin/kimi.exe` |
| workbuddy-integration.md | ✅ 已有 | WorkBuddy 调用 bridge 的 SDK 封装示例 |

### 1.2 还缺少的组件

| 组件 | 状态 | 说明 |
|------|------|------|
| QQ Bot | ❌ 未接入 | 需要选择 NapCat/LLOneBot/其他 QQ 协议端 |
| WorkBuddy 主程序 | ❌ 未接入 | 需要你自己有 WorkBuddy Claw 框架，或写一个最小转发器 |
| 真实 kimi CLI 接入 | ⚠️ 待实现 | 当前 bridge-core 是模拟器，后续需要接入 `kimi -p ... --output-format stream-json` 的真实输出 |

### 1.3 建议路线

**第一阶段（推荐现在做）**：用 `bridge-core` 跑通 **QQ → Bot → WorkBuddy → bridge_api** 全链路，验证消息流转和审批交互。

**第二阶段**：完善 `bridge-core` 的 wire session 实现，替换 mock，接入真实 `kimi acp` 子进程。

---

## 2. 架构链路

```
你（手机 QQ）
    │
    │ 发消息："帮我写个 Python 爬虫"
    ▼
┌─────────────────────────────────────┐
│  QQ Bot（NapCat / LLOneBot）        │
│  - 接收群聊/私聊消息                 │
│  - 过滤 @Bot / 指定关键词            │
│  - HTTP 转发给 WorkBuddy             │
└─────────────────────────────────────┘
    │ POST http://127.0.0.1:9000/qq-msg
    ▼
┌─────────────────────────────────────┐
│  WorkBuddy（本地 Python 服务）       │
│  - 解析消息提取 prompt               │
│  - 调用 bridge_api                   │
│  - 轮询任务状态                      │
│  - 遇到审批请求时回 QQ 让用户确认     │
└─────────────────────────────────────┘
    │ POST http://127.0.0.1:8742/task
    ▼
┌─────────────────────────────────────┐
│  bridge_api (Python/FastAPI)         │
│  - 任务管理、持久化、审批流           │
│  - 通过 gRPC 调用 bridge-core        │
└─────────────────────────────────────┘
    │ gRPC 127.0.0.1:50051
    ▼
┌─────────────────────────────────────┐
│  bridge-core                         │
│  - 启动 kimi-cli 子进程              │
│  - 通过 stdin/stdout Wire 协议通信   │
└─────────────────────────────────────┘
    │ stdin/stdout
    ▼
┌─────────────────────────────────────┐
│  kimi-code CLI                       │
│  - AI 推理、代码生成、文件操作         │
│  - 请求工具调用审批                   │
└─────────────────────────────────────┘
```

---

## 3. 环境准备

### 3.1 确认 kimi-code CLI 可用

```powershell
# Windows PowerShell / CMD
C:\Users\lenovo\.kimi-code\bin\kimi.exe --version
# 应输出：0.11.0
```

如果未来想让 bridge-core 直接驱动它，需要测试：

```powershell
kimi -p "1+1等于几" --output-format stream-json
```

### 3.2 安装 Python 依赖

```powershell
cd E:\work\kimi-bridge
py -m pip install -r requirements.txt
```

### 3.3 安装 Node.js 依赖（Dashboard/WS 需要）

```powershell
cd E:\work\kimi-bridge\bridge-gateway
npm install
```

### 3.4 QQ Bot 选择

推荐以下两种方案：

| 方案 | 难度 | 说明 |
|------|------|------|
| **NapCat** | 中等 | 基于 NTQQ 的 Bot 框架，支持 OneBot V11 HTTP，稳定 |
| **LLOneBot** | 简单 | QQ 插件，安装后作为本地 OneBot 服务端 |

这里以 **LLOneBot** 为例：

1. 下载 QQ NT 版 + LLOneBot 插件
2. 登录你的 QQ 小号（建议不要登录大号）
3. 在 LLOneBot 设置中开启 **HTTP 服务**，端口设为 `3003`
4. 在 LLOneBot 设置中配置 **HTTP 上报地址**：`http://127.0.0.1:9000/qq-msg`

这样，每次收到 QQ 消息，LLOneBot 就会自动 POST 到 WorkBuddy。

---

## 4. 启动顺序

### 4.1 步骤 1：启动 bridge-core

```powershell
cd E:\work\kimi-bridge
py bridge-core/server.py tcp:127.0.0.1:50051
```

你应该看到：

```
[bridge-core] gRPC server listening on tcp:127.0.0.1:50051
```

### 4.2 步骤 2：启动 bridge_api

```powershell
cd E:\work\kimi-bridge
set BRIDGE_API_CORE_ADDR=127.0.0.1:50051
py -m uvicorn bridge_api.main:create_app --factory --host 127.0.0.1 --port 8742
```

验证：浏览器访问 http://127.0.0.1:8742/health 应返回 JSON。

### 4.3 步骤 3：启动 QQ Bot

按 3.4 节的说明启动 LLOneBot 并登录 QQ。

### 4.4 步骤 4：启动 WorkBuddy 消息转发器

这是你自己需要写的一段代码，作为 QQ 和 bridge 之间的胶水层。

最小示例（保存为 `qq_bridge_bot.py`）：

```python
#!/usr/bin/env python3
"""
最小 QQ-Bridge 转发器
接收 LLOneBot / NapCat 的 HTTP 上报，调用 bridge_api 创建任务
"""

import json
import time
import httpx
from flask import Flask, request

app = Flask(__name__)

BRIDGE_URL = "http://127.0.0.1:8742"
QQ_BOT_API = "http://127.0.0.1:3003"  # LLOneBot HTTP API 地址
bridge = httpx.Client(base_url=BRIDGE_URL)
qq = httpx.Client(base_url=QQ_BOT_API)


def send_qq_msg(user_id: str, group_id: str | None, message: str):
    """回复 QQ 消息"""
    payload = {
        "message": message,
    }
    if group_id:
        payload["group_id"] = group_id
        qq.post("/send_group_msg", json=payload)
    else:
        payload["user_id"] = user_id
        qq.post("/send_private_msg", json=payload)


@app.post("/qq-msg")
def on_qq_message():
    data = request.json
    print("[QQ] 收到消息:", json.dumps(data, ensure_ascii=False))

    # 只处理文本消息，并且需要 @ 机器人或私聊
    msg_type = data.get("message_type")
    user_id = str(data.get("user_id"))
    group_id = data.get("group_id")
    raw_message = data.get("raw_message", "")

    # 简单过滤：只处理私聊，或群聊中 @ 机器人的消息
    if msg_type == "group" and "@你的机器人QQ号" not in raw_message:
        return {"status": "ignored"}

    # 提取 prompt（去掉 @ 机器人部分）
    prompt = raw_message.replace("@你的机器人QQ号", "").strip()
    if not prompt:
        return {"status": "ignored"}

    # 创建任务
    try:
        resp = bridge.post("/task", json={
            "prompt": prompt,
            "session_id": f"wb-qq-{user_id}-{int(time.time())}",
            "auto_approve": False,  # 安全起见，默认人工审批
        })
        task = resp.json()
        session_id = task["session_id"]
        send_qq_msg(user_id, group_id, f"🤖 任务已创建\nID: {session_id}\n正在执行，请稍候...")

        # 后台轮询（简单实现，生产环境应使用异步任务队列）
        def poll_and_reply(uid, gid, sid):
            while True:
                time.sleep(2)
                status = bridge.get(f"/task/{sid}").json()
                st = status["status"]

                if st == "awaiting_approval":
                    pending = status.get("pending_request", {})
                    cmd = pending.get("command", "未知命令")
                    desc = pending.get("description", "")
                    send_qq_msg(uid, gid, f"⚠️ 请求审批\n命令: {cmd}\n说明: {desc}\n请回复：同意 {sid} 或 拒绝 {sid}")
                    # 实际应等待用户回复，这里简化处理
                    time.sleep(10)
                    bridge.post(f"/task/{sid}/approve", json={"approved": True, "reason": "默认通过"})
                    continue

                if st in ("finished", "error", "stopped", "timeout"):
                    logs = bridge.get(f"/task/{sid}/logs", params={"tail": 30}).json()
                    output = "\n".join(logs.get("lines", []))
                    if len(output) > 2000:
                        output = output[-2000:]
                    send_qq_msg(uid, gid, f"✅ 任务完成 ({st})\n\n{output}")
                    break

        import threading
        threading.Thread(target=poll_and_reply, args=(user_id, group_id, session_id), daemon=True).start()

    except Exception as e:
        send_qq_msg(user_id, group_id, f"❌ 创建任务失败: {e}")

    return {"status": "ok"}


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=9000)
```

启动：

```powershell
py -m pip install flask
py qq_bridge_bot.py
```

### 4.5 步骤 5：启动 Dashboard（可选）

```powershell
cd E:\work\kimi-bridge\bridge-gateway
npm run dev      # Dashboard http://127.0.0.1:3000
npm run ws       # WebSocket ws://127.0.0.1:3001
```

---

## 5. 测试流程

### 5.1 给 QQ 机器人发消息

在 QQ 中私聊机器人：

```
帮我写一个 Python 快速排序
```

### 5.2 预期交互

```
你：帮我写一个 Python 快速排序
机器人：🤖 任务已创建
       ID: wb-qq-123456-1699999999
       正在执行，请稍候...
机器人：⚠️ 请求审批
       命令: write_file quicksort.py
       说明: 创建文件
       请回复：同意 xxx 或 拒绝 xxx
（10秒后默认通过）
机器人：✅ 任务完成 (finished)
       def quicksort(arr):
           ...
```

### 5.3 查看详细输出

浏览器打开 http://127.0.0.1:3000 可以查看 Dashboard 实时任务状态。

---

## 6. 接入真实 kimi CLI

当前 `bridge-core` 是 Python 模拟器，只会输出模拟的 AI 响应和事件。要让它真正驱动 kimi-code CLI，需要修改 `bridge-core/server.py` 中的 `Spawn` 实现，改为启动真实的 `kimi` 子进程。

### 6.1 最小真实接入示例

在 `bridge-core/server.py` 的 `Spawn` 方法中，将模拟生命周期替换为：

```python
import subprocess

proc = subprocess.Popen(
    ["kimi", "-p", prompt, "--output-format", "stream-json"],
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
)
# 然后启动线程读取 stdout，将输出行转换为 text_part 事件
```

### 6.2 注意事项

- `kimi -p` 是单次 prompt 模式，执行完自动退出，适合简单问答
- `kimi acp` 是 Agent Client Protocol 模式，适合长会话和工具调用
- 如果需要审批流，需要解析 kimi 的输出，识别工具调用请求，再发送 approval_request 事件

### 6.3 不接入真实 CLI 的替代方案

如果你只是想让 QQ 机器人直接调用 kimi，可以绕过 bridge：

```python
import subprocess

result = subprocess.run(
    ["kimi", "-p", prompt, "--output-format", "stream-json"],
    capture_output=True, text=True
)
print(result.stdout)
```

但这会失去 bridge 提供的任务管理、状态监控、审批流、Dashboard 可视化等能力。

---

## 7. 配置文件速查

### 7.1 bridge-core 监听地址

```
# bridge-core 当前为 Python 实现，无需 cargo 配置
```

启动参数：

```bash
bridge-core --listen tcp:127.0.0.1:50051
# 或
bridge-core --listen unix:/tmp/bridge-core.sock
```

### 7.2 bridge_api 环境变量

```powershell
set BRIDGE_API_CORE_ADDR=127.0.0.1:50051
set BRIDGE_API_HOST=127.0.0.1
set BRIDGE_API_PORT=8742
set BRIDGE_API_REDIS_URL=redis://localhost:6379
```

### 7.3 QQ Bot HTTP 上报

LLOneBot 设置：

```
HTTP 服务端口: 3003
HTTP 上报地址: http://127.0.0.1:9000/qq-msg
消息上报格式: JSON
```

---

## 8. 常见问题

| 问题 | 原因 | 解决 |
|------|------|------|
| QQ 消息没触发 WorkBuddy | HTTP 上报地址配置错误 | 检查 LLOneBot 的上报地址是否为 `http://127.0.0.1:9000/qq-msg` |
| WorkBuddy 调用 bridge_api 失败 | bridge_api 没启动或端口冲突 | 检查 `http://127.0.0.1:8742/health` |
| bridge_api 报 gRPC 错误 | bridge-core / mock 没启动 | 检查端口 50051 是否有服务 |
| bridge-core 没有真实 AI 输出 | 当前为模拟器 | 参考 6.1 接入真实 kimi 子进程 |
| kimi 命令找不到 | PATH 中没加 `.kimi-code/bin` | 在环境变量 PATH 中添加 `C:\Users\lenovo\.kimi-code\bin` |

---

## 9. 总结

**现在就能做到的**：

1. 启动 `bridge-core` + `bridge_api` + QQ Bot + WorkBuddy 转发器
2. 从 QQ 发消息给机器人
3. WorkBuddy 调用 bridge_api 创建任务
4. mock 返回模拟输出，机器人将结果发回 QQ
5. 通过 Dashboard 实时查看任务状态

**还不能直接做到的**：

1. 让 bridge-core 直接驱动 `kimi` 子进程，将真实输出转为 bridge 事件流
2. 让 AI 实际执行文件操作 / 代码运行（mock 只是模拟）

**建议现在执行的命令**：

```powershell
# 终端 1
py bridge-core/server.py tcp:127.0.0.1:50051

# 终端 2
set BRIDGE_API_CORE_ADDR=127.0.0.1:50051
py -m uvicorn bridge_api.main:create_app --factory --host 127.0.0.1 --port 8742

# 终端 3（启动 QQ Bot 后）
py qq_bridge_bot.py

# 终端 4（可选 Dashboard）
cd bridge-gateway
npm run ws
npm run dev
```

然后打开 QQ，私聊你的机器人发一条消息测试。
