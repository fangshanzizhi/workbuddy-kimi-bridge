# WorkBuddy 集成 kimi-bridge 指南

> 本文档面向 WorkBuddy Claw 开发者，展示 WorkBuddy 如何通过 HTTP API 调用 kimi-bridge，指挥 kimi-cli 完成用户指定的任务。

---

## 1. 架构链路

```
用户（QQ/微信）
    │
    ▼
WorkBuddy（本地进程）
    │ ① 意图解析："帮我写一个Python爬虫"
    │ ② 调用 bridge HTTP API
    ▼
kimi-bridge（127.0.0.1:8742）
    │ ③ 启动 kimi-cli 子进程
    │ ④ Wire 协议握手（JSON-RPC over stdin/stdout）
    ▼
kimi-cli（本地子进程）
    │ ⑤ AI 推理、工具执行（ls/cat/write_file 等）
    │ ⑥ 返回结果/请求审批
    ▲
    │ ⑦ 状态/输出实时同步
WorkBuddy ◄──── ⑧ 向用户展示结果
```

**WorkBuddy 的职责**：
- 解析用户自然语言意图，提取 prompt
- 生成唯一的 `session_id`（如 `wb-{timestamp}-{user_id}`）
- 调用 bridge API 投递任务、轮询状态、处理审批
- 将任务结果格式化后返回给用户

**kimi-bridge 的职责**：
- 将 HTTP 请求翻译为 Wire 协议
- 托管 kimi-cli 子进程生命周期
- 实时同步任务状态、输出、资源占用
- 拦截工具调用审批请求，等待 WorkBuddy 决策

---

## 2. 集成 Client 封装

WorkBuddy 侧推荐封装一个 `KimiBridgeClient`：

```python
import httpx
import time
from typing import Optional, Callable

class KimiBridgeClient:
    """WorkBuddy 侧的 kimi-bridge 客户端封装"""

    def __init__(self, base_url: str = "http://127.0.0.1:8742", token: Optional[str] = None):
        headers = {}
        if token:
            headers["X-Bridge-Token"] = token
        self.client = httpx.Client(base_url=base_url, headers=headers, timeout=30)

    # ── 任务管理 ──────────────────────────────

    def create_task(
        self,
        prompt: str,
        session_id: Optional[str] = None,
        timeout: int = 600,
        auto_approve: bool = False,
        cwd: Optional[str] = None,
    ) -> dict:
        """创建任务，返回 {session_id, status, pid}"""
        payload = {"prompt": prompt, "timeout": timeout, "auto_approve": auto_approve}
        if session_id:
            payload["session_id"] = session_id
        if cwd:
            payload["cwd"] = cwd
        resp = self.client.post("/task", json=payload)
        resp.raise_for_status()
        return resp.json()

    def get_task(self, session_id: str) -> dict:
        """查询任务状态"""
        resp = self.client.get(f"/task/{session_id}")
        resp.raise_for_status()
        return resp.json()

    def get_logs(self, session_id: str, tail: int = 50) -> dict:
        """拉取日志"""
        resp = self.client.get(f"/task/{session_id}/logs", params={"tail": tail})
        resp.raise_for_status()
        return resp.json()

    def stop_task(self, session_id: str) -> dict:
        """停止任务"""
        resp = self.client.post(f"/task/{session_id}/stop")
        resp.raise_for_status()
        return resp.json()

    def list_tasks(self) -> dict:
        """查询任务列表"""
        resp = self.client.get("/tasks")
        resp.raise_for_status()
        return resp.json()

    # ── 审批 ──────────────────────────────────

    def approve(self, session_id: str, approved: bool = True, reason: str = "") -> dict:
        """提交审批决策"""
        resp = self.client.post(
            f"/task/{session_id}/approve",
            json={"approved": approved, "reason": reason},
        )
        resp.raise_for_status()
        return resp.json()

    # ── 监控 ──────────────────────────────────

    def health(self) -> dict:
        resp = self.client.get("/health")
        resp.raise_for_status()
        return resp.json()

    # ── 高级：带审批回调的阻塞式任务执行 ────────

    def run_task(
        self,
        prompt: str,
        session_id: Optional[str] = None,
        timeout: int = 600,
        poll_interval: float = 1.0,
        on_approval_request: Optional[Callable[[dict], bool]] = None,
    ) -> dict:
        """
        阻塞式执行任务，自动轮询状态，遇到审批请求时调用回调函数。

        on_approval_request: 回调函数接收 pending_request 字典，返回 True/False 表示批准/拒绝
        返回任务最终状态字典
        """
        task = self.create_task(
            prompt=prompt,
            session_id=session_id,
            timeout=timeout,
            auto_approve=(on_approval_request is None),  # 无回调则自动审批
        )
        sid = task["session_id"]

        while True:
            time.sleep(poll_interval)
            status = self.get_task(sid)

            if status["status"] == "awaiting_approval":
                pending = status.get("pending_request")
                if on_approval_request and pending:
                    decision = on_approval_request(pending)
                    self.approve(sid, approved=decision, reason="WorkBuddy auto" if decision else "Rejected by policy")
                else:
                    # 没有回调但出现了审批，自动拒绝以防风险
                    self.approve(sid, approved=False, reason="No approval handler configured")
                continue

            if status["status"] in ("finished", "error", "timeout", "stopped"):
                # 任务结束，拉取最终日志
                logs = self.get_logs(sid, tail=100)
                status["logs"] = logs.get("lines", [])
                return status
```

