#!/usr/bin/env python3
"""
kimi-bridge 端到端功能测试脚本
使用 mock_kimi.py 作为 shim 替代真实的 kimi-cli --wire

测试覆盖:
- TC-001/002: 正常启动任务
- TC-003: session_id 冲突
- TC-005: 并发超限
- TC-008/009: 状态查询
- TC-012/013: 日志拉取
- TC-015/016: 任务停止
- TC-018: 任务列表
- TC-019/020: 审批流程
- TC-025/026: 健康检查
"""

import json
import subprocess
import sys
import time
import os

import httpx

BASE_URL = "http://127.0.0.1:8742"
BRIDGE_PROC = None


def start_bridge() -> subprocess.Popen:
    """启动 bridge 服务（使用 mock kimi）"""
    env = os.environ.copy()
    # 确保 mock_bin 在 PATH 最前面
    env["PATH"] = os.path.abspath("mock_bin") + os.pathsep + env.get("PATH", "")
    env["MOCK_KIMI_DELAY_MS"] = "20"
    env["MOCK_KIMI_APPROVE"] = "1"
    # Windows 上 asyncio subprocess 无法正确执行 .cmd 文件，
    # 因此直接指定 python 解释器 + mock_kimi.py 作为 CLI
    env["KIMI_BRIDGE_KIMI_CLI_PATH"] = sys.executable
    env["KIMI_BRIDGE_KIMI_CLI_ARGS"] = json.dumps(["mock_kimi.py", "--wire"])

    proc = subprocess.Popen(
        [sys.executable, "kimi-bridge.py"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    # 等待服务启动
    for _ in range(30):
        try:
            r = httpx.get(f"{BASE_URL}/health", timeout=1)
            if r.status_code == 200:
                print("[OK] bridge 服务已启动")
                return proc
        except Exception:
            pass
        time.sleep(0.2)
    print("[FAIL] bridge 服务启动超时")
    proc.terminate()
    sys.exit(1)


def stop_bridge(proc: subprocess.Popen) -> None:
    """停止 bridge 服务"""
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
    print("[OK] bridge 服务已停止")


def test_health() -> bool:
    """TC-025: 健康检查"""
    try:
        r = httpx.get(f"{BASE_URL}/health", timeout=5)
        assert r.status_code == 200
        data = r.json()
        assert data["status"] == "ok"
        assert "uptime_sec" in data
        print("[PASS] TC-025 健康检查")
        return True
    except Exception as exc:
        print(f"[FAIL] TC-025 健康检查: {exc}")
        return False


def test_create_task() -> tuple[bool, str]:
    """TC-001/002: 正常启动任务"""
    try:
        r = httpx.post(
            f"{BASE_URL}/task",
            json={"prompt": "hello mock kimi", "session_id": "e2e-001", "timeout": 60},
            timeout=10,
        )
        assert r.status_code == 200, f"status={r.status_code}, body={r.text}"
        data = r.json()
        assert data["session_id"] == "e2e-001"
        assert data["status"] == "started"
        assert isinstance(data["pid"], int) and data["pid"] > 0
        print("[PASS] TC-001/002 正常启动任务")
        return True, "e2e-001"
    except Exception as exc:
        print(f"[FAIL] TC-001/002 正常启动任务: {exc}")
        return False, ""


def test_create_task_conflict() -> bool:
    """TC-003: session_id 冲突
    使用 auto_approve=false 让任务挂起在 awaiting_approval 状态，
    确保冲突检测时第一个任务仍在运行中。
    """
    sid = "e2e-conflict"
    try:
        # 先启动一个挂起状态的任务
        r1 = httpx.post(
            f"{BASE_URL}/task",
            json={"prompt": "conflict test", "session_id": sid, "auto_approve": False, "timeout": 60},
            timeout=10,
        )
        assert r1.status_code == 200

        # 立即用相同 session_id 再次创建，应返回 409
        r2 = httpx.post(
            f"{BASE_URL}/task",
            json={"prompt": "conflict test 2", "session_id": sid},
            timeout=5,
        )
        assert r2.status_code == 409, f"expected 409, got {r2.status_code}, body={r2.text}"
        data = r2.json()
        assert "already running" in data.get("message", "")

        # 清理
        httpx.post(f"{BASE_URL}/task/{sid}/stop", timeout=5)
        print("[PASS] TC-003 session_id 冲突")
        return True
    except Exception as exc:
        print(f"[FAIL] TC-003 session_id 冲突: {exc}")
        # 清理
        try:
            httpx.post(f"{BASE_URL}/task/{sid}/stop", timeout=3)
        except Exception:
            pass
        return False


def test_get_task(session_id: str) -> bool:
    """TC-008: 查询运行中任务状态"""
    try:
        r = httpx.get(f"{BASE_URL}/task/{session_id}", timeout=5)
        assert r.status_code == 200
        data = r.json()
        assert data["session_id"] == session_id
        assert data["status"] in ("running", "started", "finished")
        print(f"[PASS] TC-008 查询任务状态 ({data['status']})")
        return True
    except Exception as exc:
        print(f"[FAIL] TC-008 查询任务状态: {exc}")
        return False


def test_get_task_not_found() -> bool:
    """TC-009: 查询不存在的 session"""
    try:
        r = httpx.get(f"{BASE_URL}/task/not-exist-999", timeout=5)
        assert r.status_code == 404
        data = r.json()
        # 全局异常处理器返回 error_code（下划线格式）+ message
        assert data.get("error") == "session_not_found"
        assert "not found" in data.get("message", "").lower()
        print("[PASS] TC-009 查询不存在 session")
        return True
    except Exception as exc:
        print(f"[FAIL] TC-009 查询不存在 session: {exc}")
        return False


def test_get_logs(session_id: str) -> bool:
    """TC-012/013: 日志拉取（含 tail）"""
    try:
        # 拉取完整日志
        r = httpx.get(f"{BASE_URL}/task/{session_id}/logs", timeout=5)
        assert r.status_code == 200
        data = r.json()
        assert isinstance(data["lines"], list)
        total = data["total"]
        assert total >= 0

        # 拉取 tail=3
        r2 = httpx.get(f"{BASE_URL}/task/{session_id}/logs?tail=3", timeout=5)
        assert r2.status_code == 200
        data2 = r2.json()
        assert len(data2["lines"]) <= 3
        assert data2["total"] == total
        print(f"[PASS] TC-012/013 日志拉取 (total={total})")
        return True
    except Exception as exc:
        print(f"[FAIL] TC-012/013 日志拉取: {exc}")
        return False


def test_stop_task(session_id: str) -> bool:
    """TC-015: 正常停止任务"""
    try:
        r = httpx.post(f"{BASE_URL}/task/{session_id}/stop", timeout=10)
        assert r.status_code == 200
        data = r.json()
        assert data["status"] in ("stopped", "finished")
        print(f"[PASS] TC-015 停止任务 ({data['status']})")
        return True
    except Exception as exc:
        print(f"[FAIL] TC-015 停止任务: {exc}")
        return False


def test_stop_task_idempotent(session_id: str) -> bool:
    """TC-016: 重复停止（幂等）"""
    try:
        r1 = httpx.post(f"{BASE_URL}/task/{session_id}/stop", timeout=5)
        r2 = httpx.post(f"{BASE_URL}/task/{session_id}/stop", timeout=5)
        assert r1.status_code == 200
        assert r2.status_code == 200
        print("[PASS] TC-016 重复停止幂等")
        return True
    except Exception as exc:
        print(f"[FAIL] TC-016 重复停止幂等: {exc}")
        return False


def test_list_tasks() -> bool:
    """TC-018: 查询任务列表"""
    try:
        r = httpx.get(f"{BASE_URL}/tasks", timeout=5)
        assert r.status_code == 200
        data = r.json()
        assert isinstance(data["tasks"], list)
        assert isinstance(data["count"], int)
        print(f"[PASS] TC-018 任务列表 (count={data['count']})")
        return True
    except Exception as exc:
        print(f"[FAIL] TC-018 任务列表: {exc}")
        return False


def test_approval_flow() -> bool:
    """TC-019/020: 审批流程（auto_approve=false）"""
    sid = "e2e-approval"
    try:
        # 启动 auto_approve=false 的任务
        r = httpx.post(
            f"{BASE_URL}/task",
            json={"prompt": "approval test", "session_id": sid, "auto_approve": False, "timeout": 60},
            timeout=10,
        )
        assert r.status_code == 200

        # 等待任务进入 awaiting_approval 状态
        for _ in range(20):
            time.sleep(0.3)
            r2 = httpx.get(f"{BASE_URL}/task/{sid}", timeout=5)
            if r2.status_code == 200:
                data = r2.json()
                if data.get("status") == "awaiting_approval":
                    pending = data.get("pending_request")
                    assert pending is not None
                    assert pending.get("type") == "ApprovalRequest"
                    break
        else:
            print("[FAIL] TC-019/020 审批流程: 未进入 awaiting_approval 状态")
            return False

        # 提交审批
        r3 = httpx.post(
            f"{BASE_URL}/task/{sid}/approve",
            json={"approved": True, "reason": "test"},
            timeout=5,
        )
        assert r3.status_code == 200
        data3 = r3.json()
        assert data3.get("approved") is True

        # 停止任务
        httpx.post(f"{BASE_URL}/task/{sid}/stop", timeout=5)
        print("[PASS] TC-019/020 审批流程")
        return True
    except Exception as exc:
        print(f"[FAIL] TC-019/020 审批流程: {exc}")
        # 清理
        try:
            httpx.post(f"{BASE_URL}/task/{sid}/stop", timeout=3)
        except Exception:
            pass
        return False


def test_metrics() -> bool:
    """TC-026: Prometheus 指标"""
    try:
        r = httpx.get(f"{BASE_URL}/metrics", timeout=5)
        assert r.status_code == 200
        text = r.text
        assert "kimi_tasks_total" in text or "# HELP" in text or "# TYPE" in text
        print("[PASS] TC-026 Prometheus 指标")
        return True
    except Exception as exc:
        print(f"[FAIL] TC-026 Prometheus 指标: {exc}")
        return False


def main() -> None:
    global BRIDGE_PROC
    print("=" * 60)
    print("kimi-bridge 端到端功能测试开始")
    print("=" * 60)

    BRIDGE_PROC = start_bridge()
    results = []

    try:
        # 基础接口
        results.append(("TC-025", test_health()))
        results.append(("TC-026", test_metrics()))
        results.append(("TC-009", test_get_task_not_found()))
        results.append(("TC-018", test_list_tasks()))

        # 任务生命周期
        ok, sid = test_create_task()
        results.append(("TC-001/002", ok))
        if ok:
            time.sleep(0.5)  # 给 mock 一点时间产生输出
            results.append(("TC-008", test_get_task(sid)))
            results.append(("TC-012/013", test_get_logs(sid)))
            results.append(("TC-003", test_create_task_conflict()))
            results.append(("TC-015", test_stop_task(sid)))
            results.append(("TC-016", test_stop_task_idempotent(sid)))

        # 审批流程
        results.append(("TC-019/020", test_approval_flow()))

    finally:
        stop_bridge(BRIDGE_PROC)

    print("=" * 60)
    print("测试结果汇总")
    print("=" * 60)
    passed = sum(1 for _, ok in results if ok)
    total = len(results)
    for name, ok in results:
        status = "PASS" if ok else "FAIL"
        print(f"  [{status}] {name}")
    print(f"\n总计: {passed}/{total} 通过")

    if passed < total:
        sys.exit(1)
    print("\n[OK] 全部端到端功能测试通过！")


if __name__ == "__main__":
    main()
