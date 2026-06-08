# AGENTS.md — kimi-bridge

> 本文档面向 AI Coding Agent，用于快速理解项目结构、技术栈与开发规范。
> 项目主要注释与文档语言：**中文**

---

## 1. 项目概述

**kimi-bridge** 是一个本地守护进程（Daemon），负责将 `kimi-cli` 的 Wire 协议（JSON-RPC 2.0 over stdin/stdout）封装为标准 **HTTP API**，使上层 Agent 框架（如腾讯 WorkBuddy）能够通过 RESTful 接口：

- 向 `kimi-cli` 投递任务（Prompt）
- 实时监控任务执行状态与资源占用
- 控制任务生命周期（启动、停止、日志拉取）
- 对 `kimi-cli` 的工具调用请求进行自动审批或人工挂起审批

**通信链路**：上层框架 → HTTP → bridge → Wire(JSON-RPC) → `kimi-cli`(stdio)

**部署形态**：本地常驻服务，默认监听 `127.0.0.1:8742`，不暴露公网。

---

## 2. 技术栈

| 层次 | 选型 | 版本/说明 |
|------|------|----------|
| 语言运行时 | Python | ≥ 3.10（大量使用 `asyncio`、`typing`） |
| Web 框架 | FastAPI | ≥ 0.110.0，原生 async/await，自动 OpenAPI |
| ASGI 服务器 | uvicorn | ≥ 0.29.0，单进程事件循环 |
| 数据校验/配置 | pydantic + pydantic-settings | ≥ 2.0.0，环境变量自动映射 |
| 进程监控 | psutil | ≥ 5.9.0，CPU/内存/句柄采样、进程存活检测 |
| 子进程交互 | `asyncio.subprocess` | 异步读写 stdin/stdout，避免阻塞事件循环 |
| 测试框架 | pytest + pytest-asyncio | ≥ 8.0.0 / ≥ 0.23.0，asyncio_mode = auto |
| HTTP 测试客户端 | httpx | ≥ 0.27.0，FastAPI TestClient 底层依赖 |
| 状态存储 | 内存 dict + 可选 JSON 文件 | 低延迟优先，重启丢状态可接受 |
| 日志 | Python `logging` | 标准库 + RotatingFileHandler，支持脱敏 |

**无构建工具**：本项目没有 `pyproject.toml`、`setup.py`、`setup.cfg` 或 `package.json`。依赖通过 `requirements.txt` 管理，直接以源码形式运行。

---

## 3. 项目结构与模块划分

```
kimi-bridge/
├── api/                      # HTTP API 层（FastAPI Routers）
│   ├── task.py               # /task、/task/{sid}、/task/{sid}/logs、/tasks
│   ├── control.py            # /task/{sid}/stop、/task/{sid}/approve
│   └── monitor.py            # /health、/metrics
├── services/                 # 业务服务层
│   ├── task_service.py       # 任务生命周期编排（启动、停止、查询、列表）
│   └── approval_service.py   # 审批状态机（自动审批、人工审批提交）
├── wire/                     # Wire 协议引擎（与 kimi-cli 通信）
│   ├── protocol.py           # JSON-RPC 2.0 编解码、行缓冲读写、非法字符过滤
│   ├── session.py            # 单会话状态机（initialize → prompt → event 流）
│   └── handler.py            # 事件分发钩子（TextPart、StatusUpdate、ApprovalRequest）
├── process/                  # 进程管理
│   ├── manager.py            # asyncio.subprocess 封装、SIGTERM/SIGKILL 分级终止
│   └── watchdog.py           # 超时检测、僵尸进程扫描、资源采样
├── storage/                  # 存储层
│   └── session_store.py      # 协程安全的内存字典 + 可选 JSON 持久化
├── models/                   # Pydantic 数据模型
│   └── schemas.py            # TaskInfo、TaskStatus、ApprovalRequest、JsonRpcMessage 等
├── common/                   # 公共组件
│   ├── exceptions.py         # 领域异常类（BridgeException 及子类，带 http_status/error_code）
│   └── sanitizer.py          # 日志脱敏（API Key、Bearer Token、密码、私钥正则掩码）
├── config.py                 # BridgeConfig（Pydantic BaseSettings，环境变量读取）
├── main.py                   # FastAPI 应用工厂、 lifespan 生命周期、全局异常处理器
├── kimi-bridge.py            # 入口脚本：解析配置并启动 uvicorn
├── requirements.txt          # 依赖清单
└── tests/                    # 单元测试
    ├── conftest.py           # pytest 共享 fixtures（asyncio 模式配置）
    ├── test_api.py           # API 层测试（FastAPI TestClient + mock）
    ├── test_services.py      # 业务服务层测试
    ├── test_wire_session.py  # WireSession 状态机测试
    ├── test_wire_protocol.py # JSON-RPC 编解码测试
    ├── test_process_manager.py # 进程管理测试
    ├── test_watchdog.py      # 看门狗测试
    ├── test_storage.py       # SessionStore 测试
    ├── test_models.py        # 数据模型测试
    ├── test_config.py        # 配置中心测试
    ├── test_common.py        # 异常与脱敏测试
    └── ...
```

