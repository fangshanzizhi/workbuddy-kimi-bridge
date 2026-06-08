import asyncio
import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Optional

from bridge_api.models.schemas import TaskInfo, TaskStatus

logger = logging.getLogger(__name__)


class SessionStore:
    def __init__(self, persist_path: Optional[Path] = None):
        self._data: dict[str, TaskInfo] = {}
        self._lock = asyncio.Lock()
        self._persist_path = persist_path

    async def create(self, task: TaskInfo) -> TaskInfo:
        async with self._lock:
            self._data[task.session_id] = task
            return task

    async def get(self, session_id: str) -> TaskInfo:
        async with self._lock:
            task = self._data.get(session_id)
            if task is None:
                raise KeyError(f"session {session_id} not found")
            return task

    async def update(self, session_id: str, **kwargs) -> TaskInfo:
        async with self._lock:
            task = self._data.get(session_id)
            if task is None:
                raise KeyError(f"session {session_id} not found")
            for key, value in kwargs.items():
                if hasattr(task, key):
                    setattr(task, key, value)
                else:
                    logger.warning("update unknown field %s for session %s", key, session_id)
            return task

    async def append_output(self, session_id: str, text: str) -> None:
        async with self._lock:
            task = self._data.get(session_id)
            if task is None:
                return
            task.output_buffer += text

    async def list_all(self) -> list[TaskInfo]:
        async with self._lock:
            return list(self._data.values())

    async def count_active(self) -> int:
        async with self._lock:
            return sum(
                1
                for t in self._data.values()
                if t.status
                in (TaskStatus.STARTED, TaskStatus.RUNNING, TaskStatus.AWAITING_APPROVAL)
            )

    async def persist(self) -> None:
        if self._persist_path is None:
            return
        async with self._lock:
            payload = {
                "version": "2.0",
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
            logger.error("persist failed: %s", exc)
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass

    async def load(self) -> None:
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
                        known_fields = set(TaskInfo.model_fields.keys())
                        filtered = {k: v for k, v in item.items() if k in known_fields}
                        try:
                            task = TaskInfo(**filtered)
                        except Exception as exc2:
                            logger.warning("skip corrupted session: %s", exc2)
                            continue
                    self._data[task.session_id] = task
        except Exception as exc:
            logger.error("load failed: %s", exc)
