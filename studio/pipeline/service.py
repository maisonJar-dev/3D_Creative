"""Pipeline facade: the one place that knows the order of operations.

The web API, the Claude agent tools and the CLI all call this class; none of them talk to
Blender, ffmpeg or Whisper directly. Dependencies are injected so each can be swapped or faked.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
from collections.abc import Callable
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
from studio.pipeline.reporter import Reporter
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

    async def _render_jobs(
        self,
        p: Project,
        jobs: list[dict[str, object]],
        reporter: Reporter,
        label: str,
        on_job_done: Callable[[str], None] | None = None,
    ) -> list[Event]:
        total = sum(len(j["frames"]) for j in jobs)  # type: ignore[arg-type]
        jobs_path = p.root / "render_jobs.json"
        jobs_path.write_text(json.dumps({"jobs": jobs}))
        done = 0

        def on_event(e: Event) -> None:
            nonlocal done
            if e.get("event") == "frame":
                done += 1
                reporter.frame(Path(str(e["path"])))
                reporter.progress(done / max(total, 1), f"{label}: frame {done}/{total}")
            elif e.get("event") == "job_done" and on_job_done:
                on_job_done(str(e["scene"]))

        return await self.blender.run(
            "render.py", ["--jobs", str(jobs_path)], blend=p.blend, on_event=on_event
        )

    @staticmethod
    def still_frame(frames: int) -> int:
        return max(1, min(frames, round(frames * 0.62)))

    async def stills(
        self, p: Project, shot_ids: list[int] | None, reporter: Reporter
    ) -> list[Path]:
        warnings = await self.build(p, reporter)
        for w in warnings:
            reporter.log(f"warning: {w}")
        shots = p.shots()
        assert shots is not None
        frames = self._shot_frames(p, shots)
        wanted = [s for s in shots.shots if shot_ids is None or s.index in shot_ids]
        p.previews_dir.mkdir(exist_ok=True)
        jobs = [
            {
                "scene": f"shot_{s.index:02d}",
                "frames": [self.still_frame(frames[s.index])],
                "out": str(p.previews_dir / f"shot_{s.index:02d}.png"),
                **asdict(STILL),
            }
            for s in wanted
        ]
        events = await self._render_jobs(p, jobs, reporter, "Stills")
        secs = [float(e["seconds"]) for e in events if e.get("event") == "frame"]
        if secs:
            meta = p.meta()
            meta.final_seconds_per_frame = sum(secs) / len(secs)
            p.save_meta(meta)
        return [Path(str(j["out"])) for j in jobs]

    def estimate_final_minutes(self, p: Project) -> float | None:
        spf = p.meta().final_seconds_per_frame
        timing = p.timing()
        if spf is None or timing is None:
            return None
        pending = self._pending_shots(p, FINAL)
        frames = self._shot_frames(p, p.shots())  # type: ignore[arg-type]
        return (sum(frames[i] for i in pending) * spf * 1.1 + 15) / 60

    def _shot_hash(
        self, shot_spec: dict[str, object], style: dict[str, object], q: Quality, digest: str
    ) -> str:
        blob = json.dumps([shot_spec, style, asdict(q), digest], sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()

    def _pending_shots(self, p: Project, q: Quality) -> list[int]:
        spec = self._build_spec(p)
        digest = self._scripts_digest()
        pending = []
        for s in spec["shots"]:  # type: ignore[union-attr]
            marker = p.render_dir / q.name / f"shot_{s['index']:02d}" / ".hash"
            h = self._shot_hash(s, spec["style"], q, digest)  # type: ignore[arg-type]
            if not marker.exists() or marker.read_text() != h:
                pending.append(int(s["index"]))
        return pending

    async def render(
        self, p: Project, quality: Literal["preview", "final"], reporter: Reporter
    ) -> Path:
        q = QUALITIES[quality]
        timing = p.timing()
        if timing is None:
            raise PipelineError("Compute timing from the voiceover first.")
        audio = self.audio_source(p)
        if audio is None:
            raise PipelineError("The voiceover is missing.")
        if quality == "final" and not p.meta().preview_approved:
            raise PipelineError("Approve the preview before the final render.")

        for w in await self.build(p, reporter):
            reporter.log(f"warning: {w}")
        spec = self._build_spec(p)
        digest = self._scripts_digest()
        pending = set(self._pending_shots(p, q))
        shots: list[dict] = spec["shots"]  # type: ignore[assignment]

        jobs = []
        for s in shots:
            if s["index"] not in pending:
                continue
            out_dir = p.render_dir / q.name / f"shot_{s['index']:02d}"
            shutil.rmtree(out_dir, ignore_errors=True)
            out_dir.mkdir(parents=True)
            jobs.append(
                {
                    "scene": f"shot_{s['index']:02d}",
                    "frames": list(range(1, s["frames"] + 1, q.step)),
                    "out": str(out_dir / "{frame:04d}.png"),
                    **asdict(q),
                }
            )
        if jobs:
            reporter.progress(0.0, f"Rendering {len(jobs)} of {len(shots)} shots ({q.name})")

            def mark_done(scene: str) -> None:
                s = next(x for x in shots if f"shot_{x['index']:02d}" == scene)
                marker = p.render_dir / q.name / scene / ".hash"
                marker.write_text(self._shot_hash(s, spec["style"], q, digest))  # type: ignore[arg-type]

            events = await self._render_jobs(
                p, jobs, reporter, f"{q.name.title()} render", mark_done
            )
            if quality == "final":
                secs = [float(e["seconds"]) for e in events if e.get("event") == "frame"]
                if secs:
                    meta = p.meta()
                    meta.final_seconds_per_frame = sum(secs) / len(secs)
                    p.save_meta(meta)
        else:
            reporter.progress(0.9, "All shots cached; encoding only")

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
