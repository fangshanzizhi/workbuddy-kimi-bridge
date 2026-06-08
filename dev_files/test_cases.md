# kimi-bridge 功能测试案例

> **版本**: v1.0  
> **覆盖范围**: FR-001 ~ FR-012、接口汇总全部端点  
> **优先级说明**: P0-核心阻塞 / P1-重要功能 / P2-一般功能 / P3-边缘场景

---

## 1. 任务管理（Task Lifecycle）

| 用例编号 | 功能模块 | 用例标题 | 前置条件 | 测试步骤 | 预期结果 | 优先级 |
|---------|---------|---------|---------|---------|---------|--------|
| TC-001 | 任务启动 | 正常启动任务（全参数） | bridge 服务正常运行，kimi-cli 可用 | 1. 发送 POST /task，body 包含 prompt、session_id、timeout、auto_approve、cwd | 返回 200，session_id 正确，status=started，pid 为有效正整数 | P0 |
| TC-002 | 任务启动 | 正常启动任务（仅必填参数） | bridge 服务正常运行，kimi-cli 可用 | 1. 发送 POST /task，body 仅包含 prompt | 返回 200，自动生成 session_id，status=started，使用默认 timeout=600、auto_approve=true | P0 |
| TC-003 | 任务启动 | session_id 冲突处理 | 已存在 session_id=wb-001 的运行中任务 | 1. 发送 POST /task，body 中 session_id=wb-001 | 返回 409 Conflict，error 提示 session already running | P0 |
| TC-004 | 任务启动 | 缺少必填参数 prompt | bridge 服务正常运行 | 1. 发送 POST /task，body 为空对象 {} | 返回 400 Bad Request，error 提示 missing field: prompt | P0 |
| TC-005 | 任务启动 | 并发任务数超限 | 已有 5 个任务处于 running 状态 | 1. 发送 POST /task 启动第 6 个任务 | 返回 429 Too Many Requests，error 提示 max concurrent tasks exceeded | P1 |
| TC-006 | 任务启动 | 指定自定义工作目录 cwd | bridge 服务正常运行，cwd 目录存在 | 1. 发送 POST /task，body 包含 cwd="~/kimi-workspace" | 返回 200，kimi-cli 子进程在指定 cwd 下启动 | P1 |
| TC-007 | 任务启动 | Wire 协议握手失败 | bridge 服务正常，但 kimi-cli 返回不兼容版本 | 1. 发送 POST /task 启动任务 | 返回 500 Internal Server Error，error 提示 wire protocol handshake failed，无僵尸进程残留 | P0 |
| TC-008 | 状态查询 | 查询运行中任务状态 | 已启动 session_id=wb-001 的任务且状态为 running | 1. 发送 GET /task/wb-001 | 返回 200，session_id=wb-001，status=running，包含 cpu_percent、memory_mb、elapsed_sec、output、tool_calls_count | P0 |
| TC-009 | 状态查询 | 查询不存在的 session | bridge 服务正常运行 | 1. 发送 GET /task/not-exist | 返回 404 Not Found，error 提示 session not found | P0 |
| TC-010 | 状态查询 | 查询已完成任务状态 | session_id=wb-002 的任务已正常结束 | 1. 发送 GET /task/wb-002 | 返回 200，status=finished，output 包含完整输出摘要，elapsed_sec 为实际耗时 | P1 |
| TC-011 | 状态查询 | 查询超时任务状态 | session_id=wb-003 的任务已触发超时终止 | 1. 发送 GET /task/wb-003 | 返回 200，status=timeout，pid 为 null 或已清理 | P1 |
| TC-012 | 日志拉取 | 正常拉取完整日志 | session_id=wb-001 的任务有输出内容 | 1. 发送 GET /task/wb-001/logs | 返回 200，lines 为字符串数组，total 为总行数 | P0 |
| TC-013 | 日志拉取 | 拉取日志带 tail 截断 | session_id=wb-001 的任务有 128 行输出 | 1. 发送 GET /task/wb-001/logs?tail=50 | 返回 200，lines 长度为 50，total=128，内容为最后 50 行 | P0 |
| TC-014 | 日志拉取 | 查询不存在 session 的日志 | bridge 服务正常运行 | 1. 发送 GET /task/not-exist/logs | 返回 404 Not Found，error 提示 session not found | P0 |
| TC-015 | 任务停止 | 正常停止运行中任务 | session_id=wb-001 的任务处于 running 状态 | 1. 发送 POST /task/wb-001/stop | 返回 200，status=stopped；子进程先收到 SIGTERM，5s 内退出 | P0 |
| TC-016 | 任务停止 | 重复停止同一任务（幂等性） | session_id=wb-001 的任务已停止 | 1. 发送 POST /task/wb-001/stop 第一次<br>2. 发送 POST /task/wb-001/stop 第二次 | 两次均返回 200，status=stopped，不抛异常 | P1 |
| TC-017 | 任务停止 | 停止不存在的 session | bridge 服务正常运行 | 1. 发送 POST /task/not-exist/stop | 返回 404 Not Found，error 提示 session not found | P0 |
| TC-018 | 任务列表 | 查询任务列表（有任务） | 存在 2 个不同状态的任务 | 1. 发送 GET /tasks | 返回 200，tasks 数组包含所有任务摘要（session_id、status、prompt_preview、elapsed_sec），count 为实际数量 | P0 |
| TC-019 | 任务列表 | 查询任务列表（无任务） | 无任何任务在运行或历史记录 | 1. 发送 GET /tasks | 返回 200，tasks 为空数组，count=0 | P1 |

