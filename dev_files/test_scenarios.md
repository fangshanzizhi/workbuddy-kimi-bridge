# kimi-bridge 测试场景

> **版本**: v1.0  
> **覆盖范围**: 正常流程、异常流程、边界条件  
> **场景分类**: SC-N（Normal）/ SC-E（Exception）/ SC-B（Boundary）

---

## 1. 正常流程（Normal Flow）

| 场景编号 | 场景名称 | 场景描述 | 涉及接口/功能 | 预期行为 |
|---------|---------|---------|-------------|---------|
| SC-N001 | 完整任务生命周期 | 用户通过 WorkBuddy 下发任务，bridge 启动 kimi-cli 子进程，任务正常执行并结束 | POST /task、GET /task/{sid}、POST /task/{sid}/stop | 1. POST /task 返回 started 与 pid<br>2. 状态查询实时反映 running → finished 变化<br>3. 停止接口可正常终止任务<br>4. 任务结束后无僵尸进程 |
| SC-N002 | 自动审批模式完整执行 | 启动 auto_approve=true 的任务，kimi-cli 执行过程中触发多次工具调用，bridge 全部自动放行 | POST /task（auto_approve=true）、GET /task/{sid}、GET /task/{sid}/logs | 1. 任务状态始终为 running，不出现 awaiting_approval<br>2. 所有 ApprovalRequest 被自动回写 approved=true<br>3. 最终任务正常结束，日志完整 |
| SC-N003 | 人工审批模式完整执行 | 启动 auto_approve=false 的任务，kimi-cli 触发工具调用后挂起，WorkBuddy 人工审批后继续执行 | POST /task（auto_approve=false）、GET /task/{sid}、POST /task/{sid}/approve | 1. 任务状态变为 awaiting_approval<br>2. pending_request 正确展示工具调用详情<br>3. 审批通过后状态变为 continued/running<br>4. 任务最终正常结束 |
| SC-N004 | 批量任务并行管理 | 同时启动 5 个独立 session 的任务，分别查询状态、拉取日志、逐一停止 | POST /task、GET /tasks、GET /task/{sid}、GET /task/{sid}/logs、POST /task/{sid}/stop | 1. 5 个任务均成功启动，pid 互不相同<br>2. GET /tasks 正确返回 5 条摘要<br>3. 各任务状态查询互不干扰<br>4. 逐一停止后全部状态变为 stopped |
| SC-N005 | 健康检查与系统监控 | 持续运行过程中定期调用健康检查接口，观察系统指标变化 | GET /health、GET /metrics（可选） | 1. /health 始终返回 status=ok<br>2. uptime_sec 持续累加<br>3. kimi_processes 与实际子进程数一致<br>4. /metrics 指标随任务增删正确变化 |

---

## 2. 异常流程（Exception Flow）

| 场景编号 | 场景名称 | 场景描述 | 涉及接口/功能 | 预期行为 |
|---------|---------|---------|-------------|---------|
| SC-E001 | 任务启动冲突处理 | 使用相同 session_id 连续两次启动任务 | POST /task | 1. 第一次启动成功返回 200<br>2. 第二次启动返回 409 Conflict<br>3. 第一次任务不受影响继续运行 |
| SC-E002 | 进程异常崩溃恢复 | kimi-cli 子进程在执行过程中突然崩溃（段错误、非 0 退出码） | POST /task、GET /task/{sid}、GET /task/{sid}/logs | 1. bridge 捕获子进程退出事件<br>2. 任务状态自动更新为 error<br>3. stderr 输出被保留到日志中<br>4. 相关资源被释放，无内存泄漏 |
| SC-E003 | Wire 协议握手失败 | kimi-cli 版本与 bridge 不兼容，initialize 握手失败 | POST /task | 1. bridge 发送 initialize 后收到不兼容版本响应<br>2. 返回 500 Internal Server Error<br>3. 子进程被清理，无僵尸残留 |
| SC-E004 | 任务超时终止流程 | 启动 timeout=10 的任务，任务执行时间超过 10 秒 | POST /task、GET /task/{sid} | 1. 前 10 秒内任务状态为 running<br>2. 超过 10 秒后 bridge 自动发送 SIGTERM<br>3. 若 5 秒内未退出则发送 SIGKILL<br>4. 最终状态为 timeout，子进程已彻底终止 |
| SC-E005 | 无效参数与非法请求 | 调用各接口时传入缺失参数、非法格式或不存在的 session_id | POST /task、GET /task/{sid}、POST /task/{sid}/stop、POST /task/{sid}/approve、GET /task/{sid}/logs | 1. 缺少 prompt 返回 400<br>2. 不存在的 session 返回 404<br>3. 非 awaiting_approval 状态调用 approve 返回 400/409<br>4. 所有错误响应均包含清晰 error 信息 |
| SC-E006 | 并发超限保护 | 已有 5 个运行中任务时，继续提交新任务 | POST /task | 1. 前 5 个任务启动成功<br>2. 第 6 个任务返回 429 Too Many Requests<br>3. 已运行的 5 个任务不受影响 |