### 核心架构层次

1. **API 层** (`api/`): 接收 HTTP 请求，做参数校验，调用 Service 层，将领域异常转换为 HTTP 状态码。
2. **业务服务层** (`services/`): 编排任务生命周期与审批状态机，处理跨模块事务逻辑。
3. **领域/引擎层** (`wire/`、`process/`、`storage/`): 协议编解码、子进程管理、看门狗、状态存储。
4. **配置与公共层** (`config.py`、`common/`、`models/`): 环境变量配置、异常定义、数据模型、日志脱敏。

---

## 4. 配置说明

配置通过 `config.py` 中的 `BridgeConfig`（继承 `pydantic_settings.BaseSettings`）统一管理，**环境变量前缀为 `KIMI_BRIDGE_`**（大小写不敏感）。

| 环境变量 | 配置属性 | 类型 | 默认值 | 校验规则 |
|----------|----------|------|--------|----------|
| `KIMI_BRIDGE_HOST` | `host` | `str` | `127.0.0.1` | 禁止 `0.0.0.0` |
| `KIMI_BRIDGE_PORT` | `port` | `int` | `8742` | — |
| `KIMI_BRIDGE_LOG_DIR` | `log_dir` | `Path` | `/tmp/kimi_logs` | 自动创建目录 |
| `KIMI_BRIDGE_DEFAULT_TIMEOUT` | `default_timeout` | `int` | `600` | 秒 |
| `KIMI_BRIDGE_OUTPUT_LIMIT` | `output_limit` | `int` | `10485760` | 字节（10MB） |
| `KIMI_BRIDGE_MAX_CONCURRENT` | `max_concurrent_tasks` | `int` | `5` | 并发上限 |
| `KIMI_CLI_PATH` | `kimi_cli_path` | `str` | `kimi` | CLI 可执行文件路径 |
| `KIMI_BRIDGE_LOG_LEVEL` | `log_level` | `str` | `INFO` | DEBUG/INFO/WARNING/ERROR |
| `KIMI_BRIDGE_WATCHDOG_INTERVAL` | `watchdog_interval` | `int` | `30` | 秒 |
| `KIMI_BRIDGE_SIGKILL_DELAY` | `sigkill_delay` | `int` | `5` | 秒 |

**注意**：`BridgeConfig` 实例化时会自动读取环境变量，无需手动解析 `os.environ`。

---

## 5. 构建与运行命令

### 安装依赖

```bash
pip install -r requirements.txt
```

### 启动服务

```bash
python kimi-bridge.py
```

默认监听 `127.0.0.1:8742`。可通过环境变量覆盖：

```bash
KIMI_BRIDGE_PORT=9999 python kimi-bridge.py
```

### 运行测试

```bash
pytest
```

或带覆盖率：

```bash
pytest --cov=. --cov-report=term-missing
```

测试配置在 `tests/conftest.py` 中设置了 `asyncio_mode = "auto"`，所有 async 测试函数无需额外标记即可自动使用事件循环。

---

## 6. 代码风格规范

### 语言与注释
- **源代码注释使用中文**，需保持与现有代码一致。
- 文档字符串（docstring）使用中文描述职责、参数与返回值。

### 类型提示
- 强制使用 Python 类型提示，尤其是公共函数参数与返回值。
- Pydantic v2 模型用于所有数据校验与序列化。
- 枚举类型使用 `str, Enum`（如 `TaskStatus`），便于 JSON 序列化。

### 异步编程
- IO 密集型操作（HTTP 处理、子进程通信、文件读写）必须使用 `async`/`await`。
- `SessionStore` 使用 `asyncio.Lock` 保护并发读写，禁止在协程中使用同步阻塞调用（如 `time.sleep`）。