---

## 3. 典型场景示例

### 3.1 场景一：简单问答（自动审批）

用户说："帮我解释一下什么是协程"

```python
client = KimiBridgeClient()

# 自动审批模式，kimi-cli 的所有工具调用自动放行
result = client.run_task(
    prompt="请用通俗的语言解释什么是协程（Coroutine）",
    session_id="wb-qa-001",
    auto_approve=True,
)

print("任务状态:", result["status"])
print("AI 输出:\n", "\n".join(result["logs"]))
```

**WorkBuddy 向用户展示**：
> 🤖 **任务完成**（耗时 8.3s）
> 
> 协程是一种可以暂停和恢复的函数，类似于线程但更加轻量……

---

### 3.2 场景二：代码生成（人工审批策略）

用户说："帮我写一个爬虫抓取 example.com"

```python
def approval_policy(pending: dict) -> bool:
    """
    WorkBuddy 审批策略：
    - 允许读取文件（cat/head/less）
    - 允许写入工作区内的文件
    - 禁止执行网络请求到外部域名（防止恶意爬取）
    """
    cmd = pending.get("command", "")
    if cmd.startswith("curl ") or cmd.startswith("wget "):
        return False
    if cmd.startswith("write_file "):
        return True
    return True

client = KimiBridgeClient()
result = client.run_task(
    prompt="帮我写一个 Python 爬虫，抓取 example.com 的标题",
    session_id="wb-code-001",
    on_approval_request=approval_policy,
)

if result["status"] == "error":
    print("任务失败:", result.get("error_message", ""))
else:
    print("代码生成完成:\n", "\n".join(result["logs"]))
```

**审批交互流程**：

```
用户: "帮我写一个爬虫"
     │
     ▼
WorkBuddy: "正在生成代码..."
     │
     ▼
kimi-cli 请求执行: curl https://example.com
     │
     ▼
bridge 状态 → awaiting_approval
     │
     ▼
WorkBuddy 审批策略判断: curl 命令 → 拒绝 ❌
     │
     ▼
bridge 向 kimi-cli 返回 rejected
     │
     ▼
kimi-cli 调整方案，改用 urllib 模拟请求
     │
     ▼
WorkBuddy: "✅ 代码已生成（已拦截 1 次危险网络请求）"
```

---

### 3.3 场景三：文件操作（需要用户二次确认）

用户说："把桌面上的 report.pdf 转换成 markdown"

```python
client = KimiBridgeClient()

# 先启动任务（人工审批）
task = client.create_task(
    prompt="将 ~/Desktop/report.pdf 转换为 markdown 文件",
    session_id="wb-file-001",
    auto_approve=False,
)

sid = task["session_id"]

# WorkBuddy 实时轮询，遇到审批时通过 QQ/微信向用户发确认消息
while True:
    time.sleep(1)
    status = client.get_task(sid)

    if status["status"] == "awaiting_approval":
        pending = status["pending_request"]
        # 通过 QQ Bot 向用户发送确认卡片
        user_decision = send_approval_card_to_user(
            title="kimi-cli 请求执行以下操作",
            content=pending["command"],
            description=pending["description"],
        )
        client.approve(sid, approved=user_decision, reason="用户确认")
        continue

    if status["status"] in ("finished", "error", "timeout"):
        break

# 向用户展示结果
logs = client.get_logs(sid, tail=20)
```

---

### 3.4 场景四：批量任务并行

用户说："同时分析这 5 个日志文件"

