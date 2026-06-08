#!/usr/bin/env python3
"""
重构版跨层集成测试
测试链路：bridge-core (Python) -> bridge_api (gRPC + HTTP) -> HTTP Client
"""

import os
import subprocess
import sys
import tempfile
import time

import httpx

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_DIR = os.path.join(PROJECT_ROOT, "bridge-core")
API_DIR = os.path.join(PROJECT_ROOT, "bridge_api")
CORE_ADDR = "127.0.0.1:50051"
API_URL = "http://127.0.0.1:8742"


def start_core(stdout, stderr):
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([PROJECT_ROOT, CORE_DIR, os.path.join(CORE_DIR, "generated")])
    return subprocess.Popen(
        [sys.executable, os.path.join(CORE_DIR, "server.py"), CORE_ADDR],
        env=env,
        stdout=stdout,
        stderr=stderr,
    )


def start_api(stdout, stderr):
    env = os.environ.copy()
    env["PYTHONPATH"] = PROJECT_ROOT
    env["BRIDGE_API_CORE_ADDR"] = CORE_ADDR
    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "bridge_api.main:create_app", "--factory", "--host", "127.0.0.1", "--port", "8742"],
        cwd=PROJECT_ROOT,
        env=env,
        stdout=stdout,
        stderr=stderr,
    )


def wait_for_api(timeout=30):
    for _ in range(timeout * 5):
        try:
            r = httpx.get(f"{API_URL}/health", timeout=1)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def tail(path, n=2000):
    if not os.path.exists(path):
        return ""
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()
    return content[-n:]


def run_tests():
    print("=" * 60)
    print("kimi-bridge v2.0 重构集成测试")
    print("=" * 60)

    core_out = tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".log")
    core_err = tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".log")
    api_out = tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".log")
    api_err = tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".log")

    core_proc = start_core(core_out, core_err)
    time.sleep(1)
    api_proc = start_api(api_out, api_err)

    try:
        if not wait_for_api():
            print("[FAIL] bridge_api 启动超时")
            return False

        print("[OK] bridge_api 已启动")

        client = httpx.Client(base_url=API_URL)

        # TC-P-001: 创建任务
        print("\n[TEST] TC-P-001 创建任务")
        r = client.post("/task", json={"prompt": "hello integration test"})
        print(f"  status={r.status_code}, body={r.text[:200]}")
        assert r.status_code == 200, f"创建任务失败: {r.text}"
        data = r.json()
        session_id = data["session_id"]
        print(f"[PASS] 任务已创建: {session_id}")

        # TC-P-002: 查询任务状态
        print("\n[TEST] TC-P-002 查询任务状态")
        time.sleep(0.5)
        r = client.get(f"/task/{session_id}")
        print(f"  status={r.status_code}, body={r.text[:200]}")
        assert r.status_code == 200
        print("[PASS] 状态查询成功")

        # TC-P-006: 任务列表
        print("\n[TEST] TC-P-006 任务列表")
        r = client.get("/tasks")
        print(f"  status={r.status_code}, body={r.text[:200]}")
        assert r.status_code == 200
        print("[PASS] 任务列表成功")

        # TC-P-003: 停止任务
        print("\n[TEST] TC-P-003 停止任务")
        r = client.post(f"/task/{session_id}/stop")
        print(f"  status={r.status_code}, body={r.text[:200]}")
        assert r.status_code == 200
        print("[PASS] 停止任务成功")

        # TC-P-007: 健康检查
        print("\n[TEST] TC-P-007 健康检查")
        r = client.get("/health")
        print(f"  status={r.status_code}, body={r.text}")
        assert r.status_code == 200
        print("[PASS] 健康检查成功")

        print("\n" + "=" * 60)
        print("全部集成测试通过 [PASS]")
        print("=" * 60)
        return True

    except Exception as e:
        print(f"\n[FAIL] 测试失败: {e}")
        import traceback
        traceback.print_exc()
        return False

    finally:
        print("\n[清理] 停止服务...")
        api_proc.terminate()
        core_proc.terminate()
        try:
            api_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            api_proc.kill()
        try:
            core_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            core_proc.kill()

        print("\n--- bridge_api stdout ---")
        print(tail(api_out.name))
        print("\n--- bridge_api stderr ---")
        print(tail(api_err.name))
        print("\n--- bridge-core stdout ---")
        print(tail(core_out.name))
        print("\n--- bridge-core stderr ---")
        print(tail(core_err.name))

        for p in (core_out.name, core_err.name, api_out.name, api_err.name):
            try:
                os.remove(p)
            except Exception:
                pass


if __name__ == "__main__":
    ok = run_tests()
    sys.exit(0 if ok else 1)
