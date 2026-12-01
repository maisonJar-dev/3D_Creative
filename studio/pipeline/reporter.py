from __future__ import annotations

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