```python
client = KimiBridgeClient()
files = ["app.log", "error.log", "access.log", "debug.log", "system.log"]
tasks = []

for f in files:
    sid = f"wb-batch-{f}"
    task = client.create_task(
        prompt=f"分析 ~/logs/{f} 中的异常模式",
        session_id=sid,
        auto_approve=True,
    )
    tasks.append(sid)

# 并行轮询所有任务
finished = set()
while len(finished) < len(tasks):
    for sid in tasks:
        if sid in finished:
            continue
        status = client.get_task(sid)
        if status["status"] in ("finished", "error", "timeout"):
            finished.add(sid)
            logs = client.get_logs(sid, tail=10)
            print(f"[{sid}] 完成: {'\n'.join(logs['lines'][:3])}")
    time.sleep(1)
```

---

## 4. 错误处理与重试策略

```python
from httpx import HTTPStatusError

def safe_run_task(client: KimiBridgeClient, prompt: str, max_retry: int = 3):
    """带重试的任务执行封装"""
    for attempt in range(max_retry):
        try:
            return client.run_task(prompt=prompt, timeout=300)
        except HTTPStatusError as e:
            if e.response.status_code == 429:
                # 并发超限或速率限制，等待后重试
                time.sleep(5 * (attempt + 1))
                continue
            if e.response.status_code == 409:
                # session_id 冲突，换一个 ID 重试
                prompt_session_id = f"wb-retry-{int(time.time())}"
                continue
            raise
    raise RuntimeError(f"任务执行失败，已重试 {max_retry} 次")
```

---

## 5. 健康检查与桥接状态监控

WorkBuddy 应在启动时检查 bridge 是否可用：

```python
def ensure_bridge_ready(client: KimiBridgeClient) -> bool:
    try:
        health = client.health()
        print(f"bridge 健康: {health['status']}, 运行时间: {health['uptime_sec']:.0f}s")
        return health["status"] == "ok"
    except Exception as e:
        print(f"bridge 未就绪: {e}")
        print("请执行: python kimi-bridge.py")
        return False
```

---

## 6. 关键配置建议

| 配置项 | WorkBuddy 侧建议 | 说明 |
|--------|-----------------|------|
| `session_id` | 格式: `wb-{user_id}-{timestamp}-{seq}` | 确保唯一性，便于追踪 |
| `auto_approve` | 默认 `False`（安全优先） | 只有明确可信的 prompt 才开启自动审批 |
| `timeout` | 根据任务类型设置 60~600s | 代码生成 300s，简单问答 60s |
| 轮询间隔 | 1~3 秒 | 避免高频请求增加 bridge 负载 |
| `X-Bridge-Token` | 生产环境必须配置 | 防止本地其他进程恶意调用 |

---

## 7. 完整时序图

```
用户          WorkBuddy          kimi-bridge         kimi-cli
 │               │                  │                  │
 │ "写个爬虫"    │                  │                  │
 │──────────────>│                  │                  │
 │               │ POST /task       │                  │
 │               │─────────────────>│                  │
 │               │                  │ spawn subprocess │
 │               │                  │─────────────────>│
 │               │ 200 started      │                  │
 │               │<─────────────────│                  │
 │ "正在执行..." │                  │                  │
 │<──────────────│                  │                  │
 │               │ GET /task/{sid}  │                  │
 │               │─────────────────>│                  │
 │               │ 200 running      │                  │
 │               │<─────────────────│                  │
 │               │                  │                  │──┐
 │               │                  │                  │  │ AI 推理
 │               │                  │                  │<─┘
 │               │                  │                  │──┐
 │               │                  │                  │  │ 请求执行 curl
 │               │                  │                  │<─┘
 │               │                  │ awaiting_approval│
 │               │<─────────────────│ (pending_request)│
 │               │                  │                  │
 │ "请求执行curl   │                  │                  │
 │  是否允许？"   │                  │                  │
 │<──────────────│                  │                  │
 │ "允许"        │                  │                  │
 │──────────────>│                  │                  │
 │               │ POST /approve    │                  │
 │               │─────────────────>│                  │
 │               │                  │ approved=true    │
 │               │                  │─────────────────>│
 │               │                  │                  │──┐
 │               │                  │                  │  │ 继续执行
 │               │                  │                  │<─┘
 │               │ GET /task/{sid}  │                  │
 │               │─────────────────>│                  │
 │               │ 200 finished     │                  │
 │               │<─────────────────│                  │
 │               │ GET /logs        │                  │
 │               │─────────────────>│                  │
 │ "已完成，      │<─────────────────│                  │
 │  代码如下..." │                  │                  │
 │<──────────────│                  │                  │
 │               │                  │                  │
```

---

*本文档基于 kimi-bridge v1.0.0 接口编写，详细 API 定义可参考项目 `USAGE.md` 或启动后访问 `http://127.0.0.1:8742/docs`。*
