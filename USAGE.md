# kimi-bridge v2.0 使用说明

本文档说明如何启动各层组件，以及 workbuddy（调用方）如何与 bridge 交互。

---

## 1. 架构与端口

| 组件 | 用途 | 默认地址 | 说明 |
|------|------|----------|------|
| bridge-core | Python gRPC Core | `tcp:127.0.0.1:50051` | 模拟/管理子进程生命周期，发布事件流 |
| bridge_api | Python 编排器 | `http://127.0.0.1:8742` | FastAPI，提供任务/审批/监控 HTTP API |
| bridge-gateway (WebSocket) | 实时消息网关 | `ws://127.0.0.1:3001` | 推送任务事件到浏览器/客户端 |
| bridge-gateway (Dashboard) | 可视化面板 | `http://127.0.0.1:3000` | Next.js 前端 |

---

## 2. 环境准备

### 2.1 Python 依赖

```bash
py -m pip install -r requirements.txt
```

关键包：`fastapi`, `uvicorn`, `httpx`, `grpcio`, `grpcio-tools`, `pydantic`, `pydantic-settings`, `pytest`

### 2.2 Node.js 依赖（Dashboard/WS 需要）

```bash
cd bridge-gateway
npm install
```

---

## 3. 启动各层组件

### 3.1 启动 bridge-core

```bash
cd /e/work/kimi-bridge
py bridge-core/server.py tcp:127.0.0.1:50051
```

当前 `bridge-core` 是 Python 实现，模拟完整的子进程生命周期事件（启动、输出、审批、退出），用于开发和联调。

### 3.2 启动 bridge_api

```bash
cd /e/work/kimi-bridge
set BRIDGE_API_CORE_ADDR=127.0.0.1:50051
py -m uvicorn bridge_api.main:create_app --factory --host 127.0.0.1 --port 8742
```

### 3.3 启动 MCP 服务器（供 WorkBuddy 接入）

```bash
cd /e/work/kimi-bridge
py -m uvicorn bridge-mcp-server:app --host 127.0.0.1 --port 9001
```

WorkBuddy 通过 `http://127.0.0.1:9001/mcp` 发现 bridge 的工具能力。

### 3.4 启动 WebSocket 网关

```bash
cd /e/work/kimi-bridge/bridge-gateway
set WS_PORT=3001
npm run ws
```

### 3.5 启动 Dashboard（开发模式）

```bash
cd /e/work/kimi-bridge/bridge-gateway
npm run dev
```

### 3.5 环境变量说明

| 变量 | 作用 | 示例 |
|------|------|------|
| `BRIDGE_API_CORE_ADDR` | bridge_api 连接的 gRPC 地址 | `127.0.0.1:50051` |
| `BRIDGE_API_HOST` | bridge_api HTTP 监听地址 | `127.0.0.1` |
| `BRIDGE_API_PORT` | bridge_api HTTP 端口 | `8742` |
| `BRIDGE_API_REDIS_URL` | Redis 地址（可选） | `redis://localhost:6379` |
| `BRIDGE_API_PERSIST_PATH` | 任务持久化文件路径 | `/tmp/kimi_logs/sessions.json` |
| `WS_PORT` | WebSocket 端口 | `3001` |
| `REDIS_URL` | Gateway Redis 地址 | `redis://localhost:6379` |

---

## 4. HTTP API 接口

baseURL：`http://127.0.0.1:8742`

### 4.1 健康检查

```bash
curl http://127.0.0.1:8742/health
```

响应：

```json
{
  "status": "ok",
  "cpu_percent": 0.0,
  "memory_percent": 0.0,
  "kimi_processes": 0,
  "uptime_sec": 0.0
}
```

### 4.2 创建任务

```bash
curl -X POST http://127.0.0.1:8742/task \
  -H "Content-Type: application/json" \
  -d '{"prompt": "帮我写一个 Python 快速排序"}'
```

响应：

```json
{
  "session_id": "wb-a1b2c3d4",
  "status": "started",
  "pid": 10001
}
```

### 4.3 查询任务状态

```bash
curl http://127.0.0.1:8742/task/wb-a1b2c3d4
```

响应：

```json
{
  "session_id": "wb-a1b2c3d4",
  "status": "running",
  "pid": 10001,
  "cpu_percent": 0.0,
  "memory_mb": 0.0,
  "elapsed_sec": 12.34,
  "output": "正在分析需求...",
  "tool_calls_count": 0,
  "pending_request": null
}
```

### 4.4 查询任务日志

```bash
curl "http://127.0.0.1:8742/task/wb-a1b2c3d4/logs?tail=50"
```

### 4.5 任务列表

```bash
curl http://127.0.0.1:8742/tasks
```

### 4.6 停止任务

```bash
curl -X POST http://127.0.0.1:8742/task/wb-a1b2c3d4/stop
```

### 4.7 提交审批

当任务状态为 `awaiting_approval` 时：

```bash
curl -X POST http://127.0.0.1:8742/task/wb-a1b2c3d4/approve \
  -H "Content-Type: application/json" \
  -d '{"approved": true, "reason": "同意执行"}'
```

### 4.8 监控指标

```bash
curl http://127.0.0.1:8742/metrics
```

---

## 5. workbuddy 调用示例

workbuddy 作为调用方，只需与 `bridge_api` 的 HTTP 接口交互。

### 5.1 Python 调用示例

