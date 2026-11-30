"""Single-worker, durable registry for console jobs; no I/O at import time."""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import stat
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

TERMINAL = {"submitted", "done", "failed", "cancelled", "interrupted"}


class JobStoreError(RuntimeError):
    pass


class JobRegistry:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] | None = None

    def _load(self) -> dict[str, dict]:
        if self._jobs is not None:
            return self._jobs
        try:
            st = self.path.lstat()
            if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > 1024 * 1024
                    or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError("Unsafe job file")
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or len(data) > 100:
                raise ValueError("Unexpected job registry")
            for key, item in data.items():
                if (not isinstance(item, dict) or item.get("id") != key
                        or item.get("status") not in TERMINAL | {"running"}
                        or type(item.get("created_at")) not in (int, float)):
                    raise ValueError("Invalid job record")
        except FileNotFoundError:
            data = {}
        except (OSError, TypeError, ValueError, RecursionError) as exc:
            raise JobStoreError("Cannot read the job registry; original retained") from exc
        self._jobs = data
        return data

    def _commit(self, jobs: dict[str, dict]) -> None:
        tmp = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            st = self.path.parent.lstat()
            if not stat.S_ISDIR(st.st_mode) or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise OSError("Unsafe job directory")
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".vl-jobs-")
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(jobs, out, ensure_ascii=False, allow_nan=False)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, self.path)
        except (OSError, ValueError) as exc:
            raise JobStoreError("Cannot persist the job registry") from exc
        finally:
            if tmp:
                try:
                    Path(tmp).unlink(missing_ok=True)
                except OSError:
                    pass
        self._jobs = jobs

    def recover(self) -> None:
        with self._lock:
            jobs = self._load()
            if any(j["status"] == "running" for j in jobs.values()):
                self._commit({k: dict(j, status="interrupted", updated_at=time.time(), detail="进程重启；请核对上游状态")
                              if j["status"] == "running" else j for k, j in jobs.items()})

    def create(self, title: str, detail: str = "") -> str:
        job_id = "job_" + secrets.token_hex(12)
        now = time.time()
        with self._lock:
            jobs = dict(self._load())
            if len(jobs) >= 100:
                finished = [k for k, j in jobs.items() if j["status"] in TERMINAL]
                if not finished:
                    raise JobStoreError("Too many active jobs")
                del jobs[min(finished, key=lambda k: jobs[k]["created_at"])]
            jobs[job_id] = {"id": job_id, "title": title[:120], "status": "running", "progress": 0,
                            "detail": detail[:300], "created_at": now, "updated_at": now}
            self._commit(jobs)
        return job_id

    def update(self, job_id: str, *, status: str, progress: int = 0, detail: str = "") -> None:
        if status not in TERMINAL or type(progress) is not int or not 0 <= progress <= 100:
            raise ValueError("Unexpected terminal job status")
        with self._lock:
            jobs = dict(self._load())
            job = jobs.get(job_id)
            if not job or job["status"] != "running":
                raise JobStoreError("Job is not active")
            jobs[job_id] = dict(job, status=status, progress=progress, detail=detail[:300], updated_at=time.time())
            try:
                self._commit(jobs)
            except JobStoreError:
                # Report the failure to the caller. Do not leave a phantom running entry in this process;
                # recovery on the next startup also marks the old on-disk running entry interrupted.
                self._jobs = {**jobs, job_id: dict(jobs[job_id], status="interrupted", progress=0,
                                                 detail="终态未能写入；请核对上游状态")}
                raise

    @contextmanager
    def track(self, title: str):
        job_id = self.create(title)
        result = {"status": "failed", "detail": "任务未完成；请核对上游状态"}

        def finish(status: str, detail: str) -> None:
            result.update(status=status, detail=detail)

        try:
            yield finish
        except asyncio.CancelledError:
            finish("cancelled", "请求已取消；若已发出，请核对上游状态")
            raise
        finally:
            self.update(job_id, progress=100 if result["status"] in {"done", "submitted"} else 0, **result)

    def list(self, limit: int = 30) -> list:
        with self._lock:
            items = sorted(self._load().values(), key=lambda j: j["created_at"], reverse=True)
            return [dict(j) for j in items[:max(1, min(limit, 100))]]
