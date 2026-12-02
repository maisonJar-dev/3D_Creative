from __future__ import annotations

import os
import shutil
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseModel):
    projects_dir: Path
    blender_bin: str
    blender_scripts: Path
    ffmpeg_bin: str
    ffprobe_bin: str
    whisper_model: str
    whisper_device: str
    whisper_compute_type: str
    claude_model: str
    claude_effort: str
    web_dist: Path
    fps: int = 30
    final_width: int = 1920
    final_height: int = 1080
    long_render_minutes: float = 10.0
    agent_cmd: str = "claude"


def load_dotenv(path: Path = REPO_ROOT / ".env") -> None:
    """Minimal .env support (KEY=value lines); real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def find_blender() -> str:
    """BLENDER_BIN, else `blender` on PATH, else the newest unpacked tarball in common spots."""
    if explicit := os.environ.get("BLENDER_BIN"):
        return explicit
    if on_path := shutil.which("blender"):
        return on_path
    home = Path.home()
    candidates = [
        p / "blender"
        for root in (home / "Applications", home / "apps", home / "opt", Path("/opt"), home)
        if root.is_dir()
        for p in root.glob("blender-*")
        if p.is_dir()
    ]
    candidates += [
        Path("/snap/bin/blender"),
        Path("/var/lib/flatpak/exports/bin/org.blender.Blender"),
    ]
    found = [c for c in candidates if c.is_file() and os.access(c, os.X_OK)]
    return str(max(found, key=lambda c: c.parent.name)) if found else "blender"


@lru_cache
def get_settings() -> Settings:
    load_dotenv()
    env = os.environ.get
    return Settings(
        projects_dir=Path(env("STUDIO_PROJECTS_DIR", str(REPO_ROOT / "projects"))),
        blender_bin=find_blender(),
        blender_scripts=REPO_ROOT / "blender",
        ffmpeg_bin=env("FFMPEG_BIN", "ffmpeg"),
        ffprobe_bin=env("FFPROBE_BIN", "ffprobe"),
        whisper_model=env("WHISPER_MODEL", "small"),
        whisper_device=env("WHISPER_DEVICE", "cpu"),
        whisper_compute_type=env("WHISPER_COMPUTE_TYPE", "int8"),
        claude_model=env("CLAUDE_MODEL", "claude-opus-5-5"),
        claude_effort=env("CLAUDE_EFFORT", "high"),
        web_dist=REPO_ROOT / "web" / "dist",
        agent_cmd=env("STUDIO_AGENT", "claude"),
    )
