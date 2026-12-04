"""后台任务执行器：线程池 + 落盘日志 + 状态回写。

安装/卸载是分钟级长任务，不能阻塞 HTTP 请求，故用线程池异步执行。
日志实时写文件，前端轮询增量读取。
"""
from __future__ import annotations

import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from ..core.config import settings
from ..core.database import SessionLocal
from ..models.task import Task


class TaskRunner:
    def __init__(self, max_workers: int = 2):
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="aipanel")
        self._lock = threading.Lock()

    def log_path(self, task_id: str) -> Path:
        settings.logs_dir.mkdir(parents=True, exist_ok=True)
        return settings.logs_dir / f"{task_id}.log"

    def submit(self, task_id: str, work: Callable[[Callable[[str], None]], dict]) -> None:
        self._pool.submit(self._execute, task_id, work)

    def _execute(self, task_id: str, work) -> None:
        path = self.log_path(task_id)
        db = SessionLocal()

        def log(msg: str) -> None:
            ts = datetime.now().strftime("%H:%M:%S")
            with self._lock, open(path, "a", encoding="utf-8") as f:
                f.write(f"[{ts}] {msg}\n")

        try:
            task = db.get(Task, task_id)
            if not task:
                return
            task.status = "running"
            task.message = "执行中"
            db.commit()

            log(f"任务开始：{task.action} {task.service_id} ({task.method})")
            result = work(log)

            task = db.get(Task, task_id)
            task.status = "success"
            task.progress = 100
            task.message = result.get("message", "完成") if isinstance(result, dict) else "完成"
            task.finished_at = datetime.now(timezone.utc)
            db.commit()
            log("任务完成")

        except Exception as e:  # 捕获全部，保证状态一定落库
            tb = traceback.format_exc()
            log(f"任务失败：{type(e).__name__}: {e}")
            log(tb)
            try:
                task = db.get(Task, task_id)
                if task:
                    task.status = "failed"
                    task.message = f"{type(e).__name__}: {str(e)[:400]}"
                    task.finished_at = datetime.now(timezone.utc)
                    db.commit()
            except Exception:
                pass
        finally:
            db.close()

    def read_log(self, task_id: str, offset: int = 0) -> dict:
        path = self.log_path(task_id)
        if not path.exists():
            return {"content": "", "offset": 0}
        size = path.stat().st_size
        if offset > size:
            offset = 0
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            f.seek(offset)
            content = f.read()
        return {"content": content, "offset": size}


runner = TaskRunner()