---

## 3. 边界条件（Boundary Conditions）

| 场景编号 | 场景名称 | 场景描述 | 涉及接口/功能 | 预期行为 |
|---------|---------|---------|-------------|---------|
| SC-B001 | 超长 prompt 任务启动 | prompt 长度为 100KB 的超大文本 | POST /task、GET /task/{sid} | 1. 任务正常启动，状态为 started<br>2. prompt 完整传递给 kimi-cli 的 Wire 协议 content 字段<br>3. 状态查询与日志拉取正常 |
| SC-B002 | 输出缓冲达到 10MB 上限 | 任务持续产生海量输出，超过单任务输出缓冲上限 | POST /task、GET /task/{sid}、GET /task/{sid}/logs | 1. 输出达到 10MB 前正常缓冲<br>2. 超过 10MB 后自动截断或转储磁盘<br>3. bridge 内存占用稳定，不触发 OOM<br>4. 日志查询仍可返回有效内容 |
| SC-B003 | 高频状态查询与资源采样 | 对同一运行中任务以 50ms 间隔连续查询 100 次状态 | GET /task/{sid} | 1. 100 次查询均返回 200<br>2. 每次响应时间 < 100ms<br>3. cpu_percent、memory_mb 数值合理无跳变<br>4. bridge 及子进程运行稳定 |
| SC-B004 | 任务快速启动与停止 | 连续快速启动并立即停止 20 个不同 session 的任务 | POST /task、POST /task/{sid}/stop | 1. 20 次启动均成功返回不同 pid<br>2. 20 次停止均成功<br>3. 最终 GET /tasks 返回空列表<br>4. 系统中无残留 kimi-cli 僵尸进程 |
| SC-B005 | 零任务状态下的全接口遍历 | bridge 刚启动，无任何任务时调用所有接口 | POST /task/{sid}/stop、GET /task/{sid}、GET /task/{sid}/logs、POST /task/{sid}/approve、GET /tasks、GET /health | 1. 涉及具体 session 的接口返回 404<br>2. GET /tasks 返回空数组 count=0<br>3. GET /health 返回 ok<br>4. bridge 服务本身不崩溃 |
| SC-B006 | 极端超时值设置 | 启动任务时 timeout 分别设置为 0、1、36000（10小时） | POST /task、GET /task/{sid} | 1. timeout=0：任务几乎立即触发超时终止<br>2. timeout=1：1 秒后触发超时终止<br>3. timeout=36000：任务可长时间运行，10 小时后才终止<br>4. 各情况下状态流转正确 |
| SC-B007 | 特殊字符与编码边界 | prompt 和输出中包含 emoji、中文、非法 UTF-8 序列、null 字节 | POST /task、GET /task/{sid}、GET /task/{sid}/logs | 1. 正常字符（emoji、中文）正确传输与展示<br>2. 非法 UTF-8 被 errors='ignore' 丢弃，服务不崩溃<br>3. 日志内容边界清晰，无截断乱码 |
| SC-B008 | 审批接口边界时序 | 在任务尚未触发 ApprovalRequest 时提前调用 approve，或在已审批后重复调用 | POST /task/{sid}/approve | 1. 无挂起请求时调用 approve 返回 400/409<br>2. 已审批后重复调用返回 400/409 或不报错（幂等）<br>3. 任务状态机不被破坏 |
| SC-B009 | 日志 tail 边界值 | 对日志行数为 0、1、50、1000 的任务分别 tail=50 | GET /task/{sid}/logs?tail=50 | 1. 0 行：返回空数组，total=0<br>2. 1 行：返回 1 行，total=1<br>3. 50 行：返回 50 行，total=50<br>4. 1000 行：返回最后 50 行，total=1000 |
| SC-B010 | 工作目录边界测试 | cwd 设置为不存在目录、无权限目录、含空格的目录 | POST /task | 1. 不存在目录：返回 400 或启动失败并提示路径错误<br>2. 无权限目录：返回 400 或权限错误<br>3. 含空格目录：正确解析路径，任务正常启动 |
