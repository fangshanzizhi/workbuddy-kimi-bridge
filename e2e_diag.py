#!/usr/bin/env python3
"""分段诊断端到端测试"""
import json
import os
import subprocess
import sys
import time
import httpx

BASE_URL = "http://127.0.0.1:8742"

env = os.environ.copy()
env["PATH"] = os.path.abspath("mock_bin") + os.pathsep + env.get("PATH", "")
env["MOCK_KIMI_DELAY_MS"] = "20"
env["MOCK_KIMI_APPROVE"] = "1"
env["KIMI_BRIDGE_KIMI_CLI_PATH"] = sys.executable
env["KIMI_BRIDGE_KIMI_CLI_ARGS"] = json.dumps(["mock_kimi.py", "--wire"])

proc = subprocess.Popen(
    [sys.executable, "kimi-bridge.py"],
    env=env,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
)

# 等待启动
for _ in range(30):
    try:
        r = httpx.get(f"{BASE_URL}/health", timeout=1)
        if r.status_code == 200:
            print("bridge started")
            break
    except Exception:
        pass
    time.sleep(0.2)
else:
    print("bridge start timeout")
    out, err = proc.communicate(timeout=3)
    print("STDERR:", err[-2000:] if err else "")
    sys.exit(1)

def call(method, path, **kw):
    fn = getattr(httpx, method)
    url = f"{BASE_URL}{path}"
    try:
        r = fn(url, timeout=10, **kw)
        print(f"  {method.upper()} {path} -> {r.status_code}")
        try:
            return r.json()
        except Exception:
            return r.text
    except Exception as e:
        print(f"  {method.upper()} {path} -> ERROR: {e}")
        return None

# 分段测试
print("\n1. health")
call("get", "/health")

print("\n2. create auto_approve=true task")
data = call("post", "/task", json={"prompt": "hello", "session_id": "diag-1", "timeout": 60})
print("  resp:", data)

print("\n3. get task after 0.5s")
time.sleep(0.5)
data = call("get", "/task/diag-1")
print("  status:", data.get("status") if data else None)

print("\n4. create auto_approve=false task")
data = call("post", "/task", json={"prompt": "approval", "session_id": "diag-2", "auto_approve": False, "timeout": 60})
print("  resp:", data)

print("\n5. poll diag-2 for awaiting_approval")
for i in range(15):
    time.sleep(0.3)
    data = call("get", "/task/diag-2")
    status = data.get("status") if data else None
    print(f"    poll {i}: status={status}")
    if status == "awaiting_approval":
        break

print("\n6. create conflict with diag-2")
data = call("post", "/task", json={"prompt": "conflict", "session_id": "diag-2"})
print("  resp:", data)

print("\n7. approve diag-2")
data = call("post", "/task/diag-2/approve", json={"approved": True, "reason": "test"})
print("  resp:", data)

print("\n8. get not found")
data = call("get", "/task/not-found-xyz")
print("  resp:", data)

print("\n9. stop tasks")
call("post", "/task/diag-1/stop")
call("post", "/task/diag-2/stop")

print("\n10. shutdown bridge")
proc.terminate()
try:
    proc.wait(timeout=5)
except subprocess.TimeoutExpired:
    proc.kill()
print("done")
