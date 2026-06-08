#!/usr/bin/env python3
"""
Mock kimi-cli --wire shim
模拟 kimi-cli 的 Wire 协议行为（JSON-RPC 2.0 over stdin/stdout），
用于端到端功能测试，无需真实的 kimi-cli --wire 支持。

用法:
    python mock_kimi.py --wire --session <session_id>

支持的 JSON-RPC 方法:
    - initialize → 返回 protocolVersion=1.10
    - prompt → 模拟流式输出（TextPart）+ 可选 ApprovalRequest

环境变量:
    MOCK_KIMI_DELAY_MS   每行输出的延迟（毫秒），默认 50
    MOCK_KIMI_APPROVE    是否自动触发 ApprovalRequest（1=是, 0=否），默认 1
    MOCK_KIMI_EXIT_CODE  进程退出码，默认 0
"""

import json
import sys
import time
import os


def write_msg(obj: dict) -> None:
    line = json.dumps(obj, ensure_ascii=False)
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def read_msg() -> dict | None:
    line = sys.stdin.readline()
    if not line:
        return None
    try:
        return json.loads(line.strip())
    except json.JSONDecodeError:
        return None


def main() -> None:
    args = sys.argv[1:]
    session_id = "default"
    if "--session" in args:
        idx = args.index("--session")
        if idx + 1 < len(args):
            session_id = args[idx + 1]

    delay_ms = int(os.environ.get("MOCK_KIMI_DELAY_MS", "50"))
    approve_mode = os.environ.get("MOCK_KIMI_APPROVE", "1") == "1"
    exit_code = int(os.environ.get("MOCK_KIMI_EXIT_CODE", "0"))

    # 等待并处理 initialize
    msg = read_msg()
    if msg is None:
        sys.exit(1)

    req_id = msg.get("id")
    method = msg.get("method")

    if method == "initialize":
        write_msg({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"protocolVersion": "1.10", "serverInfo": {"name": "mock-kimi"}}
        })
    else:
        write_msg({
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": "Method not found: expected initialize first"}
        })
        sys.exit(1)

    # 等待 prompt
    msg = read_msg()
    if msg is None:
        sys.exit(0)

    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params", {})
    prompt = params.get("content", "")

    if method == "prompt":
        # 模拟流式输出
        words = [
            "Hello",
            " from",
            " mock",
            " kimi",
            "!",
            " Session",
            f" {session_id}.",
            " Prompt",
            " was:",
            f" '{prompt[:30]}...'" if len(prompt) > 30 else f" '{prompt}'",
        ]
        for word in words:
            write_msg({
                "jsonrpc": "2.0",
                "method": "event",
                "params": {"type": "TextPart", "text": word}
            })
            if delay_ms > 0:
                time.sleep(delay_ms / 1000)

        # 如果需要，模拟一个 ApprovalRequest
        if approve_mode:
            write_msg({
                "jsonrpc": "2.0",
                "method": "ApprovalRequest",
                "id": "req-1",
                "params": {
                    "command": "echo 'mock command'",
                    "description": "Mock approval request for testing"
                }
            })
            # 等待审批响应
            resp = read_msg()
            # 无论审批结果如何，继续输出
            write_msg({
                "jsonrpc": "2.0",
                "method": "event",
                "params": {"type": "TextPart", "text": "\n[Approval processed, continuing...]"}
            })

        # 最终完成输出
        write_msg({
            "jsonrpc": "2.0",
            "method": "event",
            "params": {"type": "StatusUpdate", "status": "completed"}
        })

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
