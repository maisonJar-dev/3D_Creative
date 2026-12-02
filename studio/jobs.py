"""Long-running work (transcription, renders) as jobs: one at a time per project, with progress
and live frames published on the event bus."""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal, TypeVar

from studio.events import EventBus

T = TypeVar("T")
Status = Literal["running", "done", "error", "cancelled"]


class JobBusy(RuntimeError):
    pass


@dataclass
class Job:
    project: str
    kind: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    status: Status = "running"
    progress: float = 0.0
    message: str = ""
    error: str = ""
    started: float = field(default_factory=time.time)
    finished: float | None = None
    log: list[str] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d["log"] = self.log[-30:]
        return d


class BusReporter:
    """Reporter that publishes to the event bus, throttled so the UI isn't flooded."""

    def __init__(self, bus: EventBus, job: Job, projects_root: Path) -> None:
        self.bus, self.job, self.root = bus, job, projects_root
        self._last_progress = 0.0
        self._last_frame = 0.0

    def _publish(self) -> None:
        self.bus.publish(self.job.project, {"type": "job", "job": self.job.public()})

    def progress(self, fraction: float, message: str) -> None:
        self.job.progress, self.job.message = max(0.0, min(fraction, 1.0)), message
        now = time.monotonic()
        if now - self._last_progress > 0.25 or fraction >= 1.0:
            self._last_progress = now
            self._publish()

    def frame(self, path: Path) -> None:
        now = time.monotonic()
        if now - self._last_frame < 0.4:
            return
        self._last_frame = now
        try:
            rel = path.resolve().relative_to(self.root.resolve() / self.job.project)
        except ValueError:
            return
        self.bus.publish(
            self.job.project,
            {
                "type": "frame",
                "url": f"/files/{self.job.project}/{rel.as_posix()}?t={int(now * 1000)}",
            },
        )

    def log(self, line: str) -> None:
        self.job.log.append(line)
        self.bus.publish(self.job.project, {"type": "log", "line": line})


class JobManager:
    def __init__(self, bus: EventBus, projects_root: Path) -> None:
        self.bus = bus
        self.root = projects_root
        self._jobs: dict[str, Job] = {}
        self._tasks: dict[str, asyncio.Task[Any]] = {}

    def current(self, project: str) -> Job | None:
        return self._jobs.get(project)

    def busy(self, project: str) -> bool:
        job = self._jobs.get(project)
        return job is not None and job.status == "running"

    def _claim(self, project: str, kind: str) -> Job:
        """Register the job synchronously, so two requests can never both start one."""
        if self.busy(project):
            raise JobBusy(f"A {self._jobs[project].kind} job is already running.")
        job = Job(project=project, kind=kind)
        self._jobs[project] = job
        return job

    async def _execute(self, job: Job, fn: Callable[[BusReporter], Awaitable[T]]) -> T:
        reporter = BusReporter(self.bus, job, self.root)
        reporter._publish()
        try:
            result = await fn(reporter)
            job.status, job.progress = "done", 1.0
            return result
        except asyncio.CancelledError:
            job.status, job.message = "cancelled", "Cancelled"
            raise
        except Exception as exc:
            job.status, job.error = "error", str(exc)
            raise
        finally:
            job.finished = time.time()
            self._tasks.pop(job.project, None)
            reporter._publish()
            self.bus.publish(job.project, {"type": "status_changed"})

    async def run(self, project: str, kind: str, fn: Callable[[BusReporter], Awaitable[T]]) -> T:
        """Run a job and wait for its result (agent tools that need the outcome)."""
        job = self._claim(project, kind)
        task = asyncio.current_task()
        if task is not None:
            self._tasks[project] = task
        return await self._execute(job, fn)

    def start(self, project: str, kind: str, fn: Callable[[BusReporter], Awaitable[Any]]) -> Job:
        """Run a job in the background (renders nobody needs to wait on in chat)."""
        job = self._claim(project, kind)

        async def quiet() -> None:
            with contextlib.suppress(asyncio.CancelledError, Exception):  # recorded on the job
                await self._execute(job, fn)

        self._tasks[project] = asyncio.create_task(quiet())
        return job

    def cancel(self, project: str) -> bool:
        task = self._tasks.get(project)
        if task is None or task.done():
            return False
        task.cancel()
        return True
