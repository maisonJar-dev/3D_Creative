"""Command line: the same pipeline as the web UI, for scripting and re-runs.

studio serve                      # web UI on http://localhost:8000
studio new my_talk --deck deck.pptx [--audio voice.wav] [--video cam.mp4]
studio run my_talk                # every step that's out of date, through preview.mp4
studio stills|timing|preview|final|plan my_talk
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from studio.api.studio import Studio, build_studio
from studio.config import get_settings
from studio.pipeline.blender import BlenderError, BlenderRunner
from studio.pipeline.media import Media, MediaError
from studio.pipeline.reporter import FileReporter, Reporter
from studio.pipeline.service import PipelineError
from studio.projects import Project, ProjectError


def cmd_serve(args: argparse.Namespace) -> None:
    import uvicorn

    uvicorn.run(
        "studio.api.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


def cmd_new(args: argparse.Namespace) -> None:
    studio = build_studio(get_settings())
    p = studio.store.create(args.name)
    for kind, src in (("deck", args.deck), ("audio", args.audio), ("video", args.video)):
        if src:
            with open(src, "rb") as f:
                p.save_upload(kind, src, iter(lambda f=f: f.read(1 << 20), b""))
    if args.deck:
        studio.pipeline.extract(p)
    print(f"Created projects/{p.name}")


def cmd_info(args: argparse.Namespace) -> None:
    """Quick, Blender-free commands: status, extract, draft, check, approve."""
    studio = build_studio(get_settings())
    pipe, p = studio.pipeline, studio.store.get(args.name)
    if args.cmd == "status":
        print(json.dumps(p.status(), indent=2))
    elif args.cmd == "extract":
        for s in pipe.extract(p):
            print(f"slide {s.index}: {s.title}")
    elif args.cmd == "draft":
        pipe.draft_plan(p)
        print(f"Wrote {p.shots_json} and {p.shot_list_md}")
    elif args.cmd == "check":
        shots = p.shots()
        if shots is None:
            raise PipelineError("No shots.json yet.")
        pipe.save_style(p, pipe.style(p))
        pipe.save_shots(p, shots)
        print(f"OK: {len(shots.shots)} shots valid; {p.shot_list_md.name} updated.")
    elif args.cmd == "approve":
        pipe.approve(p, args.what)
        print(f"Approved {args.what}.")


async def _run(args: argparse.Namespace) -> None:
    studio = build_studio(get_settings())
    p = studio.store.get(args.name)
    rep = FileReporter(p.live_json, args.step)
    try:
        await _step(studio, p, args, rep)
    except BaseException as exc:
        rep.finish(str(exc) or type(exc).__name__)
        raise
    rep.finish()


async def _step(studio: Studio, p: Project, args: argparse.Namespace, rep: Reporter) -> None:
    pipe, step = studio.pipeline, args.step
    if step == "stills":
        for path in await pipe.stills(p, args.shots, rep):
            print(path)
    elif step == "timing":
        await pipe.compute_timing(p, rep)
    elif step == "preview":
        print(await pipe.render(p, "preview", rep))
    elif step == "final":
        minutes = await pipe.estimate_final_minutes(p)
        if minutes and minutes > studio.settings.long_render_minutes and not args.yes:
            sys.exit(f"Estimated {minutes:.0f} min. Re-run with --yes to start.")
        print(await pipe.render(p, "final", rep))
    elif step == "plan":
        for shot, n in (await pipe.plan(p, args.quality)).items():
            print(f"shot {shot:02d}: {n} frame(s) to render")
    elif step == "run":
        if not p.deck.exists():
            raise PipelineError(f"No deck in projects/{p.name}: add presentation.pptx first.")
        if not p.slides_json.exists() or p.deck.stat().st_mtime > p.slides_json.stat().st_mtime:
            pipe.extract(p)
        if p.shots() is None:
            pipe.draft_plan(p)
        audio = pipe.audio_source(p)
        if audio is None:
            await pipe.stills(p, None, rep)
            sys.exit("No voiceover yet: stills are in previews/. Record it and run again.")
        if not p.timing_json.exists() or audio.stat().st_mtime > p.timing_json.stat().st_mtime:
            await pipe.compute_timing(p, rep)
        print(await pipe.render(p, "preview", rep))


@dataclass
class Outputs:
    """Where a .blend's sketch, optimize and render outputs go. From the studio terminal
    ($STUDIO_PROJECT set) that's projects/<name>/renders/<scene>/, so the web UI shows them;
    otherwise next to the .blend."""

    base: Path
    stem: str

    @classmethod
    def of(cls, blend: Path) -> Outputs:
        stem = blend.stem.removesuffix(".optimized")
        p = _current_project()
        if p is None or blend.is_relative_to(p.root):
            return cls(blend.parent, stem)
        return cls(p.root / "renders" / stem, stem)

    def file(self, suffix: str) -> Path:
        """e.g. file(".sketch.mp4") -> <base>/<stem>.sketch.mp4"""
        self.base.mkdir(parents=True, exist_ok=True)
        return self.base / (self.stem + suffix)


def _current_project() -> Project | None:
    name = os.environ.get("STUDIO_PROJECT")
    if not name:
        return None
    try:
        return build_studio(get_settings()).store.get(name)
    except ProjectError:
        return None


def _live(label: str) -> FileReporter | None:
    """Mirror progress into the project so the web UI's Live tab shows terminal renders."""
    p = _current_project()
    return FileReporter(p.live_json, label) if p else None


