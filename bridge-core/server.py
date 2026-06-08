#!/usr/bin/env python3
"""
bridge-core
真实的进程调度核心。
启动本地 CLI（如 kimi-code）子进程，采集 stdout 输出并转换为 gRPC 事件流。
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from concurrent import futures
from dataclasses import dataclass, field
from typing import Dict, Optional

import grpc

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(SCRIPT_DIR, "generated"))

import bridge_pb2
import bridge_pb2_grpc


# 可通过环境变量配置调用的 CLI
CLI_COMMAND = os.environ.get("BRIDGE_CLI", "kimi")
CLI_SHELL_PATH = os.environ.get("KIMI_SHELL_PATH", "")


def _resolve_shell_path() -> str:
    """自动检测 Git Bash 路径，如果环境变量未设置"""
    if CLI_SHELL_PATH:
        return CLI_SHELL_PATH
    candidates = [
        r"D:\Program Files\Gitinash.exe",
        r"C:\Program Files\Gitinash.exe",
        r"C:\Program Files (x86)\Gitinash.exe",
        os.path.expanduser("~\AppData\Local\Programs\Gitinash.exe"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return ""


CLI_SHELL_PATH = _resolve_shell_path()


def _resolve_cli() -> Optional[str]:
    """查找可用的 CLI 可执行文件路径"""
    path = shutil.which(CLI_COMMAND)
    if path:
        return path
    # 尝试常见安装位置
    candidates = [
        os.path.expanduser("~/.kimi-code/bin/kimi.exe"),
        os.path.expanduser("~/.kimi-code/bin/kimi"),
        r"C:\Users\lenovo\.kimi-code\bin\kimi.exe",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


@dataclass
class RealProcess:
    pid: int
    prompt: str
    proc: subprocess.Popen
    alive: bool = True
    exit_code: Optional[int] = None
    output: list = field(default_factory=list)
    status: str = "started"
    pending_request: Optional[dict] = None
    event_queue: asyncio.Queue = field(default_factory=asyncio.Queue)
    _reader_thread: Optional[threading.Thread] = None
    _stderr_thread: Optional[threading.Thread] = None


class RealBridgeCoreServicer(bridge_pb2_grpc.BridgeCoreServicer):
    def __init__(self, loop: asyncio.AbstractEventLoop):
        self.processes: Dict[str, RealProcess] = {}
        self.event_queues: Dict[str, asyncio.Queue] = {}
        self.next_pid = 10000
        self._loop = loop
        self._cli_path = _resolve_cli()
        if not self._cli_path:
            print("[bridge-core] WARNING: CLI not found. Set BRIDGE_CLI env or add kimi to PATH.")
        # 全局事件队列：所有 session 的事件都会广播到这里，供 SubscribeEvents 消费
        self._global_event_queue = asyncio.Queue()
        # 全局事件队列：所有 session 的事件都会广播到这里，供 SubscribeEvents 消费
        self._global_event_queue = asyncio.Queue()

    def _get_or_create_queue(self, session_id: str) -> asyncio.Queue:
        if session_id not in self.event_queues:
            self.event_queues[session_id] = asyncio.Queue()
        return self.event_queues[session_id]

    def Spawn(self, request, context):
        session_id = request.session_id
        prompt = request.prompt
        cwd = request.cwd if request.cwd else ""
        pid = self.next_pid
        self.next_pid += 1

        q = self._get_or_create_queue(session_id)

        try:
            proc = self._spawn_subprocess(session_id, prompt, cwd)
        except Exception as e:
            return bridge_pb2.SpawnResponse(
                session_id=session_id,
                pid=0,
                success=False,
                error=f"spawn failed: {e}",
            )

        real_proc = RealProcess(
            pid=pid,
            prompt=prompt,
            proc=proc,
            event_queue=q,
        )
        self.processes[session_id] = real_proc

        # 启动 stdout/stderr 读取线程
        rt = threading.Thread(
            target=self._stdout_reader,
            args=(session_id, proc.stdout),
            daemon=True,
        )
        rt.start()
        real_proc._reader_thread = rt

        et = threading.Thread(
            target=self._stderr_reader,
            args=(session_id, proc.stderr),
            daemon=True,
        )
        et.start()
        real_proc._stderr_thread = et

        # 发送初始化事件
        self._put_event(
            session_id,
            bridge_pb2.Event(
                session_id=session_id,
                timestamp_ms=now_ms(),
                initialized=bridge_pb2.InitializedEvent(protocol_version="1.10"),
            ),
        )
        self._put_event(
            session_id,
            bridge_pb2.Event(
                session_id=session_id,
                timestamp_ms=now_ms(),
                status_update=bridge_pb2.StatusUpdateEvent(status="running"),
            ),
        )

        # 启动退出监控
        threading.Thread(
            target=self._wait_exit,
            args=(session_id, proc),
            daemon=True,
        ).start()

        return bridge_pb2.SpawnResponse(
            session_id=session_id,
            pid=pid,
            success=True,
            error="",
        )

    def _spawn_subprocess(self, session_id: str, prompt: str, cwd: str = "") -> subprocess.Popen:
        if not self._cli_path:
            raise RuntimeError(f"CLI '{CLI_COMMAND}' not found in PATH")

        # 构造命令：kimi -p "prompt" --output-format stream-json
        # -p 模式下，kimi-code 会自动执行工具调用并输出 JSON 流
        cmd = [
            self._cli_path,
            "-p", prompt,
            "--output-format", "stream-json",
            # 注意：-p 模式下 kimi 会自动执行工具调用，不能加 -y
        ]

        env = os.environ.copy()
        if CLI_SHELL_PATH:
            env["KIMI_SHELL_PATH"] = CLI_SHELL_PATH

        kwargs = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": env,
        }
        if cwd:
            kwargs["cwd"] = cwd

        return subprocess.Popen(cmd, **kwargs)

    def _stdout_reader(self, session_id: str, stdout):
        """后台线程：读取子进程 stdout，解析为事件"""
        if stdout is None:
            return
        try:
            for line in stdout:
                line = line.rstrip("\n").rstrip("\r")
                if not line:
                    continue
                self._parse_and_emit(session_id, line)
        except Exception as e:
            self._put_event(
                session_id,
                bridge_pb2.Event(
                    session_id=session_id,
                    timestamp_ms=now_ms(),
                    error=bridge_pb2.ErrorEvent(message=f"stdout reader error: {e}"),
                ),
            )

    def _stderr_reader(self, session_id: str, stderr):
        """后台线程：读取子进程 stderr，作为错误事件或原始文本"""
        if stderr is None:
            return
        try:
            for line in stderr:
                line = line.rstrip("\n").rstrip("\r")
                if not line:
                    continue
                # 简单将 stderr 作为 text_part 输出（便于调试）
                self._put_event(
                    session_id,
                    bridge_pb2.Event(
                        session_id=session_id,
                        timestamp_ms=now_ms(),
                        text_part=bridge_pb2.TextPartEvent(text=f"[stderr] {line}"),
                    ),
                )
        except Exception:
            pass

    def _parse_and_emit(self, session_id: str, line: str):
        """解析 kimi stream-json 输出行并发送事件"""
        proc = self.processes.get(session_id)
        if proc:
            proc.output.append(line)

        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            # 非 JSON 行，作为原始文本输出
            self._put_event(
                session_id,
                bridge_pb2.Event(
                    session_id=session_id,
                    timestamp_ms=now_ms(),
                    text_part=bridge_pb2.TextPartEvent(text=line),
                ),
            )
            return

        role = data.get("role")
        content = data.get("content", "")
        tool_calls = data.get("tool_calls")

        if role == "assistant":
            # 发送文本内容
            if content:
                chunks = self._split_content(content)
                for chunk in chunks:
                    self._put_event(
                        session_id,
                        bridge_pb2.Event(
                            session_id=session_id,
                            timestamp_ms=now_ms(),
                            text_part=bridge_pb2.TextPartEvent(text=chunk),
                        ),
                    )
            # 发送工具调用请求事件（kimi 已自动执行，此处仅用于审计/通知）
            if tool_calls:
                for tc in tool_calls:
                    fn = tc.get("function", {})
                    name = fn.get("name", "unknown")
                    args = fn.get("arguments", "")
                    req_id = tc.get("id", f"req-{uuid.uuid4().hex[:8]}")
                    self._put_event(
                        session_id,
                        bridge_pb2.Event(
                            session_id=session_id,
                            timestamp_ms=now_ms(),
                            approval_request=bridge_pb2.ApprovalRequestEvent(
                                request_id=req_id,
                                command=f"{name} {args}",
                                description=f"kimi 自动执行工具: {name}",
                            ),
                        ),
                    )
        elif role == "tool":
            # 工具执行结果
            tool_content = data.get("content", "")
            if tool_content:
                self._put_event(
                    session_id,
                    bridge_pb2.Event(
                        session_id=session_id,
                        timestamp_ms=now_ms(),
                        text_part=bridge_pb2.TextPartEvent(text=f"[tool result] {tool_content}"),
                    ),
                )
        elif role == "meta":
            # meta 消息可选择忽略，或作为状态更新
            self._put_event(
                session_id,
                bridge_pb2.Event(
                    session_id=session_id,
                    timestamp_ms=now_ms(),
                    status_update=bridge_pb2.StatusUpdateEvent(
                        status="running", message=data.get("type", "meta")
                    ),
                ),
            )

    def _split_content(self, content: str, max_chunk: int = 80) -> list:
        """将长文本拆分为多个片段，模拟流式输出"""
        if len(content) <= max_chunk:
            return [content]
        # 优先按句子结束符拆分
        delimiters = ("。", "？", "！", ". ", "? ", "! ", "\n")
        chunks = []
        start = 0
        while start < len(content):
            end = start + max_chunk
            if end >= len(content):
                chunks.append(content[start:])
                break
            # 向后查找最近的句子结束符
            found = -1
            for d in delimiters:
                idx = content.rfind(d, start, end + len(d))
                if idx > start:
                    found = max(found, idx + len(d))
            if found <= start:
                found = end
            chunks.append(content[start:found])
            start = found
        return chunks

    def _wait_exit(self, session_id: str, proc: subprocess.Popen):
        """后台线程：等待子进程退出"""
        try:
            exit_code = proc.wait()
        except Exception as e:
            exit_code = -1
            print(f"[bridge-core] wait exit error for {session_id}: {e}")

        real_proc = self.processes.get(session_id)
        if real_proc:
            real_proc.alive = False
            real_proc.exit_code = exit_code
            real_proc.status = "finished" if exit_code == 0 else "error"

        self._put_event(
            session_id,
            bridge_pb2.Event(
                session_id=session_id,
                timestamp_ms=now_ms(),
                process_exit=bridge_pb2.ProcessExitEvent(
                    exit_code=exit_code or 0,
                    stderr_tail="",
                ),
            ),
        )

    def _put_event(self, session_id: str, event: bridge_pb2.Event):
        """线程安全地向事件队列放入事件，同时广播到全局队列供 SubscribeEvents 消费"""
        q = self._get_or_create_queue(session_id)
        try:
            asyncio.run_coroutine_threadsafe(q.put(event), self._loop)
        except Exception as e:
            print(f"[bridge-core] put_event error: {e}")
        # 广播到全局队列
        try:
            asyncio.run_coroutine_threadsafe(self._global_event_queue.put(event), self._loop)
        except Exception as e:
            print(f"[bridge-core] global broadcast error: {e}")

    def StopProcess(self, request, context):
        session_id = request.session_id
        proc = self.processes.get(session_id)
        if not proc:
            return bridge_pb2.StopResponse(
                session_id=session_id, success=False, error="session not found"
            )

        try:
            if proc.proc.poll() is None:
                proc.proc.terminate()
                try:
                    proc.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.proc.kill()
                    proc.proc.wait(timeout=2)
        except Exception as e:
            return bridge_pb2.StopResponse(
                session_id=session_id, success=False, error=f"stop failed: {e}"
            )

        proc.alive = False
        proc.exit_code = 0 if not request.force else 137
        proc.status = "stopped"

        self._put_event(
            session_id,
            bridge_pb2.Event(
                session_id=session_id,
                timestamp_ms=now_ms(),
                process_exit=bridge_pb2.ProcessExitEvent(
                    exit_code=proc.exit_code, stderr_tail=""
                ),
            ),
        )
        return bridge_pb2.StopResponse(
            session_id=session_id, success=True, error=""
        )

    def GetProcessStatus(self, request, context):
        session_id = request.session_id
        proc = self.processes.get(session_id)
        if not proc:
            return bridge_pb2.ProcessStatus(
                session_id=session_id, pid=0, alive=False, exit_code=-1
            )
        alive = proc.proc.poll() is None
        return bridge_pb2.ProcessStatus(
            session_id=session_id,
            pid=proc.pid,
            alive=alive,
            exit_code=proc.exit_code if proc.exit_code is not None else 0,
        )

    def SampleProcess(self, request, context):
        # 简单返回固定值，后续可接入 psutil
        return bridge_pb2.SampleResponse(
            cpu_percent=5.0,
            memory_mb=128.5,
            memory_percent=2.5,
            num_fds=42,
        )

    def SendPrompt(self, request, context):
        session_id = request.session_id
        q = self._get_or_create_queue(session_id)

        def event_stream():
            while True:
                try:
                    ev = asyncio.run_coroutine_threadsafe(
                        asyncio.wait_for(q.get(), timeout=5.0), self._loop
                    ).result()
                    yield ev
                    if ev.WhichOneof("payload") == "process_exit":
                        break
                except Exception:
                    # 超时发送心跳
                    yield bridge_pb2.Event(
                        session_id=session_id,
                        timestamp_ms=now_ms(),
                        status_update=bridge_pb2.StatusUpdateEvent(
                            status="running", message="heartbeat"
                        ),
                    )

        return event_stream()

    def SubmitApproval(self, request, context):
        # 当前使用 -y 模式自动通过，不会触发审批请求。
        # 保留接口以兼容协议，后续接入 ACP 模式时可扩展。
        session_id = request.session_id
        return bridge_pb2.ApprovalResponse(success=True, error="")

    def SubscribeEvents(self, request, context):
        """返回全局事件流：所有 session 的事件都会从这里广播出去"""
        # 先发送一个系统就绪事件
        yield bridge_pb2.Event(
            session_id="__system__",
            timestamp_ms=now_ms(),
            status_update=bridge_pb2.StatusUpdateEvent(status="ok"),
        )
        while True:
            try:
                # 使用 asyncio.run_coroutine_threadsafe 从全局队列取事件
                future = asyncio.run_coroutine_threadsafe(
                    asyncio.wait_for(self._global_event_queue.get(), timeout=5.0),
                    self._loop
                )
                event = future.result(timeout=6.0)
                yield event
            except Exception:
                # 超时发送心跳保持连接
                yield bridge_pb2.Event(
                    session_id="__system__",
                    timestamp_ms=now_ms(),
                    status_update=bridge_pb2.StatusUpdateEvent(status="ok"),
                )


def now_ms() -> int:
    return int(time.time() * 1000)


def start_event_loop(loop: asyncio.AbstractEventLoop):
    asyncio.set_event_loop(loop)
    loop.run_forever()


def serve(addr: str = "127.0.0.1:50051"):
    loop = asyncio.new_event_loop()
    t = threading.Thread(target=start_event_loop, args=(loop,), daemon=True)
    t.start()

    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    bridge_pb2_grpc.add_BridgeCoreServicer_to_server(RealBridgeCoreServicer(loop), server)
    server.add_insecure_port(addr)
    server.start()
    print(f"[bridge-core] gRPC server listening on {addr}")
    print(f"[bridge-core] CLI: {CLI_COMMAND}")
    if CLI_SHELL_PATH:
        print(f"[bridge-core] KIMI_SHELL_PATH: {CLI_SHELL_PATH}")
    try:
        while True:
            time.sleep(86400)
    except KeyboardInterrupt:
        server.stop(0)
        loop.call_soon_threadsafe(loop.stop)


if __name__ == "__main__":
    raw_addr = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1:50051"
    # gRPC 不支持 tcp: 前缀，只接受 host:port
    addr = raw_addr.removeprefix("tcp:")
    serve(addr)
