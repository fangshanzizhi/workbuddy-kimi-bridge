#!/usr/bin/env python3
"""
kimi-bridge MCP 服务器
让 WorkBuddy 通过标准 MCP 协议发现和使用 bridge 的能力。

运行方式：
    py -m uvicorn bridge-mcp-server:app --host 127.0.0.1 --port 9001

WorkBuddy 配置（添加到 ~/.workbuddy/connectors/<your-id>/mcp.json）：
{
  "mcpServers": {
    "kimi-bridge": {
      "type": "streamable-http",
      "url": "http://127.0.0.1:9001/mcp",
      "timeout": 120000
    }
  }
}
"""

import os
from typing import Optional

import httpx
from mcp.server.fastmcp import FastMCP

BRIDGE_API_URL = os.environ.get("BRIDGE_API_URL", "http://127.0.0.1:8742")
DEFAULT_CWD = os.environ.get("BRIDGE_DEFAULT_CWD", "")

mcp = FastMCP(
    "kimi-bridge",
    instructions=(
        "kimi-bridge 是一个本地 AI 任务调度器。"
        "你可以通过它创建任务，让本地 kimi-code CLI 执行用户的指令，"
        "并查询任务状态、停止任务、审批工具调用。"
        "\n\n重要提示：当用户要求创建文件或操作文件时，"
        "请在 prompt 中使用绝对路径（例如 C:/Users/lenovo/Documents/project/hello.py），"
        "因为 kimi-code CLI 不会自动使用子进程的工作目录。"
    ),
)

client = httpx.Client(base_url=BRIDGE_API_URL, timeout=300)


def _build_payload(prompt: str, session_id: Optional[str], cwd: Optional[str]) -> dict:
    payload = {"prompt": prompt}
    if session_id:
        payload["session_id"] = session_id
    effective_cwd = cwd or DEFAULT_CWD
    if effective_cwd:
        payload["cwd"] = effective_cwd
    return payload


@mcp.tool()
def create_task(
    prompt: str,
    session_id: Optional[str] = None,
    cwd: Optional[str] = None,
) -> str:
    """
    创建一个新任务，让 kimi-code CLI 执行用户指令。

    Args:
        prompt: 用户指令，例如"帮我写一个 Python 快速排序"
        session_id: 可选，自定义任务 ID。不传则由系统自动生成。
        cwd: 可选，子进程工作目录。例如 "C:\\Users\\lenovo\\Documents"

    Returns:
        任务的 session_id
    """
    payload = _build_payload(prompt, session_id, cwd)
    resp = client.post("/task", json=payload)
    resp.raise_for_status()
    data = resp.json()
    return data["session_id"]


@mcp.tool()
def get_task_status(session_id: str) -> str:
    """
    查询任务当前状态。

    Args:
        session_id: 任务 ID

    Returns:
        JSON 格式的任务状态，包含 status、output、pending_request 等字段
    """
    resp = client.get(f"/task/{session_id}")
    resp.raise_for_status()
    return resp.text


@mcp.tool()
def get_task_logs(session_id: str, tail: int = 50) -> str:
    """
    查询任务输出日志。

    Args:
        session_id: 任务 ID
        tail: 返回最近多少行，默认 50 行

    Returns:
        任务输出文本（多行拼接）
    """
    resp = client.get(f"/task/{session_id}/logs", params={"tail": tail})
    resp.raise_for_status()
    data = resp.json()
    return "\n".join(data.get("lines", []))


@mcp.tool()
def list_tasks() -> str:
    """
    列出所有任务。

    Returns:
        JSON 格式的任务列表
    """
    resp = client.get("/tasks")
    resp.raise_for_status()
    return resp.text


@mcp.tool()
def stop_task(session_id: str) -> str:
    """
    停止一个正在运行的任务。

    Args:
        session_id: 任务 ID

    Returns:
        JSON 格式的最终状态
    """
    resp = client.post(f"/task/{session_id}/stop")
    resp.raise_for_status()
    return resp.text


@mcp.tool()
def approve_task(session_id: str, approved: bool = True, reason: str = "") -> str:
    """
    审批一个处于 awaiting_approval 状态的任务。

    Args:
        session_id: 任务 ID
        approved: 是否批准，True=批准，False=拒绝
        reason: 审批理由

    Returns:
        JSON 格式的审批结果
    """
    resp = client.post(
        f"/task/{session_id}/approve",
        json={"approved": approved, "reason": reason},
    )
    resp.raise_for_status()
    return resp.text


@mcp.tool()
def run_task(
    prompt: str,
    session_id: Optional[str] = None,
    cwd: Optional[str] = None,
    timeout: int = 300,
) -> str:
    """
    创建任务并阻塞轮询直到任务完成。适合简单问答场景。

    Args:
        prompt: 用户指令
        session_id: 可选，自定义任务 ID
        cwd: 可选，子进程工作目录
        timeout: 最长等待秒数，默认 120

    Returns:
        任务完成后的输出内容
    """
    import json
    import time

    sid = create_task(prompt, session_id, cwd)
    deadline = time.time() + timeout

    while time.time() < deadline:
        status_text = get_task_status(sid)
        status = json.loads(status_text)
        st = status.get("status")

        if st == "awaiting_approval":
            pending = status.get("pending_request")
            if pending:
                # 默认自动批准，后续可改为让用户确认
                approve_task(sid, approved=True, reason="auto approved by WorkBuddy")
            continue

        if st in ("finished", "error", "stopped", "timeout"):
            output = status.get("output", "")
            if not output:
                output = get_task_logs(sid, tail=100)
            return f"[{st}] {output}"

        time.sleep(1)

    return f"任务 {sid} 超时未完成"


# Streamable HTTP app，供 uvicorn 启动
app = mcp.streamable_http_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=9001)