```python
import httpx
import time

BASE_URL = "http://127.0.0.1:8742"


def create_task(prompt: str) -> str:
    """创建任务，返回 session_id"""
    r = httpx.post(
        f"{BASE_URL}/task",
        json={"prompt": prompt},
    )
    r.raise_for_status()
    return r.json()["session_id"]


def wait_for_task(session_id: str, timeout: float = 120.0) -> dict:
    """轮询任务状态直到完成或超时"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = httpx.get(f"{BASE_URL}/task/{session_id}")
        r.raise_for_status()
        data = r.json()
        if data["status"] in ("finished", "error", "stopped", "timeout"):
            return data
        if data["status"] == "awaiting_approval":
            # 自动通过审批，实际业务中应弹窗让用户确认
            approve(session_id, approved=True, reason="自动审批")
        time.sleep(1.0)
    raise TimeoutError(f"task {session_id} did not finish in time")


def approve(session_id: str, approved: bool, reason: str = "") -> dict:
    """提交审批"""
    r = httpx.post(
        f"{BASE_URL}/task/{session_id}/approve",
        json={"approved": approved, "reason": reason},
    )
    r.raise_for_status()
    return r.json()


def stop_task(session_id: str) -> dict:
    """停止任务"""
    r = httpx.post(f"{BASE_URL}/task/{session_id}/stop")
    r.raise_for_status()
    return r.json()


# 完整调用流程
if __name__ == "__main__":
    session_id = create_task("写一个 Python 快速排序并解释")
    print(f"任务已创建: {session_id}")

    result = wait_for_task(session_id)
    print(f"任务完成: {result['status']}")
    print(f"输出:\n{result['output']}")
```

### 5.2 JavaScript / TypeScript 调用示例

```typescript
const BASE_URL = 'http://127.0.0.1:8742';

async function createTask(prompt: string): Promise<string> {
  const res = await fetch(`${BASE_URL}/task`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ prompt }),
  });
  const data = await res.json();
  return data.session_id;
}

async function getTask(sessionId: string) {
  const res = await fetch(`${BASE_URL}/task/${sessionId}`);
  return res.json();
}

async function approve(sessionId: string, approved: boolean, reason = '') {
  const res = await fetch(`${BASE_URL}/task/${sessionId}/approve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ approved, reason }),
  });
  return res.json();
}

async function waitForTask(sessionId: string, timeoutSec = 120) {
  const deadline = Date.now() + timeoutSec * 1000;
  while (Date.now() < deadline) {
    const task = await getTask(sessionId);
    if (['finished', 'error', 'stopped', 'timeout'].includes(task.status)) {
      return task;
    }
    if (task.status === 'awaiting_approval') {
      await approve(sessionId, true, 'auto approve');
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
  throw new Error('timeout');
}

// 使用
async function main() {
  const sessionId = await createTask('写一个 Python 快速排序');
  console.log('created:', sessionId);
  const result = await waitForTask(sessionId);
  console.log('done:', result.status);
  console.log('output:', result.output);
}
main();
```

### 5.3 WebSocket 订阅实时事件

```typescript
const ws = new WebSocket('ws://127.0.0.1:3001');

ws.onopen = () => {
  // 订阅指定任务
  ws.send(JSON.stringify({ action: 'subscribe', session_id: 'wb-a1b2c3d4' }));
  // 或订阅全部任务
  // ws.send(JSON.stringify({ action: 'subscribe', session_id: '__all__' }));
};

ws.onmessage = (event) => {
  const msg = JSON.parse(event.data);
  console.log('event:', msg);
  // 可能收到的事件类型：
  // { type: 'connected', client_id: 'xxx' }
  // { type: 'subscribed', session_id: 'wb-a1b2c3d4' }
  // { kind: 'text_part', session_id: '...', text: '...' }
  // { kind: 'approval_request', session_id: '...', request_id: '...', command: '...' }
};
```

---

## 6. 常用测试命令

### 6.1 运行单元测试

```bash
cd /e/work/kimi-bridge
py -m pytest tests/ -q
```

### 6.2 运行跨层集成测试

```bash
cd /e/work/kimi-bridge
py tests/rebuild_integration_test.py
```

### 6.3 Gateway 构建验证

```bash
cd /e/work/kimi-bridge/bridge-gateway
npx tsc --noEmit
npm run build
```

---

## 7. 启动顺序建议

```
1. bridge-core
   └─ 确认 127.0.0.1:50051 可连接

2. bridge_api
   └─ 确认 /health 返回 200

3. bridge-gateway WebSocket
   └─ 确认 ws://127.0.0.1:3001 可连接

4. bridge-gateway Dashboard (可选)
   └─ 浏览器访问 http://127.0.0.1:3000

5. workbuddy
   └─ 调用 POST /task 开始任务
```

---

## 8. 故障排查

| 现象 | 可能原因 | 解决 |
|------|----------|------|
| `ModuleNotFoundError: No module named 'httpx'` | Python 依赖未安装 | `py -m pip install -r requirements.txt` |
| bridge_api 报 gRPC 连接失败 | bridge-core 未启动或地址错误 | 检查 `BRIDGE_API_CORE_ADDR` 和 core 是否监听 |
| Dashboard 白屏 | Next.js 未启动或端口冲突 | 检查 `npm run dev` 日志 |
| QQ 消息没触发 WorkBuddy | QQ Bot HTTP 上报地址错误 | 参考 docs/workbuddy-qq-setup.md |
| kimi 创建的文件找不到 | prompt 中使用了相对路径 | 在 prompt 中使用绝对路径，如 `C:/Users/xxx/Documents/file.txt` |