def _print_variant(e: dict) -> None:
    if "error" in e:
        print(f"  ✗ {e['label']:<52} not supported here ({e['error'][:60]})")
        return
    mark = "✓" if e["kept"] else "✗"
    print(
        f"  {mark} {e['label']:<52} {e['seconds']:7.2f} s/frame   "
        f"look {e['ssim']:.3f} (worst area {e['worst']:.3f})",
        flush=True,
    )
    if e.get("alt"):
        print(
            f"      ↳ {e['speedup']}× faster but looks different. Judge for yourself: {e['alt']}",
            flush=True,
        )


async def _optimize(args: argparse.Namespace) -> None:
    settings = get_settings()
    blend = Path(args.blend).resolve()
    if not blend.is_file():
        raise PipelineError(f"No such file: {blend}")
    out = Outputs.of(blend)
    out_dir, optimized = out.file(".optimize"), out.file(".optimized.blend")
    runner = BlenderRunner(settings.blender_bin, settings.blender_scripts)
    cli_args = [
        "--out",
        str(out_dir),
        "--min-ssim",
        str(args.min_ssim),
        "--scale",
        str(args.scale),
        "--save",
        str(optimized),
    ]
    if args.frames:
        cli_args += ["--frames", ",".join(map(str, args.frames))]

    def on_event(e: dict) -> None:
        if e["event"] == "info":
            res = e["resolution"]
            print(
                f"{blend.name}: {e['engine']}, {res[0]}×{res[1]} @{res[2]}%, "
                f"{e['samples']} samples, frames {e['frames'][0]}–{e['frames'][1]}"
            )
            print(
                f"Testing on frames {e['sample_frames']}"
                + (f" at {args.scale}% size" if args.scale < 100 else "")
                + ":",
                flush=True,
            )
        elif e["event"] == "note":
            print(f"  · {e['text']}", flush=True)
        elif e["event"] == "bench":
            print(f"    … frame {e['frame']}: {e['seconds']:.1f} s", flush=True)
        elif e["event"] == "variant":
            _print_variant(e)

    events = await runner.run("optimize.py", cli_args, blend=blend, on_event=on_event)
    result = next(e for e in events if e["event"] == "result")
    print(
        f"\n{result['before_s']:.2f} → {result['after_s']:.2f} s/frame "
        f"({result['speedup']}× faster). Whole animation ({result['total_frames']} frames): "
        f"~{result['before_total_min']} → ~{result['after_total_min']} min"
        + (" (measured at reduced size; full size takes longer)" if args.scale < 100 else "")
    )
    print(f"Compare (yours | optimized | difference ×8): {result['compare']}")
    print(f"Optimized copy (your file is untouched): {optimized}")
    (out_dir / "result.json").write_text(json.dumps(result, indent=2))
    if args.go:
        await _go(optimized, gpu=result.get("gpu"))
    else:
        print(f"Render it:  studio go {optimized}")


