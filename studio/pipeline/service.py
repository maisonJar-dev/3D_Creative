"""Pipeline facade: the one place that knows the order of operations.

The web API, the Claude agent tools and the CLI all call this class; none of them talk to
Blender, ffmpeg or Whisper directly. Dependencies are injected so each can be swapped or faked.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from studio.config import Settings
from studio.models import ShotList, Slide, Style, Timing
from studio.pipeline.align import align, timing_from_cuts
from studio.pipeline.blender import BlenderRunner, Event
from studio.pipeline.extract import extract_deck
from studio.pipeline.media import Media
from studio.pipeline.planner import draft_shot_list, shot_list_markdown
from studio.pipeline.reporter import NullReporter, Reporter
from studio.pipeline.transcribe import Transcriber
from studio.projects import Project

DEFAULT_SHOT_SECONDS = 5.0


class PipelineError(RuntimeError):
    """A user-fixable problem (missing input, step out of order). Message is shown as-is."""


@dataclass(frozen=True)
class Quality:
    name: str
    width: int
    height: int
    samples: int
    step: int
    crf: int
    preset: str


PREVIEW = Quality("preview", 960, 540, 8, 2, 26, "veryfast")
FINAL = Quality("final", 1920, 1080, 64, 1, 18, "slow")
STILL = Quality("still", 1920, 1080, 64, 1, 0, "")
QUALITIES = {q.name: q for q in (PREVIEW, FINAL)}


class Pipeline:
    def __init__(
        self, settings: Settings, transcriber: Transcriber, blender: BlenderRunner, media: Media
    ) -> None:
        self.settings = settings
        self.transcriber = transcriber
        self.blender = blender
        self.media = media

    # ------------------------------------------------------------------ deck + plan

    def extract(self, p: Project) -> list[Slide]:
        if not p.deck.exists():
            raise PipelineError("Upload presentation.pptx first.")
        slides = extract_deck(p.deck, p.slides_dir, p.root)
        p.write_slides(slides)
        return slides

    def _require_slides(self, p: Project) -> list[Slide]:
        slides = p.slides()
        if not slides:
            raise PipelineError("Extract the deck first.")
        return slides

    def style(self, p: Project) -> Style:
        return p.style() or Style()

    def save_style(self, p: Project, style: Style) -> None:
        p.write(p.style_json, style)

    def save_shots(self, p: Project, shots: ShotList) -> None:
        slides = self._require_slides(p)
        want = [s.index for s in slides]
        got = [s.slide for s in shots.shots]
        if sorted(got) != want:
            raise PipelineError(f"Need exactly one shot per slide {want}; got slides {got}.")
        for s in shots.shots:
            for e in s.elements:
                if e.type == "image" and not p.resolve(e.path).exists():
                    raise PipelineError(f"Shot {s.index}: image {e.path} does not exist.")
        shots.shots.sort(key=lambda s: s.slide)
        for i, s in enumerate(shots.shots, start=1):
            s.index = i
        p.write(p.shots_json, shots)
        p.shot_list_md.write_text(shot_list_markdown(shots, slides))
        meta = p.meta()
        meta.shot_list_approved = False
        p.save_meta(meta)

    def draft_plan(self, p: Project) -> ShotList:
        shots = draft_shot_list(self._require_slides(p))
        if not p.style_json.exists():
            self.save_style(p, Style())
        self.save_shots(p, shots)
        return shots

    def approve(self, p: Project, what: Literal["shot_list", "preview"]) -> None:
        meta = p.meta()
        if what == "shot_list":
            if not p.shots_json.exists():
                raise PipelineError("There is no shot list to approve yet.")
            meta.shot_list_approved = True
        else:
            if not p.preview_mp4.exists():
                raise PipelineError("Render the preview first.")
            meta.preview_approved = True
        p.save_meta(meta)

    # ------------------------------------------------------------------ audio + timing

    def audio_source(self, p: Project) -> Path | None:
        if audio := p.find_input("audio"):
            return audio
        video = p.find_input("video")
        if video and self.media.has_audio(video):
            return video
        return None

    async def compute_timing(self, p: Project, reporter: Reporter) -> Timing:
        slides = self._require_slides(p)
        src = self.audio_source(p)
        if src is None:
            raise PipelineError(
                "No voiceover yet. Record it in slide order and upload it "
                "(or upload a video that has your voice in it)."
            )
        hint = ". ".join(s.title for s in slides if s.title)
        transcript = await asyncio.to_thread(self.transcriber.transcribe, src, hint, reporter)
        transcript.duration = await asyncio.to_thread(self.media.duration, src)
        p.write(p.transcript_json, transcript)
        timing = align(transcript, slides, self.settings.fps)
        p.write(p.timing_json, timing)
        reporter.progress(1.0, f"Timing ready ({timing.method})")
        return timing

    def set_cuts(self, p: Project, cuts: list[float]) -> Timing:
        old = p.timing()
        if old is None:
            raise PipelineError("Compute timing from the voiceover first.")
        if len(cuts) != len(old.slides) - 1:
            raise PipelineError(f"Need {len(old.slides) - 1} cut times; got {len(cuts)}.")
        if any(not 0 < c < old.duration for c in cuts) or cuts != sorted(cuts):
            raise PipelineError("Cut times must be increasing and inside the audio.")
        timing = timing_from_cuts(cuts, old.duration, old.fps, "manual")
        p.write(p.timing_json, timing)
        return timing

    # ------------------------------------------------------------------ blender

    def _shot_frames(self, p: Project, shots: ShotList) -> dict[int, int]:
        timing = p.timing()
        default = round(DEFAULT_SHOT_SECONDS * self.settings.fps)
        if timing is None:
            return {s.index: default for s in shots.shots}
        by_slide = {t.slide: t.frames for t in timing.slides}
        return {s.index: by_slide.get(s.slide, default) for s in shots.shots}

    def _build_spec(self, p: Project) -> dict[str, object]:
        shots = p.shots()
        if shots is None:
            raise PipelineError("Write a shot list first.")
        frames = self._shot_frames(p, shots)
        spec_shots = []
        for s in shots.shots:
            d = s.model_dump()
            d["frames"] = frames[s.index]
            for e in d["elements"]:
                if e["type"] == "image":
                    e["abs_path"] = str(p.resolve(e["path"]))
            spec_shots.append(d)
        return {"fps": self.settings.fps, "style": self.style(p).model_dump(), "shots": spec_shots}

    def _scripts_digest(self) -> str:
        h = hashlib.sha256()
        for f in sorted(self.settings.blender_scripts.rglob("*.py")):
            h.update(f.read_bytes())
        return h.hexdigest()

    async def build(self, p: Project, reporter: Reporter) -> list[str]:
        """Rebuild project.blend from the spec. Fast (seconds); always run before rendering."""
        spec_path = p.root / "build_spec.json"
        spec_path.write_text(json.dumps(self._build_spec(p), indent=2))
        reporter.progress(0.0, "Building Blender scenes")
        events = await self.blender.run(
            "build.py",
            ["--spec", str(spec_path), "--out", str(p.blend)],
            on_event=lambda e: (
                reporter.log(str(e.get("message", ""))) if e.get("event") == "warning" else None
            ),
        )
        return [str(e["message"]) for e in events if e.get("event") == "warning"]

    def _jobs(self, p: Project, q: Quality, shot_ids: list[int] | None = None) -> list[dict]:
        """One render job per shot. Blender decides which of its frames actually need rendering."""
        spec = self._build_spec(p)
        salt = f"{self._scripts_digest()}:{q.name}"
        jobs = []
        for s in spec["shots"]:  # type: ignore[union-attr]
            if shot_ids is not None and s["index"] not in shot_ids:
                continue
            name = f"shot_{s['index']:02d}"
            if q is STILL:
                frames = [self.still_frame(s["frames"])]
                out = str(p.previews_dir / f"{name}.png")
            else:
                frames = list(range(1, s["frames"] + 1, q.step))
                out = str(p.render_dir / q.name / name / "{frame:04d}.png")
            jobs.append({"scene": name, "frames": frames, "out": out, "salt": salt, **asdict(q)})
        return jobs

    async def _run_render(
        self, p: Project, jobs: list[dict], reporter: Reporter, label: str, *, dry_run: bool = False
    ) -> list[Event]:
        jobs_path = p.root / "render_jobs.json"
        jobs_path.write_text(json.dumps({"jobs": jobs}))
        total, done = 0, 0

        def on_event(e: Event) -> None:
            nonlocal total, done
            if e.get("event") == "plan":
                total += int(e["render"])  # type: ignore[arg-type]
                reporter.progress(0.0, f"{label}: {total} frame(s) changed")
            elif e.get("event") == "frame":
                done += 1
                reporter.frame(Path(str(e["path"])))
                reporter.progress(done / max(total, 1), f"{label}: frame {done}/{total}")

        args = ["--jobs", str(jobs_path), *(["--dry-run"] if dry_run else [])]
        return await self.blender.run("render.py", args, blend=p.blend, on_event=on_event)

    async def plan(
        self, p: Project, quality: Literal["preview", "final", "still"]
    ) -> dict[int, int]:
        """Dry run: how many frames per shot would re-render right now."""
        await self.build(p, NullReporter())
        q = STILL if quality == "still" else QUALITIES[quality]
        events = await self._run_render(p, self._jobs(p, q), NullReporter(), "Plan", dry_run=True)
        return {int(str(e["scene"])[5:]): int(e["render"]) for e in events if e["event"] == "plan"}  # type: ignore[arg-type]

    @staticmethod
    def still_frame(frames: int) -> int:
        return max(1, min(frames, round(frames * 0.62)))

    def _record_speed(self, p: Project, events: list[Event]) -> None:
        secs = [float(e["seconds"]) for e in events if e.get("event") == "frame"]  # type: ignore[arg-type]
        if secs:
            meta = p.meta()
            meta.final_seconds_per_frame = sum(secs) / len(secs)
            p.save_meta(meta)

    async def stills(
        self, p: Project, shot_ids: list[int] | None, reporter: Reporter
    ) -> list[Path]:
        for w in await self.build(p, reporter):
            reporter.log(f"warning: {w}")
        p.previews_dir.mkdir(exist_ok=True)
        jobs = self._jobs(p, STILL, shot_ids)
        self._record_speed(p, await self._run_render(p, jobs, reporter, "Stills"))
        return [Path(j["out"]) for j in jobs]

    async def estimate_final_minutes(self, p: Project) -> float | None:
        spf = p.meta().final_seconds_per_frame
        if spf is None or p.timing() is None:
            return None
        frames = sum((await self.plan(p, "final")).values())
        return (frames * spf * 1.1 + 15) / 60

    async def render(
        self, p: Project, quality: Literal["preview", "final"], reporter: Reporter
    ) -> Path:
        q = QUALITIES[quality]
        if p.timing() is None:
            raise PipelineError("Compute timing from the voiceover first.")
        audio = self.audio_source(p)
        if audio is None:
            raise PipelineError("The voiceover is missing.")
        if quality == "final" and not p.meta().preview_approved:
            raise PipelineError("Approve the preview before the final render.")

        for w in await self.build(p, reporter):
            reporter.log(f"warning: {w}")
        events = await self._run_render(p, self._jobs(p, q), reporter, f"{q.name.title()} render")
        if quality == "final":
            self._record_speed(p, events)
        shots: list[dict] = self._build_spec(p)["shots"]  # type: ignore[assignment]

        seq = self._assemble(p, q, shots)
        out = p.final_mp4 if quality == "final" else p.preview_mp4
        meta = p.meta()
        video = p.find_input("video") if meta.video_mode == "pip" else None
        reporter.progress(0.97, "Encoding video + audio")
        await asyncio.to_thread(
            self.media.encode,
            seq / "%06d.png",
            self.settings.fps,
            audio,
            out,
            crf=q.crf,
            preset=q.preset,
            out_fps=self.settings.fps,
            overlay_video=video,
            pip_width=q.width // 4,
        )
        self._check_sync(out, audio)
        if quality == "preview":
            meta = p.meta()
            meta.preview_approved = False
            p.save_meta(meta)
        reporter.progress(1.0, f"{out.name} ready")
        return out

    def _assemble(self, p: Project, q: Quality, shots: list[dict]) -> Path:
        """Symlink rendered frames into one 30 fps sequence, repeating frames when step > 1."""
        seq = p.render_dir / q.name / "_seq"
        shutil.rmtree(seq, ignore_errors=True)
        seq.mkdir(parents=True)
        n = 0
        for s in shots:
            shot_dir = p.render_dir / q.name / f"shot_{s['index']:02d}"
            for f in range(1, s["frames"] + 1):
                src_frame = ((f - 1) // q.step) * q.step + 1
                src = shot_dir / f"{src_frame:04d}.png"
                if not src.exists():
                    raise PipelineError(f"Missing rendered frame {src.relative_to(p.root)}")
                n += 1
                (seq / f"{n:06d}.png").symlink_to(Path("..") / shot_dir.name / src.name)
        return seq

    def _check_sync(self, video: Path, audio: Path) -> None:
        v = self.media.duration(video, "v:0")
        a = self.media.duration(audio)
        if abs(v - a) > 1 / self.settings.fps + 1e-3:
            raise PipelineError(
                f"{video.name}: video {v:.3f}s vs audio {a:.3f}s differ by more than one frame."
            )