---

## 2. 工具调用审批（Tool Approval）

| 用例编号 | 功能模块 | 用例标题 | 前置条件 | 测试步骤 | 预期结果 | 优先级 |
|---------|---------|---------|---------|---------|---------|--------|
| TC-020 | 审批模式切换 | 自动审批模式启动任务 | bridge 服务正常运行 | 1. 发送 POST /task，auto_approve=true | 任务启动后，kimi-cli 发起 ApprovalRequest 时 bridge 自动回写 approved=true，任务持续运行 | P0 |
| TC-021 | 审批模式切换 | 人工审批模式启动任务 | bridge 服务正常运行 | 1. 发送 POST /task，auto_approve=false | 任务启动后，kimi-cli 发起 ApprovalRequest 时 bridge 挂起请求，任务状态变为 awaiting_approval | P0 |
| TC-022 | 挂起审批查询 | 查询等待审批的 pending_request | session_id=wb-004 的任务处于 awaiting_approval 状态 | 1. 发送 GET /task/wb-004 | 返回 200，status=awaiting_approval，pending_request 包含 id、type、command、description 字段 | P0 |
| TC-023 | 显式审批提交 | 批准挂起的工具调用请求 | session_id=wb-004 的任务处于 awaiting_approval 状态 | 1. 发送 POST /task/wb-004/approve，body approved=true | 返回 200，approved=true，status=continued；kimi-cli 继续执行该工具调用 | P0 |
| TC-024 | 显式审批提交 | 拒绝挂起的工具调用请求 | session_id=wb-004 的任务处于 awaiting_approval 状态 | 1. 发送 POST /task/wb-004/approve，body approved=false，reason="风险过高" | 返回 200，approved=false，kimi-cli 收到拒绝结果，任务继续或报错取决于 kimi-cli 逻辑 | P0 |
| TC-025 | 显式审批提交 | 对不存在 session 提交审批 | bridge 服务正常运行 | 1. 发送 POST /task/not-exist/approve，body approved=true | 返回 404 Not Found，error 提示 session not found | P0 |
| TC-026 | 显式审批提交 | 对非等待审批状态的任务提交审批 | session_id=wb-001 的任务状态为 running | 1. 发送 POST /task/wb-001/approve，body approved=true | 返回 400 Bad Request 或 409 Conflict，提示当前无挂起的审批请求 | P1 |

---

## 3. 监控与告警（Observability）