def _print_note(e: dict) -> None:
    if e["event"] == "note":
        print(f"  · {e['text']}", flush=True)


MODEL_TYPES = (".glb", ".gltf", ".obj", ".fbx", ".stl", ".ply", ".usd", ".usdz", ".usdc")


async def _import(args: argparse.Namespace) -> Path:
    """A 3D model file -> a lit, framed, animated .blend ready for sketch/optimize/go."""
    settings = get_settings()
    model = Path(args.model).resolve()
    if not model.is_file():
        raise PipelineError(f"No such file: {model}")
    if model.suffix.lower() not in MODEL_TYPES:
        raise PipelineError(f"Can't import {model.suffix}; use one of {', '.join(MODEL_TYPES)}")
    name = args.name or model.stem
    p = _current_project()
    base = p.root / "renders" / name if p else model.parent
    blend = base / f"{name}.blend"
    runner = BlenderRunner(settings.blender_bin, settings.blender_scripts)
    events = await runner.run(
        "import_model.py",
        [
            "--model",
            str(model),
            "--save",
            str(blend),
            "--anim",
            args.anim,
            "--seconds",
            str(args.seconds),
            "--fps",
            str(args.fps),
            "--background",
            args.background,
            "--size",
            args.size,
            "--engine",
            args.engine,
        ],
        on_event=_print_note,
    )
    info = next(e for e in events if e["event"] == "imported")
    sx, sy, sz = info["size"]
    print(
        f"Imported {model.name}: {info['meshes']} mesh(es), {info['faces']:,} faces, "
        f"{info['materials']} material(s), {info['textures']} texture(s); "
        f"original size {sx:g} × {sy:g} × {sz:g}"
    )
    print(
        f"Scene: {args.anim}, {info['frames']} frames @ {info['fps']} fps, {args.background} "
        f"backdrop, {args.engine} → {blend}"
    )
    if info["textures"] == 0 and info["materials"] <= 1:
        print(
            "  · No textures came with it: it will render in flat colours. Image-to-3D "
            "services usually offer a textured GLB; prefer that."
        )
    print(f"Next:  studio sketch {blend}")
    return blend


def _find_reference(name: str) -> Path:
    """A reference picture: as given, or relative to the project (e.g. assets/photo.webp)."""
    p = _current_project()
    for candidate in (Path(name), p.root / name if p else None, p.assets_dir / name if p else None):
        if candidate and candidate.is_file():
            return candidate.resolve()
    raise PipelineError(f"No such reference picture: {name}")


