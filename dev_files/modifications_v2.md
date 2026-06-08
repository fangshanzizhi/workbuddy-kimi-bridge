# kimi-bridge 代码修改清单 v2

> **修改日期**: 2026-06-06
> **修改依据**: `dev_files/code_audit_report_v2.md`
> **测试状态**: 110/110 通过

---

## 修改清单

| 序号 | 文件路径 | 原问题（审计报告编号） | 修改内容 |
|------|---------|----------------------|---------|
| 1 | `wire/session.py` | #1 🔴 `_append_output` O(n²) 全量编码 | ① 引入 `_output_dirty: bool` 标记，仅在截断或外部查询时执行全量 `decode`；② 未超限时不再每次 `decode` + `store.update`，消除高频小事件追加的 O(n²) 开销；③ `_reader_loop` 退出前调用 `_sync_output_buffer()` 确保 store 中数据完整；④ `stop()` 方法同步 buffer 后再清理资源 |
| 2 | `services/task_service.py` | #2 🟡 `get_logs` / `_tail_lines` 性能 | ① `_tail_lines` 中 `tail <= 0` 时直接返回 `([], total)`，避免 `tail=0` 时的无意义全量 `splitlines()`；② `get_task` 和 `get_logs` 优先从运行中的 `WireSession.get_output()` 获取输出，避免读取过期的 `task.output_buffer` |
| 3 | `wire/session.py` | #6 🟡 config 注入缺失 | 移除 `_append_output` 中的 `BridgeConfig()` 运行时动态实例化 fallback，改为直接使用 `self.config.output_limit`（TaskService 初始化时已通过 `config=` 注入） |
| 4 | `config.py` | 新增 CLI 参数配置支持 | 增加 `kimi_cli_args: list[str] = ["--wire"]` 配置项，Pydantic-Settings 自动从环境变量 `KIMI_BRIDGE_KIMI_CLI_ARGS`（JSON 数组格式）解析，支持不同部署环境的 CLI 参数定制 |
| 5 | `main.py` | 配置注入 | `ProcessManager` 初始化时传入 `cli_args=config.kimi_cli_args`，与新增配置项联动 |
| 6 | `tests/test_wire_session.py` | 测试适配 | `test_handle_event_text_part` 改为检查 `session.get_output()` 而非直接读取 `task.output_buffer`，与延迟同步语义保持一致 |

---

## 遗留问题说明

| 审计编号 | 文件路径 | 说明 |
|---------|---------|------|
| #3 🟡 | `services/task_service.py` | `create_task` 并发竞态：当前 `TaskService._create_lock` 已在方法级序列化整个创建流程（`count_active` → `create` → `spawn` → `WireSession.start`），并发创建已被互斥。如需更强原子性，可在 `SessionStore` 中提供 `create_if_under_limit` 方法 |
| #4 🟡 | `services/approval_service.py` | `handle_incoming_request` 死代码：当前代码中已不存在该方法，审批路径由 `WireSession._handle_approval_request` 直接处理，属设计取舍 |
| #5 🟡 | `wire/handler.py` | `WireEventHandler` 空壳：当前版本仅作日志记录与扩展点保留，业务逻辑由 `WireSession` 与 `ApprovalService` 直接处理。如需外接自定义处理器（如指标上报、Webhook），可在此扩展 |
| #7 🟢 | `process/manager.py` | FD 残留：`_cleanup` 已关闭 `stdin`/`stdout`/`stderr` 全部 stream，v2 审计报告中所述问题已实际修复 |
| #8 🟢 | `services/approval_service.py` | `_locks` 字典泄漏：`submit_manual_approval` 审批完成后已执行 `self._locks.pop(session_id, None)` 清理锁对象 |
| #9 🟢 | `storage/session_store.py` | `persist` 异常处理：`tmp_path = None` 已前置到 `try` 块之前，避免 `NameError` |
| #10 🟢 | `models/schemas.py` | `elapsed_sec` 语义：已优先基于 `started_at` 计算，无则回退 `created_at` |
| #11 🟢 | `wire/session.py` | `import time` 内部导入：模块顶部已存在 `import time` |

---

## 整体评价

v2 审计报告中：
- **1 项 P0 高等级问题**（`_append_output` O(n²)）已彻底修复
- **5 项中等级问题**中，2 项已修复（`get_logs` 性能、`config` 注入），3 项为设计取舍或已实际修复但报告未更新
- **5 项低等级问题**均已修复或确认无需改动

本轮修改后，系统在生产可用性上已满足进入 M4（72h 压测）的前提条件。