| 用例编号 | 功能模块 | 用例标题 | 前置条件 | 测试步骤 | 预期结果 | 优先级 |
|---------|---------|---------|---------|---------|---------|--------|
| TC-027 | 进程资源采样 | 状态查询包含实时资源数据 | session_id=wb-001 的任务处于 running 状态 | 1. 发送 GET /task/wb-001 | 返回 200，cpu_percent、memory_mb 为有效非负数，数值随 psutil 采样实时变化 | P0 |
| TC-028 | 超时自动终止 | 任务运行超过 timeout 自动终止 | 启动任务时 timeout=5 | 1. 启动任务<br>2. 等待 5 秒以上 | 任务状态自动变为 timeout，子进程已终止（先 SIGTERM 后 SIGKILL），无僵尸进程 | P0 |
| TC-029 | 僵尸进程清理 | 子进程异常退出后状态同步 | 通过外部 kill 杀死 kimi-cli 子进程 | 1. 记录 pid<br>2. kill -9 pid<br>3. 等待 bridge 扫描周期<br>4. 查询该 session 状态 | bridge 自动将状态同步为 error，释放相关资源，stderr 输出被保留 | P0 |
| TC-030 | 健康检查 | 健康检查正常返回 | bridge 服务正常运行 | 1. 发送 GET /health | 返回 200，status=ok，包含 cpu_percent、memory_percent、kimi_processes、uptime_sec 字段 | P0 |
| TC-031 | 健康检查 | 健康检查系统指标准确性 | bridge 已运行一段时间且有 1 个 kimi 子进程 | 1. 发送 GET /health | uptime_sec > 0，kimi_processes 等于实际运行中的子进程数量，cpu_percent、memory_percent 与系统监控一致 | P1 |
| TC-032 | Prometheus 指标 | /metrics 端点返回指标 | bridge 已配置指标暴露 | 1. 发送 GET /metrics | 返回 200，Content-Type 为 text/plain，包含 kimi_tasks_total、kimi_task_duration_seconds 等指标 | P2 |

---

## 4. Wire 协议与非功能需求

| 用例编号 | 功能模块 | 用例标题 | 前置条件 | 测试步骤 | 预期结果 | 优先级 |
|---------|---------|---------|---------|---------|---------|--------|
| TC-033 | Wire 协议 | 协议版本不兼容时拒绝启动 | 安装不兼容版本的 kimi-cli | 1. 发送 POST /task 启动任务 | bridge 发送 initialize 握手后检测到版本不匹配，返回 500，子进程被清理 | P0 |
| TC-034 | Wire 协议 | UTF-8 非法字符处理 | kimi-cli 输出包含非法 UTF-8 字节 | 1. 启动任务触发此类输出<br>2. 查询日志 | bridge 正常解析，非法字符被 errors='ignore' 丢弃，服务不崩溃 | P1 |
| TC-035 | 安全性 | 绑定地址仅监听 127.0.0.1 | bridge 已启动 | 1. netstat/ss 查看端口监听<br>2. 尝试从外部 IP 访问 | 仅 127.0.0.1:8742 处于 LISTEN 状态，外部 IP 连接被拒绝或超时 | P0 |
| TC-036 | 安全性 | prompt 命令注入防护 | bridge 服务正常运行 | 1. 发送 POST /task，prompt 包含 shell 特殊字符如 "; rm -rf /" | prompt 仅作为 Wire 协议 content 参数传递，不进入 shell 拼接，系统无异常命令执行 | P0 |
| TC-037 | 安全性 | 日志脱敏检测 | 任务输出包含疑似 API Key | 1. 启动任务使输出包含 "sk-abcdefghijklmnopqrstuvwxyz"<br>2. 查询日志 | 输出缓冲中 API Key 被自动掩码处理（如 sk-****） | P1 |
| TC-038 | 可靠性 | 进程崩溃恢复与 stderr 保留 | 启动任务后模拟 kimi-cli 崩溃（非 0 退出码） | 1. 启动任务<br>2. 使子进程异常退出<br>3. 查询状态 | 状态被标记为 error，stderr 输出在日志中可查询，bridge 自身不崩溃 | P0 |
| TC-039 | 性能 | 任务启动延迟 < 500ms | bridge 与 kimi-cli 均正常运行 | 1. 记录请求开始时间 T1<br>2. 发送 POST /task<br>3. 记录响应时间 T2 | T2 - T1 < 500ms，返回状态为 started | P1 |
| TC-040 | 性能 | 状态查询延迟 < 100ms | 存在运行中任务 | 1. 发送 GET /task/{sid}<br>2. 记录响应时间 | 响应时间 < 100ms（含 psutil 资源采样） | P1 |
| TC-041 | 性能 | 日志拉取延迟 < 200ms | 任务有 50 行以上输出 | 1. 发送 GET /task/{sid}/logs?tail=50<br>2. 记录响应时间 | 响应时间 < 200ms | P1 |
| TC-042 | 性能 | 输出缓冲上限截断 | 启动任务持续产生大量输出 | 1. 使任务输出超过 10MB<br>2. 查询状态与日志 | 输出缓冲被截断或转储磁盘，bridge 内存占用稳定，不 OOM | P1 |
