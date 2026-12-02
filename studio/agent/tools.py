"""The director's tools. Each tool = a pydantic args model + an async handler.

Tools are thin adapters over Pipeline: validation and formatting live here, behaviour lives in
the pipeline. Add a tool by appending a Tool(...) to `build_registry`.
"""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from studio.config import Settings
from studio.jobs import JobBusy, JobManager
from studio.models import Shot, ShotList, Style, VideoMode
from studio.pipeline.blender import BlenderError
from studio.pipeline.media import MediaError
from studio.pipeline.service import Pipeline, PipelineError
from studio.projects import Project, ProjectError

log = logging.getLogger(__name__)
A = TypeVar("A", bound=BaseModel)
Content = str | list[dict[str, Any]]
USER_ERRORS = (PipelineError, ProjectError, JobBusy, BlenderError, MediaError)
MAX_IMAGES = 8


@dataclass
class ToolContext:
    project: Project
    pipeline: Pipeline
    jobs: JobManager
    settings: Settings


@dataclass(frozen=True)
class Tool(Generic[A]):
    name: str
    description: str
    args: type[A]
    handler: Callable[[ToolContext, A], Awaitable[Content]]

    def definition(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": inline_refs(self.args.model_json_schema()),
            "eager_input_streaming": True,
        }


def inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Replace $ref/$defs with the referenced schemas, so every tool schema is self-contained."""
    defs = schema.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(defs[node["$ref"].split("/")[-1]])
            return {k: walk(v) for k, v in node.items() if k != "discriminator"}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)


class ToolRegistry:
    def __init__(self, tools: list[Tool[Any]]) -> None:
        self._tools = {t.name: t for t in tools}

    def definitions(self) -> list[dict[str, Any]]:
        return [t.definition() for t in self._tools.values()]

    async def call(self, name: str, raw: Any, ctx: ToolContext) -> tuple[Content, bool]:
        """Returns (content, is_error). Never raises for model mistakes or user-fixable problems."""
        tool = self._tools.get(name)
        if tool is None:
            return f"Unknown tool {name!r}.", True
        try:
            args = tool.args.model_validate(raw if isinstance(raw, dict) else {})
        except ValidationError as exc:
            return f"Invalid input for {name}: {exc.errors(include_url=False)}", True
        try:
            return await tool.handler(ctx, args), False
        except USER_ERRORS as exc:
            return f"{type(exc).__name__}: {exc}", True
        except Exception as exc:  # a bug, not the model's fault: report it instead of dying
            log.exception("tool %s failed", name)
            return f"Internal error in {name}: {type(exc).__name__}: {exc}", True


# ------------------------------------------------------------------------------ args


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(Args):
    pass


class ImageArgs(Args):
    path: str = Field(description="Image path relative to the project, e.g. slides_data/x.png")


class StyleArgs(Args):
    style: Style


class ShotsArgs(Args):
    shots: list[Shot] = Field(description="Exactly one shot per slide, in slide order")


class ShotArgs(Args):
    shot: Shot = Field(description="Full replacement for the shot with the same index")


class ApproveArgs(Args):
    what: Literal["shot_list", "preview"]
    user_quote: str = Field(description="The user's words approving it, quoted exactly")


class CutsArgs(Args):
    cuts: list[float] = Field(description="Slide change times in seconds, one fewer than slides")


class ShotIndexArgs(Args):
    shot: int


class StillsArgs(Args):
    shots: list[int] | None = Field(None, description="Shot numbers; omit for every shot")


class FinalArgs(Args):
    confirm_long: bool = Field(
        False, description="True only after the user agreed to a render estimated over 10 min"
    )


class VideoModeArgs(Args):
    mode: VideoMode


# ------------------------------------------------------------------------------ handlers


def _image_block(data: bytes, media_type: str) -> dict[str, Any]:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": media_type,
            "data": base64.standard_b64encode(data).decode(),
        },
    }


async def get_status(ctx: ToolContext, _: NoArgs) -> Content:
    status = ctx.project.status()
    job = ctx.jobs.current(ctx.project.name)
    status["job"] = job.public() if job else None
    status["audio_source"] = src.name if (src := ctx.pipeline.audio_source(ctx.project)) else None
    return json.dumps(status, indent=1)


async def extract_deck(ctx: ToolContext, _: NoArgs) -> Content:
    slides = ctx.pipeline.extract(ctx.project)
    return f"Extracted {len(slides)} slides.\n" + _slides_text(ctx)


def _slides_text(ctx: ToolContext) -> str:
    out = []
    for s in ctx.project.slides():
        out.append(f"## Slide {s.index}: {s.title}")
        out += [f"- {b}" for b in s.body]
        if s.images:
            out.append(f"Images: {', '.join(s.images)}")
        out.append(f"Notes: {s.notes or '(none)'}\n")
    return "\n".join(out) or "No slides extracted yet."


async def read_slides(ctx: ToolContext, _: NoArgs) -> Content:
    return _slides_text(ctx)


async def view_image(ctx: ToolContext, args: ImageArgs) -> Content:
    path = ctx.project.resolve(args.path)
    if not path.exists():
        raise ProjectError(f"{args.path} does not exist")
    thumb = ctx.project.root / ".cache" / (path.stem + "_view.jpg")
    thumb.parent.mkdir(exist_ok=True)
    ctx.pipeline.media.thumbnail(path, thumb)
    return [_image_block(thumb.read_bytes(), "image/jpeg"), {"type": "text", "text": args.path}]


async def get_style(ctx: ToolContext, _: NoArgs) -> Content:
    return ctx.pipeline.style(ctx.project).model_dump_json(indent=1)


async def set_style(ctx: ToolContext, args: StyleArgs) -> Content:
    ctx.pipeline.save_style(ctx.project, args.style)
    return "Style saved. Every shot will re-render with it."


async def get_shots(ctx: ToolContext, _: NoArgs) -> Content:
    shots = ctx.project.shots()
    return shots.model_dump_json(indent=1) if shots else "No shot list yet."


async def write_shot_list(ctx: ToolContext, args: ShotsArgs) -> Content:
    ctx.pipeline.save_shots(ctx.project, ShotList(shots=args.shots))
    return (
        "Saved shots.json and shot_list.md (shown to the user in the Shots tab). "
        "Approval was reset; ask the user to review."
    )


async def update_shot(ctx: ToolContext, args: ShotArgs) -> Content:
    shots = ctx.project.shots()
    if shots is None:
        raise PipelineError("Write the shot list first.")
    if not any(s.index == args.shot.index for s in shots.shots):
        raise PipelineError(f"There is no shot {args.shot.index}.")
    shots.shots = [args.shot if s.index == args.shot.index else s for s in shots.shots]
    ctx.pipeline.save_shots(ctx.project, shots)
    return f"Shot {args.shot.index} updated. Only frames that look different will re-render."


async def approve(ctx: ToolContext, args: ApproveArgs) -> Content:
    ctx.pipeline.approve(ctx.project, args.what)
    return f"{args.what} approved."


async def compute_timing(ctx: ToolContext, _: NoArgs) -> Content:
    timing = await ctx.jobs.run(
        ctx.project.name, "timing", lambda r: ctx.pipeline.compute_timing(ctx.project, r)
    )
    return _timing_table(ctx, timing)


def _timing_table(ctx: ToolContext, timing: Any) -> str:
    titles = {s.index: s.title for s in ctx.project.slides()}
    rows = [
        f"Method: {timing.method}. Audio {timing.duration:.2f}s = {timing.total_frames} frames.",
        "| Slide | Title | Start | End | Frames |",
        "|---|---|---|---|---|",
    ]
    rows += [
        f"| {t.slide} | {titles.get(t.slide, '')} | {t.start:.2f}s | {t.end:.2f}s | "
        f"{t.start_frame}-{t.end_frame - 1} |"
        for t in timing.slides
    ]
    return "\n".join(rows)


async def set_cut_times(ctx: ToolContext, args: CutsArgs) -> Content:
    return _timing_table(ctx, ctx.pipeline.set_cuts(ctx.project, args.cuts))


async def get_shot_transcript(ctx: ToolContext, args: ShotIndexArgs) -> Content:
    timing, transcript = ctx.project.timing(), ctx.project.transcript()
    if timing is None or transcript is None:
        raise PipelineError("Compute timing first.")
    if not 1 <= args.shot <= len(timing.slides):
        raise PipelineError(f"There is no shot {args.shot}.")
    t = timing.slides[args.shot - 1]
    words = [
        f"{w.start - t.start:5.2f}s {w.word}"
        for w in transcript.words
        if t.start <= w.start < t.end
    ]
    return (
        f"Shot {args.shot} runs {t.end - t.start:.2f}s. Word times are relative to the shot "
        "start (use them for element `at` values):\n" + "\n".join(words)
    )


async def render_stills(ctx: ToolContext, args: StillsArgs) -> Content:
    paths = await ctx.jobs.run(
        ctx.project.name, "stills", lambda r: ctx.pipeline.stills(ctx.project, args.shots, r)
    )
    blocks: list[dict[str, Any]] = []
    cache = ctx.project.root / ".cache"
    cache.mkdir(exist_ok=True)
    for path in paths[:MAX_IMAGES]:
        thumb = ctx.pipeline.media.thumbnail(path, cache / (path.stem + ".jpg"))
        blocks += [
            {"type": "text", "text": f"{path.stem} (frame at ~62% of the shot):"},
            _image_block(thumb.read_bytes(), "image/jpeg"),
        ]
    if len(paths) > MAX_IMAGES:
        blocks.append(
            {
                "type": "text",
                "text": f"{len(paths) - MAX_IMAGES} more stills rendered "
                "but not shown; request them by shot number.",
            }
        )
    return blocks


async def render_preview(ctx: ToolContext, _: NoArgs) -> Content:
    ctx.jobs.start(
        ctx.project.name, "preview", lambda r: ctx.pipeline.render(ctx.project, "preview", r)
    )
    return (
        "Preview render started in the background (960x540). The user sees live frames in "
        "the Live tab and gets preview.mp4 in the Output tab when it finishes."
    )


async def estimate_final(ctx: ToolContext, _: NoArgs) -> Content:
    minutes = await ctx.pipeline.estimate_final_minutes(ctx.project)
    if minutes is None:
        return "No estimate yet: render stills first (they measure the speed) and compute timing."
    return f"Final render estimate: about {minutes:.0f} minutes (only changed frames render)."


async def render_final(ctx: ToolContext, args: FinalArgs) -> Content:
    minutes = await ctx.pipeline.estimate_final_minutes(ctx.project)
    limit = ctx.settings.long_render_minutes
    if minutes is not None and minutes > limit and not args.confirm_long:
        return (
            f"Not started: the estimate is about {minutes:.0f} minutes (over {limit:.0f}). "
            "Tell the user and call again with confirm_long=true only if they agree."
        )
    ctx.jobs.start(
        ctx.project.name, "final", lambda r: ctx.pipeline.render(ctx.project, "final", r)
    )
    when = f" (~{minutes:.0f} min)" if minutes else ""
    return f"Final render started in the background{when}. final.mp4 appears in the Output tab."


async def set_video_mode(ctx: ToolContext, args: VideoModeArgs) -> Content:
    meta = ctx.project.meta()
    meta.video_mode = args.mode
    ctx.project.save_meta(meta)
    return f"Video mode set to {args.mode}."


def build_registry() -> ToolRegistry:
    return ToolRegistry(
        [
            Tool(
                "get_status",
                "Project state: which inputs exist, which steps are done, current job.",
                NoArgs,
                get_status,
            ),
            Tool(
                "extract_deck",
                "Read presentation.pptx into slides (titles, text, notes, images).",
                NoArgs,
                extract_deck,
            ),
            Tool(
                "read_slides",
                "The extracted slides: title, body, speaker notes, image paths.",
                NoArgs,
                read_slides,
            ),
            Tool(
                "view_image",
                "Look at an image from the project (slide images, stills).",
                ImageArgs,
                view_image,
            ),
            Tool("get_style", "The current visual style.", NoArgs, get_style),
            Tool(
                "set_style",
                "Save the visual style (colours, fonts, glow, ambient, camera energy).",
                StyleArgs,
                set_style,
            ),
            Tool("get_shots", "The current shot list as JSON.", NoArgs, get_shots),
            Tool(
                "write_shot_list",
                "Save the whole shot list: exactly one shot per slide.",
                ShotsArgs,
                write_shot_list,
            ),
            Tool(
                "update_shot",
                "Replace one shot (pass the complete shot). Use for targeted notes.",
                ShotArgs,
                update_shot,
            ),
            Tool(
                "approve",
                "Record the user's explicit approval of the shot list or the preview. "
                "Only call when the user clearly said they approve; quote them.",
                ApproveArgs,
                approve,
            ),
            Tool(
                "compute_timing",
                "Transcribe the voiceover and find where each slide starts. Takes "
                "a few minutes for long audio. Returns the boundary table.",
                NoArgs,
                compute_timing,
            ),
            Tool(
                "set_cut_times",
                "Manually set slide change times (seconds) when the user corrects a boundary.",
                CutsArgs,
                set_cut_times,
            ),
            Tool(
                "get_shot_transcript",
                "Words spoken during one shot, with times relative to the shot "
                "start. Use to sync element reveals (`at`) to the voice.",
                ShotIndexArgs,
                get_shot_transcript,
            ),
            Tool(
                "render_stills",
                "Build the scenes and render one full-quality still per shot (or the "
                "given shots). Returns the images so you can check your work.",
                StillsArgs,
                render_stills,
            ),
            Tool(
                "render_preview",
                "Start the low-res preview video render in the background.",
                NoArgs,
                render_preview,
            ),
            Tool(
                "estimate_final", "Estimate minutes for the final render.", NoArgs, estimate_final
            ),
            Tool(
                "render_final",
                "Start the full-quality final render in the background. Requires the "
                "preview to be approved.",
                FinalArgs,
                render_final,
            ),
            Tool(
                "set_video_mode",
                "Whether an uploaded video shows as picture-in-picture ('pip') or "
                "is ignored ('none').",
                VideoModeArgs,
                set_video_mode,
            ),
        ]
    )
