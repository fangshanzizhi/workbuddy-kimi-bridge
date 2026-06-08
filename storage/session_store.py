# storage/session_store.py
# 会话存储：内存字典 + 可选 JSON 文件持久化，asyncio.Lock 保护并发读写

import asyncio
import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Optional

from models import TaskInfo, TaskStatus
from common.exceptions import SessionNotFoundError, SessionConflictError

logger = logging.getLogger(__name__)


class SessionStore:
    """
    线程安全（协程安全）的会话存储。
    内部使用字典 + asyncio.Lock 实现。
    """

    def __init__(self, persist_path: Optional[Path] = None):
        self._data: dict[str, TaskInfo] = {}
        self._lock = asyncio.Lock()
        self._persist_path = persist_path

    async def create(self, task: TaskInfo) -> TaskInfo:
        """
        插入新 session；若已存在且运行中，抛 SessionConflictError。
        """
        async with self._lock:
            existing = self._data.get(task.session_id)
            if existing and existing.status in (
                TaskStatus.STARTED,
                TaskStatus.RUNNING,
                TaskStatus.AWAITING_APPROVAL,
            ):
                raise SessionConflictError(
                    f"session {task.session_id} already running"
                )
            self._data[task.session_id] = task
            return task

    async def get(self, session_id: str) -> TaskInfo:
        """
        查询 session；不存在抛 SessionNotFoundError。
        """
        async with self._lock:
            task = self._data.get(session_id)
            if task is None:
                raise SessionNotFoundError(f"session {session_id} not found")
            return task

    async def update(self, session_id: str, **kwargs) -> TaskInfo:
        """
        局部更新字段；不存在抛 SessionNotFoundError。
        """
        async with self._lock:
            task = self._data.get(session_id)
            if task is None:
                raise SessionNotFoundError(f"session {session_id} not found")
            for key, value in kwargs.items():
                if hasattr(task, key):
                    setattr(task, key, value)
                else:
                    logger.warning(f"update unknown field {key} for session {session_id}")
            return task

    async def delete(self, session_id: str) -> None:
        """
        删除 session（仅用于僵尸清理后释放）。
        """
        async with self._lock:
            self._data.pop(session_id, None)

    async def list_all(self) -> list[TaskInfo]:
        """
        返回全部快照。
        """
        async with self._lock:
            return list(self._data.values())

    async def count_active(self) -> int:
        """
        统计活跃任务数（started / running / awaiting_approval）。
        """
        async with self._lock:
            return sum(
                1
                for t in self._data.values()
                if t.status
                in (TaskStatus.STARTED, TaskStatus.RUNNING, TaskStatus.AWAITING_APPROVAL)
            )

    async def persist(self) -> None:
        """
        将全部数据写 JSON 文件（使用临时文件 + 原子重命名）。
        """
        if self._persist_path is None:
            return
        async with self._lock:
            payload = {
                "version": "1.0",
                "saved_at": time.time(),
                "sessions": [t.model_dump(mode="json") for t in self._data.values()],
            }
            data = json.dumps(payload, ensure_ascii=False, indent=2)
        tmp_path: Optional[str] = None
        try:
            self._persist_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self._persist_path.parent,
                prefix=self._persist_path.name + ".tmp",
                delete=False,
            ) as f:
                f.write(data)
                tmp_path = f.name
            os.replace(tmp_path, self._persist_path)
        except Exception as exc:
            logger.error(f"persist failed: {exc}")
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass

    async def load(self) -> None:
        """
        从 JSON 文件恢复。
        """
        if self._persist_path is None or not self._persist_path.exists():
            return
        try:
            with open(self._persist_path, "r", encoding="utf-8") as f:
                payload = json.load(f)
            sessions = payload.get("sessions", [])
            async with self._lock:
                for item in sessions:
                    try:
                        task = TaskInfo(**item)
                    except Exception:
                        # 容错：过滤未知字段后重试
                        known_fields = set(TaskInfo.model_fields.keys())
                        filtered = {k: v for k, v in item.items() if k in known_fields}
                        try:
                            task = TaskInfo(**filtered)
                        except Exception as exc2:
                            logger.warning(f"skip corrupted session: {exc2}")
                            continue
                    self._data[task.session_id] = task
        except Exception as exc:
            logger.error(f"load failed: {exc}")