async def _sketch(args: argparse.Namespace) -> Path:
    """Workbench animatic of a .blend: seconds, not minutes. Review it before a real render."""
    settings = get_settings()
    blend = Path(args.blend).resolve()
    if not blend.is_file():
        raise PipelineError(f"No such file: {blend}")
    out = Outputs.of(blend)
    out_dir = out.file(".sketch")
    if out_dir.exists():
        for old in out_dir.glob("*.png"):  # only our own previous sketch frames
            old.unlink()
    runner = BlenderRunner(settings.blender_bin, settings.blender_scripts)
    t0 = time.time()
    fps, total, done = float(settings.fps), 0, 0
    live = _live("sketch")

    def on_event(e: dict) -> None:
        nonlocal fps, total, done
        if e["event"] == "plan":
            fps, total = e["fps"], e["frames"]
            print(f"Sketching {total} frames ({args.style}, {args.scale}% size)…", flush=True)
        elif e["event"] == "frame" and live:
            done += 1
            live.progress(done / max(total, 1), f"Sketch frame {done}/{total}")
            live.frame(Path(e["path"]))

    events = await runner.run(
        "sketch.py",
        [
            "--out",
            str(out_dir),
            "--style",
            args.style,
            "--scale",
            str(args.scale),
            "--step",
            str(args.step),
        ],
        blend=blend,
        on_event=on_event,
    )
    frames = [e for e in events if e["event"] == "frame"]
    media = Media(settings.ffmpeg_bin, settings.ffprobe_bin)
    mp4 = out.file(".sketch.mp4")
    media.encode_silent(out_dir / "%04d.png", fps, mp4, crf=23)
    sheet = None
    if args.reference:
        ref = _find_reference(args.reference)
        picks = sorted({0, len(frames) // 2})  # front, and halfway (the back on a turntable)
        sheet = media.compare_sheet(
            ref, [Path(frames[i]["path"]) for i in picks], out.file(".reference.png")
        )
    if live:
        live.progress(1.0, f"{mp4.name} ready")
        live.finish()
    per = sum(e["seconds"] for e in frames) / max(len(frames), 1)
    print(f"{len(frames)} frames in {time.time() - t0:.0f} s ({per:.2f} s/frame) → {mp4}")
    if sheet:
        print(f"Reference | frames {', '.join(str(frames[i]['frame']) for i in picks)} → {sheet}")
        print("Open it and list the biggest differences from the reference before showing anyone.")
    print(
        f"Looks right?  studio optimize {blend} --go     Not yet? change the scene and "
        f"sketch again."
    )
    return mp4


async def _go(blend: Path, gpu: str | None = None) -> Path:
    """Render a .blend's whole frame range (unchanged frames are reused) and encode an MP4."""
    settings = get_settings()
    runner = BlenderRunner(settings.blender_bin, settings.blender_scripts)
    probe = await runner.run("optimize.py", ["--out", "/dev/null", "--info-only"], blend=blend)
    info = next(e for e in probe if e["event"] == "info")
    first, last = info["frames"]
    out = Outputs.of(blend)
    render_dir = out.file(".render")
    render_dir.mkdir(exist_ok=True)
    jobs = render_dir / "jobs.json"
    jobs.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "scene": info["scene"],
                        "frames": list(range(first, last + 1)),
                        "out": str(render_dir / "{frame:04d}.png"),
                        "salt": "user-blend",
                        **({"gpu": gpu} if gpu else {}),
                    }
                ]
            }
        )
    )
    total = last - first + 1
    todo, done = total, 0
    t0 = time.time()
    live = _live("render")

    def on_event(e: dict) -> None:
        nonlocal todo, done
        if e["event"] == "plan":
            todo = e["render"]
            print(
                f"Rendering {todo} of {e['frames']} frames "
                f"({e['frames'] - todo} unchanged, reused)",
                flush=True,
            )
        elif e["event"] == "frame":
            done += 1
            print(f"  frame {e['frame']:>4}  {e['seconds']:6.2f} s   [{done}/{todo}]", flush=True)
            if live:
                live.progress(done / max(todo, 1), f"Frame {done}/{todo}")
                live.frame(Path(e["path"]))

    try:
        await runner.run("render.py", ["--jobs", str(jobs)], blend=blend, on_event=on_event)
    except BaseException as exc:
        if live:
            live.finish(str(exc) or type(exc).__name__)
        raise
    mp4 = out.file(".mp4")
    Media(settings.ffmpeg_bin, settings.ffprobe_bin).encode_silent(
        render_dir / "%04d.png", info["fps"], mp4, start=first
    )
    if live:
        live.progress(1.0, f"{mp4.name} ready")
        live.finish()
    print(f"{total} frames in {(time.time() - t0) / 60:.1f} min → {mp4}")
    return mp4


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="studio", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="start the web UI")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--reload", action="store_true")
    s.set_defaults(func=cmd_serve)

    n = sub.add_parser("new", help="create a project from files")
    n.add_argument("name")
    n.add_argument("--deck")
    n.add_argument("--audio")
    n.add_argument("--video")
    n.set_defaults(func=cmd_new)

    current = os.environ.get("STUDIO_PROJECT")
    name_help = "project name (default: $STUDIO_PROJECT, set in the studio terminal)"

    def add_name(c: argparse.ArgumentParser) -> None:
        c.add_argument("name", nargs="?", default=current, help=name_help)
        c.set_defaults(needs_project=True)

    for cmd, text in (
        ("status", "show what's done"),
        ("extract", "re-read the deck"),
        ("draft", "write a default style + shot list"),
        ("check", "validate hand-edited shots.json/style.json"),
        ("approve", "record the user's approval"),
    ):
        c = sub.add_parser(cmd, help=text)
        if cmd == "approve":
            c.add_argument("what", choices=["shot_list", "preview"])
        add_name(c)
        c.set_defaults(func=cmd_info)

    for step in ("run", "stills", "timing", "preview", "final", "plan"):
        c = sub.add_parser(step)
        add_name(c)
        c.set_defaults(func=lambda a: asyncio.run(_run(a)), step=step)
        if step == "stills":
            c.add_argument("--shots", type=int, nargs="*")
        if step == "final":
            c.add_argument("--yes", action="store_true", help="start even if it takes > 10 min")
        if step == "plan":
            c.add_argument("--quality", choices=["preview", "final", "still"], default="preview")

    m = sub.add_parser("import", help="3D model (.glb .obj .fbx …) -> lit, framed, animated scene")
    m.add_argument("model")
    m.add_argument("--name", help="scene name (default: the file name)")
    m.add_argument(
        "--anim",
        choices=["turntable", "wobble", "none"],
        default="turntable",
        help="turntable: one full turn; wobble: dashboard-doll sway",
    )
    m.add_argument("--seconds", type=float, default=4.0)
    m.add_argument("--fps", type=int, default=24)
    m.add_argument("--background", choices=["white", "dark", "transparent"], default="white")
    m.add_argument("--size", default="1920x1080", help="WIDTHxHEIGHT, e.g. 1080x1350 portrait")
    m.add_argument("--engine", choices=["eevee", "cycles"], default="eevee")
    m.set_defaults(func=lambda a: asyncio.run(_import(a)))
    k = sub.add_parser("sketch", help="fast Workbench preview of a .blend (review before render)")
    k.add_argument("blend")
    k.add_argument("--style", choices=["solid", "wire"], default="solid")
    k.add_argument("--scale", type=int, default=50, help="%% of the final size")
    k.add_argument("--step", type=int, default=2, help="render every Nth frame")
    k.add_argument("--reference", help="picture to match: saves it beside 2 sketch frames")
    k.set_defaults(func=lambda a: asyncio.run(_sketch(a)))
    o = sub.add_parser("optimize", help="find faster render settings for any .blend, then go")
    o.add_argument("blend")
    o.add_argument(
        "--frames", type=int, nargs="*", help="sample frames (default: first, mid, last)"
    )
    o.add_argument("--min-ssim", type=float, default=0.985, help="how alike it must look (0-1)")
    o.add_argument("--scale", type=int, default=100, help="test at this %% size (faster, rougher)")
    o.add_argument("--go", action="store_true", help="render the animation with the result")
    o.set_defaults(func=lambda a: asyncio.run(_optimize(a)))
    g = sub.add_parser("go", help="render a .blend's animation to MP4 (unchanged frames reused)")
    g.add_argument("blend")
    g.add_argument("--gpu", help="Cycles GPU backend, e.g. OPTIX, CUDA, HIP, ONEAPI")
    g.set_defaults(func=lambda a: asyncio.run(_go(Path(a.blend).resolve(), a.gpu)))

    args = parser.parse_args()
    if getattr(args, "needs_project", False) and not args.name:
        parser.error("give a project name (or set STUDIO_PROJECT)")
    if shutil.which(get_settings().blender_bin) is None and args.cmd != "serve":
        print(
            f"warning: Blender not found at {get_settings().blender_bin!r}; set BLENDER_BIN",
            file=sys.stderr,
        )
    try:
        args.func(args)
    except (PipelineError, ProjectError, BlenderError, MediaError, ValidationError) as exc:
        sys.exit(f"error: {exc}")


if __name__ == "__main__":
    main()
