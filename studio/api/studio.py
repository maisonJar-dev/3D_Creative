"""Composition root: builds every service once and hands them to the routes.

This is the only place that picks concrete classes (Whisper, Blender, ffmpeg, Claude). Tests and
the CLI build their own Studio with different parts, without touching any other module.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field

import anthropic

from studio.agent.session import AgentSession, AnthropicModel, ModelClient
from studio.agent.tools import ToolContext, ToolRegistry, build_registry
from studio.api.terminal import TerminalManager
from studio.config import REPO_ROOT, Settings
from studio.events import EventBus
from studio.jobs import JobManager
from studio.pipeline.blender import BlenderRunner
from studio.pipeline.media import Media
from studio.pipeline.service import Pipeline
from studio.pipeline.transcribe import FasterWhisperTranscriber
from studio.projects import ProjectStore


@dataclass
class Studio:
    settings: Settings
    store: ProjectStore
    bus: EventBus
    jobs: JobManager
    pipeline: Pipeline
    registry: ToolRegistry
    model: ModelClient | None
    sessions: dict[str, AgentSession] = field(default_factory=dict)
    terminals: TerminalManager | None = None

    def __post_init__(self) -> None:
        if self.terminals is None:
            self.terminals = TerminalManager(REPO_ROOT, self.settings.agent_cmd)

    def session(self, name: str) -> AgentSession:
        if name not in self.sessions:
            ctx = ToolContext(self.store.get(name), self.pipeline, self.jobs, self.settings)
            self.sessions[name] = AgentSession(ctx, self.registry, self.bus, self.model)
        return self.sessions[name]

    def health(self) -> dict[str, object]:
        try:
            blender = self.pipeline.blender.version()
        except OSError as exc:
            blender = f"not found ({exc.__class__.__name__}); set BLENDER_BIN"
        return {
            "blender": blender,
            "blender_ok": blender.startswith("Blender"),
            "ffmpeg_ok": shutil.which(self.settings.ffmpeg_bin) is not None,
            "claude_ok": self.model is not None,
            "model": self.settings.claude_model,
            "agent": self.settings.agent_cmd,
            "agent_ok": bool(self.settings.agent_cmd)
            and shutil.which(self.settings.agent_cmd.split()[0]) is not None,
        }


def build_studio(settings: Settings) -> Studio:
    bus = EventBus()
    pipeline = Pipeline(
        settings,
        FasterWhisperTranscriber(
            settings.whisper_model, settings.whisper_device, settings.whisper_compute_type
        ),
        BlenderRunner(settings.blender_bin, settings.blender_scripts),
        Media(settings.ffmpeg_bin, settings.ffprobe_bin),
    )
    model = None
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        model = AnthropicModel(
            anthropic.AsyncAnthropic(), settings.claude_model, settings.claude_effort
        )
    return Studio(
        settings,
        ProjectStore(settings.projects_dir),
        bus,
        JobManager(bus, settings.projects_dir),
        pipeline,
        build_registry(),
        model,
    )
