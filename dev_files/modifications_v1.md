# kimi-bridge 代码修改清单 v1

> **修改日期**: 2026-06-03
> **修改依据**: `dev_files/code_audit_report_v1.md`
> **测试状态**: 111/111 通过

---

## 修改清单

| 序号 | 文件路径 | 原问题（审计报告编号） | 修改内容 |
|------|---------|----------------------|---------|
| 1 | `models/schemas.py` | #5 🔴 memory_percent 语义错误；#33 🟡 超时基于 created_at | ① `ProcessSample` 增加 `memory_percent: float = 0.0` 字段；② `TaskInfo` 增加 `started_at: Optional[float] = None` 字段，用于记录 prompt 发送后的实际运行开始时间 |
| 2 | `common/exceptions.py` | #10 🟡 spawn 失败错误类型误用 | 新增 `SpawnFailedError`，`http_status=500`，语义上区分"session 冲突"(409)与"子进程启动失败"(500) |
| 3 | `common/sanitizer.py` | #39 🟡 Bearer Token 正则不全；#40 🟢 API Key 正则过严 | ① Bearer Token 正则扩展为 `[A-Za-z0-9_\-\+\/=\.]+`，覆盖 Base64 常用字符；② API Key 长度放宽为 `sk-[a-zA-Z0-9]{20,64}` |
| 4 | `main.py` | #4 🟢 lifespan shutdown 未显式释放组件 | shutdown 阶段增加：① 停止所有 `WireSession`；② 终止 `ProcessManager` 残留子进程；③ 再停止 watchdog 与持久化 |
| 5 | `services/task_service.py` | #9 🟡 `__import__('time')`；#10 🟡 错误类型；#11 🔴 子进程泄漏；#13 🟢 先 sanitize 后截断 | ① 顶部 `import time`，移除动态导入；② spawn / proc missing 失败时抛出 `SpawnFailedError`；③ `wire_session.start()` 失败时调用 `process_manager.terminate(pid)` 清理子进程；④ `get_task` 改为先截断后 `sanitize`，`get_logs` 返回前逐行 `sanitize`；⑤ 新增 `terminate_process()` 公共方法供 `ApprovalService` 调用 |
| 6 | `services/approval_service.py` | #15 🔴 WireSession 丢失时子进程挂起；#16 🟡 审批状态机缺乏原子性 | ① 引入 `dict[str, asyncio.Lock]` 按 session 保护审批状态转换；② `submit_manual_approval` 中若 `WireSession` 丢失且 `task.pid` 存在，调用 `task_service.terminate_process()` 终止子进程，防止永久挂起；③ 锁内重新获取 task，确保 `pending_request` 未被其他协程修改 |
| 7 | `wire/protocol.py` | #17 🟢 decode_line 过滤不全；#18 🟢 write_message 未捕获管道异常 | ① `decode_line` 先通过 `line.encode("utf-8", "ignore").decode("utf-8")` 丢弃非法字节，再去 NUL；② `write_message` 捕获 `BrokenPipeError/ConnectionResetError` 并封装为 `WireParseError` |
| 8 | `wire/session.py` | #19 🔴 重复 `BridgeConfig()`；#20 🔴 `O(n²)` 编码；#21 🔴 stderr 竞态；#22 🟡 _abort 未清理 _procs；#23 🟡 未关闭 reader；#24 🟡 sanitize 后存储；#25 🟡 submit_approval 竞态；#26 🟢 异常未区分 | ① `__init__` 接收 `config` 与 `process_manager` 注入，避免重复实例化；② `_append_output` 维护 `_output_buffer_len` 增量计数，仅在可能超限时全量编码，大幅降低高频追加开销；③ `_append_output` 不再 `sanitize`，原始输出存入 store（脱敏上移至 API 层）；④ `_reader_loop` 统一读取 stderr 并写入 store，`watchdog` 不再读取，消除竞态；⑤ `_reader_loop` 异常区分 `CancelledError`(重抛)、连接关闭类(debug)、其他(error)；⑥ `_abort` 调用 `process_manager.cleanup(pid)` 清理 `_procs`；⑦ `_cleanup` 补充 `reader.feed_eof()`；⑧ `submit_approval` 增加 `_approval_lock` 保护；⑨ `start()` 发送 prompt 后设置 `started_at` |
| 9 | `wire/__init__.py` | #28 🟢 JsonRpcMessage 导入语义混乱 | `JsonRpcMessage` 改为从 `models` 直接导入，再导出 |
| 10 | `process/manager.py` | #29 🟡 动态导入 psutil；#30 🔴 `cpu_percent(interval=0.1)` 阻塞事件循环；#31 🟢 未关闭管道；#34 🟢 直接访问私有方法 | ① 模块顶部导入 `psutil` 并设置 `HAS_PSUTIL` 标志，移除运行时动态导入；② `sample_process` 使用 `cpu_percent(interval=0.0)`（非阻塞）；③ `is_alive` 使用模块级标志判断，psutil 异常时 fallback 到 `os.kill`；④ 新增公共 `cleanup(pid)` 方法；⑤ `_cleanup` 关闭 `proc.stdin` 释放管道 |
| 11 | `process/watchdog.py` | #32 🔴 sample_self 阻塞；#33 🟡 超时基于 created_at；#34 🟢 访问私有方法；#35 🔴 stderr 竞态；#36 🟡 超时直接 SIGKILL | ① `sample_self` 使用 `cpu_percent(interval=0.0)`，返回 `memory_percent`；② `_check_timeouts` 基于 `task.started_at`（若存在）判断超时，否则 fallback 到 `created_at`；③ `_reap_zombies` 不再读取 `proc.stderr`（由 `WireSession` 统一负责），改用公共 `process_manager.cleanup()`；④ `_stop_task` 超时终止改为 `force=False`，遵循先 SIGTERM 后 SIGKILL 的优雅关闭流程 |
| 12 | `storage/session_store.py` | #37 🟡 persist 锁外写入可能损坏文件；#38 🟢 load 字段变更导致启动失败 | ① `persist` 改为锁内生成 JSON 字符串，锁外使用 `tempfile.NamedTemporaryFile` + `os.replace` 原子写入，避免并发写损坏；② `load` 增加容错：构造 `TaskInfo` 失败时过滤未知字段后重试，跳过损坏条目 |
| 13 | `tests/test_process_manager.py` | 测试失效（因 process/manager.py 改为模块级导入 psutil） | `test_is_alive_fallback` 改为 patch `psutil.pid_exists` 抛出异常，验证 fallback 到 `os.kill` 的路径 |

---

## 未修改项说明

| 审计编号 | 文件路径 | 说明 |
|---------|---------|------|
| #1 🟢 | `config.py` | `setup_logging` 已使用 `self.log_max_bytes` / `self.log_backup_count`，无需改动 |
| #2 🟢 | `kimi-bridge.py` | 已使用 `from main import create_app` 正常导入，无需改动 |
| #3 🟡 | `main.py` | 已存在 `@app.exception_handler(Exception)` 通用兜底处理器，无需改动 |
| #7 🟢 | `api/task.py` | 代码中不存在空的 `except SessionConflictError: raise` 块，无需改动 |
| #8 🟢 | `api/control.py` | 同上，代码中不存在空的异常包裹块，无需改动 |
| #14 🟡 | `services/approval_service.py` | `handle_incoming_request` 作为扩展点保留，当前由 `WireSession._handle_approval_request` 直接处理 auto_approve，属设计取舍 |
| #27 🟡 | `wire/handler.py` | `WireEventHandler` 作为抽象扩展点保留，职责边界在后续迭代中明确 |
| #41 🟢 | `models/schemas.py` | `TaskCreateResponse.pid` 保持 `int` 必填，失败即抛异常，与当前语义一致 |