### 异常处理
- 领域异常继承自 `BridgeException`（定义在 `common/exceptions.py`），每个子类带有 `http_status` 和 `error_code`。
- FastAPI 全局异常处理器在 `main.py` 中注册，将领域异常自动转换为 JSONResponse。
- **不要在 API 层捕获所有异常吞掉**，应让未知异常进入全局 `generic_exception_handler`，记录日志并返回 500。

### 日志
- 使用 `logging.getLogger(__name__)` 获取模块级 logger。
- 日志格式：`%(asctime)s - %(name)s - %(levelname)s - %(message)s`
- 日志文件通过 `RotatingFileHandler` 轮转，单文件 10MB，保留 3 个备份。
- **敏感信息必须脱敏**：`common.sanitizer.sanitize()` 用于在返回输出前掩码 API Key、Token、密码、私钥等。

### 模块导入
- 内部模块优先使用相对包导入（如 `from models import TaskInfo`），避免修改 `sys.path`。
- `__init__.py` 中显式导出公共接口（`__all__`）。

---

## 7. 测试策略

### 测试分层
- **API 层测试** (`test_api.py`): 使用 `fastapi.testclient.TestClient`，对 Service 层进行 `unittest.mock.patch`，验证 HTTP 状态码与响应结构。
- **服务层测试** (`test_services.py`): 对 `TaskService` 和 `ApprovalService` 进行单元测试，mock `ProcessManager` 和 `WireSession`。
- **Wire 协议测试** (`test_wire_session.py`, `test_wire_protocol.py`): 模拟 `asyncio.StreamReader`/`StreamWriter`，验证 JSON-RPC 编解码、握手、事件处理、输出截断。
- **进程/存储/配置测试**: 分别验证 `ProcessManager` 的终止策略、`SessionStore` 的持久化、`BridgeConfig` 的校验规则。

### Mock 规范
- 大量使用 `unittest.mock.AsyncMock`、`MagicMock`、`patch`。
- 模拟 `asyncio.subprocess.Process` 时，需手动构造 `asyncio.StreamReader` 和 `asyncio.StreamWriter`（参考 `test_wire_session.py` 中的 `mock_process` fixture）。

### 测试运行环境
- `pytest-asyncio` 已配置为 `auto` 模式，测试函数声明为 `async def` 即可。
- `event_loop` fixture 在 `conftest.py` 中定义，每个测试使用独立事件循环。

---

## 8. 安全注意事项

### 网络安全
- **严禁绑定 `0.0.0.0`**：`BridgeConfig` 的 `host` 字段校验器会显式拒绝 `0.0.0.0`，防止服务暴露到公网。
- 服务仅设计为本地 loopback 访问（`127.0.0.1`）。

### 命令注入防护
- `prompt` 字段仅作为 Wire 协议的 `content` 参数传递，**绝不进入 shell 拼接**。
- `ProcessManager.spawn()` 使用 `asyncio.create_subprocess_exec(*args)` 传入列表参数，而非 `shell=True`。

### 敏感信息脱敏
- `common/sanitizer.py` 定义了正则模式列表，覆盖：
  - OpenAI / Kimi API Key (`sk-...`)
  - Bearer Token
  - 阿里云 (`LTAI...`) / 腾讯云 (`AKID...`) AccessKey
  - 密码字段 (`"password": "..."`)
  - 私钥片段 (`-----BEGIN PRIVATE KEY-----`)
- 脱敏在 HTTP 返回 `output` / `logs` 前执行，避免敏感信息泄露。

### 资源边界
- 单任务输出缓冲上限默认 10MB，超限自动截断并标记 `output_truncated`，防止内存无限增长。
- 并发任务数硬上限默认 5，超出返回 `429 Too Many Requests`。
- 任务超时默认 600 秒，超时后看门狗自动 `SIGTERM → SIGKILL` 终止子进程。

---

## 9. 部署说明

### 直接运行

```bash
python kimi-bridge.py
```

### systemd 托管（推荐）

```ini
[Unit]
Description=Kimi CLI Bridge for WorkBuddy
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/opt/kimi-bridge
ExecStart=/usr/bin/python3 /opt/kimi-bridge/kimi-bridge.py
Restart=always
RestartSec=5
Environment="KIMI_BRIDGE_PORT=8742"

[Install]
WantedBy=multi-user.target
```

### 关键部署前提
- 目标机器已安装 Python 3.10+。
- 本地已安装 `kimi-cli` 且 `kimi --wire` 可用（`kimi_cli_path` 默认可执行）。
- `log_dir` 目录有写权限。

---

## 10. 关键接口速查

