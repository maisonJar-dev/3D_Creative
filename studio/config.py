from __future__ import annotations

import os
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


@lru_cache
def get_settings() -> Settings:
    env = os.environ.get
    return Settings(
        projects_dir=Path(env("STUDIO_PROJECTS_DIR", str(REPO_ROOT / "projects"))),
        blender_bin=env("BLENDER_BIN", "blender"),
        blender_scripts=REPO_ROOT / "blender",
        ffmpeg_bin=env("FFMPEG_BIN", "ffmpeg"),
        ffprobe_bin=env("FFPROBE_BIN", "ffprobe"),
        whisper_model=env("WHISPER_MODEL", "small"),
        whisper_device=env("WHISPER_DEVICE", "cpu"),
        whisper_compute_type=env("WHISPER_COMPUTE_TYPE", "int8"),
        claude_model=env("CLAUDE_MODEL", "claude-opus-5-5"),
        claude_effort=env("CLAUDE_EFFORT", "high"),
        web_dist=REPO_ROOT / "web" / "dist",
    )
