"""A real terminal per project, streamed to the browser (xterm.js) over a WebSocket.

The shell runs in a pseudo-terminal (PTY), so full-screen programs like `claude` work exactly as
in a normal terminal, on the user's own login. It outlives page reloads: output is kept in a
scrollback buffer and replayed to whoever connects next.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import os
import pty
import shutil
import signal
import struct
import subprocess
import termios
from collections.abc import Callable
from pathlib import Path

SCROLLBACK = 256 * 1024


def _make_controlling_tty() -> None:  # runs in the child, after setsid()
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


class Terminal:
    def __init__(self, argv: list[str], cwd: Path, env: dict[str, str], startup: str = "") -> None:
        self.master, slave = pty.openpty()
        self.proc = subprocess.Popen(
            argv,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            cwd=cwd,
            env=env,
            start_new_session=True,
            preexec_fn=_make_controlling_tty,
            close_fds=True,
        )
        os.close(slave)
        self.buffer = bytearray()
        self.listeners: set[Callable[[bytes], None]] = set()
        asyncio.get_running_loop().add_reader(self.master, self._readable)
        if startup:
            self.write(startup.encode())

    @property
    def alive(self) -> bool:
        return self.proc.poll() is None

    def _readable(self) -> None:
        try:
            data = os.read(self.master, 65536)
        except OSError:  # EIO: the shell exited
            data = b""
        if not data:
            asyncio.get_running_loop().remove_reader(self.master)
            data = b"\r\n\x1b[2m[terminal closed; reload the page for a new one]\x1b[0m\r\n"
            self.proc.poll()
        self.buffer += data
        del self.buffer[:-SCROLLBACK]
        for send in list(self.listeners):
            send(data)

    def write(self, data: bytes) -> None:
        if self.alive:
            os.write(self.master, data)

    def resize(self, cols: int, rows: int) -> None:
        if self.alive and 0 < cols < 1000 and 0 < rows < 1000:
            fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def close(self) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(self.proc.pid, signal.SIGHUP)
        with contextlib.suppress(ValueError, OSError):
            asyncio.get_running_loop().remove_reader(self.master)
        with contextlib.suppress(OSError):
            os.close(self.master)


class TerminalManager:
    """One live terminal per project, started on first use."""

    def __init__(self, repo_root: Path, agent_cmd: str) -> None:
        self.repo_root, self.agent_cmd = repo_root, agent_cmd
        self.terminals: dict[str, Terminal] = {}

    def get(self, project: str) -> Terminal:
        term = self.terminals.get(project)
        if term is None or not term.alive:
            if term:
                term.close()
            term = self.terminals[project] = self._start(project)
        return term

    def restart(self, project: str) -> Terminal:
        if term := self.terminals.pop(project, None):
            term.close()
        return self.get(project)

    def _start(self, project: str) -> Terminal:
        shell = os.environ.get("SHELL") or shutil.which("bash") or "/bin/sh"
        venv_bin = str(self.repo_root / ".venv" / "bin")
        # Drop markers of any agent session that started this server, so the terminal's agent
        # is a normal top-level session (e.g. Claude Code would otherwise act as a sub-agent).
        inherited = {
            k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_CODE_", "CLAUDECODE"))
        }
        env = {
            **inherited,
            "TERM": "xterm-256color",
            "COLORTERM": "truecolor",
            "STUDIO_PROJECT": project,
            "PATH": f"{venv_bin}{os.pathsep}{os.environ.get('PATH', '')}",
        }
        agent = self.agent_cmd.split()[0] if self.agent_cmd else ""
        startup = f"{self.agent_cmd}\n" if agent and shutil.which(agent, path=env["PATH"]) else ""
        return Terminal([shell], self.repo_root, env, startup)

    def close_all(self) -> None:
        for term in self.terminals.values():
            term.close()
        self.terminals.clear()
