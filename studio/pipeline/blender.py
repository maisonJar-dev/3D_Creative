"""Runs Blender headless. Scripts talk back with lines of the form `@@STUDIO {json}`."""

from __future__ import annotations

import asyncio
import json
import subprocess
from collections import deque
from collections.abc import Callable
from pathlib import Path

PREFIX = "@@STUDIO "

Event = dict[str, object]


class BlenderError(RuntimeError):
    pass


class BlenderRunner:
    def __init__(self, blender_bin: str, scripts_dir: Path) -> None:
        self.bin = blender_bin
        self.scripts = scripts_dir

    def version(self) -> str:
        out = subprocess.run([self.bin, "--version"], capture_output=True, text=True, timeout=60)
        return out.stdout.splitlines()[0] if out.stdout else "unknown"

    async def run(
        self,
        script: str,
        args: list[str],
        *,
        blend: Path | None = None,
        on_event: Callable[[Event], None] | None = None,
    ) -> list[Event]:
        cmd = [self.bin, "-b", "--factory-startup"]
        if blend:
            cmd.append(str(blend))
        cmd += ["--python-exit-code", "1", "-P", str(self.scripts / script), "--", *args]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
        events: list[Event] = []
        tail: deque[str] = deque(maxlen=40)
        try:
            assert proc.stdout is not None
            async for raw in proc.stdout:
                line = raw.decode(errors="replace").rstrip()
                if line.startswith(PREFIX):
                    event = json.loads(line[len(PREFIX) :])
                    events.append(event)
                    if on_event:
                        on_event(event)
                elif line:
                    tail.append(line)
            code = await proc.wait()
        except asyncio.CancelledError:
            proc.kill()
            await proc.wait()
            raise
        if code != 0:
            raise BlenderError(f"Blender exited with {code} running {script}:\n" + "\n".join(tail))
        return events