| 方法 | 路径 | 描述 |
|------|------|------|
| POST | `/task` | 启动任务 |
| GET | `/task/{session_id}` | 查询任务状态（含资源采样） |
| GET | `/task/{session_id}/logs` | 拉取日志，支持 `?tail=N` |
| POST | `/task/{session_id}/stop` | 停止任务（SIGTERM → SIGKILL） |
| POST | `/task/{session_id}/approve` | 审批工具调用 |
| GET | `/tasks` | 列出所有任务摘要 |
| GET | `/health` | 健康检查 |
| GET | `/metrics` | Prometheus 文本格式指标（可选） |

---

## 11. 修改代码时的注意事项

1. **修改 Pydantic 模型**（`models/schemas.py`）时，同步检查 `storage/session_store.py` 的持久化/加载逻辑，确保字段兼容性。
2. **修改 Wire 协议相关代码**（`wire/`）时，注意 `wire/session.py` 中的 `_reader_loop` 是后台协程，生命周期由 `WireSession.start()` / `stop()` 管理。
3. **修改进程管理逻辑**（`process/manager.py`）时，务必在终止后调用 `_cleanup()` 释放文件描述符，避免 fd 泄漏。
4. **新增领域异常**时，继承 `BridgeException` 并设置正确的 `http_status` 和 `error_code`，然后在 `main.py` 中确认全局处理器已覆盖。
5. **新增配置项**时，在 `config.py` 的 `BridgeConfig` 中声明，并补充 `tests/test_config.py` 中的默认值测试。
6. **所有修改应伴随对应的单元测试**，测试文件命名遵循 `test_<module_name>.py` 约定。

---

## 12. 多 Agent 协作开发流程

本项目采用**多 Agent 角色协作**的工作模式，各角色与交付物对应关系如下：

| 角色 | 职责 | 交付物 |
|------|------|--------|
| **需求分析 Agent** | 编写需求文档 | `dev_files/prd.md` |
| **测试 Agent** | 编写功能测试案例与测试场景 | `dev_files/test_cases.md`（表格）、`dev_files/test_scenarios.md`（表格） |
| **详细设计 Agent** | 完成系统设计与详细设计 | `dev_files/system_design.md`、`dev_files/detailed_design.md` |
| **开发 Agent** | 按详细设计完成开发 + 编写单元测试 | 源码（`api/`、`services/`、`wire/`、`process/`、`storage/` 等）+ `tests/` 单元测试 |
| **代码审计 Agent** | 审计代码并提供 review 意见 | `dev_files/audit/code_audit_report_v*.md` |

### 12.1 工作流步骤

```
步骤1: 需求分析 Agent 完成需求文档
    ↓ 输出: dev_files/prd.md

步骤2: 测试 Agent 根据需求编写测试案例和场景
    ↓ 输出: dev_files/test_cases.md、dev_files/test_scenarios.md
    （可与步骤3并行）

步骤3: 详细设计 Agent 完成系统设计与详细设计
    ↓ 输出: dev_files/system_design.md、dev_files/detailed_design.md

步骤4: 开发 Agent 读取详细设计完成开发 + 编写单元测试
    ↓ 输出: 源码 + tests/ 单元测试

步骤5: 代码审计 Agent 审计代码并提供审计意见
    ↓ 输出: dev_files/audit/code_audit_report_v1.md

步骤6: 开发 Agent 根据审计意见修改代码 + 再次编写单元测试
    ↓ 通过 → 代码审计 Agent 再次提供修改意见

步骤7: 开发 Agent 根据意见再次修改 + 单元测试
    ↓ 通过 → 交付开发成果

步骤8: 测试 Agent 执行测试案例 + 编写测试报告
    ↓ 全部通过 → 交付产品
```

### 12.2 流程规则

1. **并行约束**：步骤2（测试案例编写）与步骤3（详细设计）可并行；其余步骤为严格前后依赖。
2. **审计迭代**：至少经历两轮审计-修改循环（v1 审计 → 修改 → v2 审计 → 修改）。
3. **文档存放**：
   - 需求/设计/测试文档统一放在 `dev_files/` 根目录
   - 审计报告统一放在 `dev_files/audit/` 目录
   - 修改清单（`modifications_v*.md`）和测试报告（`test_report_v*.md`）放在 `dev_files/` 根目录
4. **测试准入**：每轮修改后必须重新运行全部单元测试，110/110 通过方可进入下一轮审计或交付。

---

*本文档基于项目实际源码与 dev_files/ 中的需求、设计文档整理而成。*
