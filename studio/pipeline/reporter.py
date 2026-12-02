from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Protocol


class Reporter(Protocol):
    """Where long-running steps send progress. The UI, CLI and tests each plug in their own."""

    def progress(self, fraction: float, message: str) -> None: ...
    def frame(self, path: Path) -> None: ...
    def log(self, line: str) -> None: ...


class NullReporter:
    def progress(self, fraction: float, message: str) -> None:
        pass

    def frame(self, path: Path) -> None:
        pass

    def log(self, line: str) -> None:
        pass


class PrintReporter:
    def progress(self, fraction: float, message: str) -> None:
        print(f"[{fraction:5.0%}] {message}", flush=True)

    def frame(self, path: Path) -> None:
        pass

    def log(self, line: str) -> None:
        print(f"    {line}", flush=True)


class FileReporter(PrintReporter):
    """Prints like PrintReporter and mirrors progress to a JSON file the web UI polls, so work
    started from a terminal (by you or an agent) shows up live in the browser."""

    def __init__(self, path: Path, label: str) -> None:
        self.path, self.label = path, label
        self.state: dict[str, object] = {
            "label": label,
            "active": True,
            "progress": 0.0,
            "message": "",
            "frame": None,
        }
        self._last = 0.0
        self._write(force=True)

    def _write(self, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._last < 0.4:
            return
        self._last = now
        self.state["t"] = now
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state))
        tmp.replace(self.path)

    def progress(self, fraction: float, message: str) -> None:
        super().progress(fraction, message)
        self.state.update(progress=fraction, message=message)
        self._write()

    def frame(self, path: Path) -> None:
        self.state["frame"] = str(path)
        self._write()

    def finish(self, error: str | None = None) -> None:
        self.state.update(active=False, error=error)
        if not error:
            self.state["progress"] = 1.0
        self._write(force=True)
