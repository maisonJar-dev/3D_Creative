"""blender -b scene.blend -P optimize.py -- --out DIR [--frames 1,48,96] [--min-ssim 0.985]
                                            [--scale 100] [--save optimized.blend]

Measure before you render: render a few sample frames at the current settings (the reference),
then try cheaper settings one knob at a time (greedy search). A change is kept only if the frames
render faster AND still look the same as the reference (SSIM, a perceptual similarity score).
The original file is never modified; the winning settings can be saved to a copy.
"""

import json
import os
import re
import sys
import time
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bpy  # noqa: E402
import numpy as np  # noqa: E402

from lib import gpu  # noqa: E402
from lib.metrics import ssim  # noqa: E402
from lib.protocol import emit, parse_args  # noqa: E402

DECIMATE_ABOVE = 150_000  # faces; below this, decimating rarely buys any time
MIN_GAIN = 0.05  # a change must save at least 5% render time to be worth any risk
BIG_WIN = 1.5  # a rejected change this much faster gets a comparison image: the user decides


# ----------------------------------------------------------------------------- image metrics

def load_gray(path: str) -> np.ndarray:
    img = bpy.data.images.load(path, check_existing=False)
    w, h = img.size
    px = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    bpy.data.images.remove(img)
    rgb = px.reshape(h, w, 4)[..., :3].astype(np.float64)
    return rgb @ np.array([0.2126, 0.7152, 0.0722])


# ----------------------------------------------------------------------------- candidate changes

@dataclass
class Change:
    """A reversible tweak. `sets` are (struct, attribute, value); `extra` handles anything else."""

    label: str
    sets: list = field(default_factory=list)
    extra_apply: object = None
    extra_revert: object = None
    _old: list = field(default_factory=list)

    def apply(self) -> None:
        self._old = [(s, a, getattr(s, a)) for s, a, _ in self.sets]
        for s, a, v in self.sets:
            setattr(s, a, v)
        if self.extra_apply:
            self.extra_apply()

    def revert(self) -> None:
        if self.extra_revert:
            self.extra_revert()
        for s, a, v in reversed(self._old):
            setattr(s, a, v)


def decimate(objs: list, ratio: float) -> Change:
    added: list = []

    def apply() -> None:
        for o in objs:
            m = o.modifiers.new("studio_decimate", "DECIMATE")
            m.ratio = ratio
            added.append((o, m))

    def revert() -> None:
        for o, m in added:
            o.modifiers.remove(m)
        added.clear()

    return Change(f"decimate heavy meshes to {ratio:.0%} ({len(objs)} object(s))",
                  extra_apply=apply, extra_revert=revert)


def heavy_meshes(scene) -> list:
    dg = bpy.context.evaluated_depsgraph_get()
    out = []
    for o in scene.objects:
        if o.type == "MESH" and not o.hide_render:
            faces = len(o.evaluated_get(dg).data.polygons)
            if faces > DECIMATE_ABOVE:
                out.append(o)
    return out


def knobs(scene) -> list:
    """Each knob is a ladder from mild to aggressive; the search walks it while quality holds.
    Built lazily (a function per knob) because earlier wins change what makes sense later."""
    r, cy, ee = scene.render, getattr(scene, "cycles", None), scene.eevee

    def gpu_device():  # same renderer on faster hardware: pixels match, time drops
        if r.engine != "CYCLES" or cy is None or cy.device == "GPU":
            return []
        kind = gpu.enable()
        if not kind:
            emit("note", text="No GPU that Cycles supports was found, so Cycles stays on the CPU.")
            return []
        return [Change(f"render Cycles on the GPU ({kind})", [(cy, "device", "GPU")])]

    def persistent():  # never changes pixels; saves re-syncing the scene for every frame
        if r.engine != "CYCLES" or r.use_persistent_data:
            return []
        return [Change("keep scene data between frames (Persistent Data)",
                       [(r, "use_persistent_data", True)])]

    def engine():
        if r.engine != "CYCLES":
            return []
        return [Change("switch Cycles → Eevee", [(r, "engine", "BLENDER_EEVEE"),
                                                 (ee, "taa_render_samples", 64)])]

    def cycles_samples():
        if r.engine != "CYCLES" or cy is None:
            return []
        base = [(cy, "use_denoising", True), (cy, "use_adaptive_sampling", True)]
        return [Change(f"Cycles {n} samples + denoise", base + [(cy, "samples", n)])
                for n in (1024, 512, 256, 128, 64, 32) if n < cy.samples]

    def cycles_bounces():
        if r.engine != "CYCLES" or cy is None:
            return []
        ladder = [(8, 4, 4, 8, 4), (4, 2, 2, 4, 2)]
        return [Change(f"light bounces ≤ {t}", [
            (cy, "max_bounces", t), (cy, "diffuse_bounces", d), (cy, "glossy_bounces", g),
            (cy, "transmission_bounces", tr), (cy, "transparent_max_bounces", max(tp, 8)),
            (cy, "caustics_reflective", False), (cy, "caustics_refractive", False),
        ]) for t, d, g, tr, tp in ladder if t < cy.max_bounces]

    def cycles_threshold():
        if r.engine != "CYCLES" or cy is None or not cy.use_adaptive_sampling:
            return []
        return [Change(f"noise threshold {t}", [(cy, "adaptive_threshold", t)])
                for t in (0.03, 0.05, 0.08) if t > cy.adaptive_threshold]

    def eevee_samples():
        if r.engine == "CYCLES":
            return []
        return [Change(f"Eevee {n} samples", [(ee, "taa_render_samples", n)])
                for n in (64, 32, 16) if n < ee.taa_render_samples]

    def eevee_raytracing():
        if r.engine == "CYCLES" or not getattr(ee, "use_raytracing", False):
            return []
        return [Change("Eevee ray tracing off", [(ee, "use_raytracing", False)])]

    def subdivision():
        mods = [m for o in scene.objects if o.type == "MESH" and not o.hide_render
                for m in o.modifiers if m.type in ("SUBSURF", "MULTIRES")]
        top = max((m.render_levels for m in mods), default=0)
        steps = []
        for drop in range(1, top):
            sets = [(m, "render_levels", max(m.render_levels - drop, 1)) for m in mods
                    if m.render_levels - drop >= 1]
            steps.append(Change(f"subdivision render levels −{drop}", sets))
        return steps

    def topology():
        objs = heavy_meshes(scene)
        return [decimate(objs, ratio) for ratio in (0.5, 0.25)] if objs else []

    return [gpu_device, persistent, engine, cycles_samples, cycles_bounces, cycles_threshold,
            eevee_samples, eevee_raytracing, subdivision, topology]


# ----------------------------------------------------------------------------- rendering

class Bench:
    def __init__(self, scene, frames: list, out: str) -> None:
        self.scene, self.frames, self.out = scene, frames, out
        self.n = 0
        self.last_engine = None

    def render(self, tag: str) -> tuple[list, float]:
        """Render the sample frames; return their paths and the mean seconds per frame."""
        scene, r = self.scene, self.scene.render
        if r.engine != self.last_engine and r.engine != "CYCLES":
            # Eevee compiles shaders on its first render; don't count that against the variant.
            self._shot(self.frames[0], os.path.join(self.out, "_warmup.png"))
        self.last_engine = r.engine
        paths, times = [], []
        for f in self.frames:
            path = os.path.join(self.out, f"{self.n:02d}_{tag}", f"{f:04d}.png")
            times.append(self._shot(f, path))
            paths.append(path)
            emit("bench", tag=tag, frame=f, seconds=round(times[-1], 3))
        self.n += 1
        return paths, sum(times) / len(times)

    def _shot(self, frame: int, path: str) -> float:
        self.scene.frame_set(frame)
        self.scene.render.filepath = path
        t0 = time.perf_counter()
        bpy.ops.render.render(write_still=True, scene=self.scene.name,
                              layer=self.scene.view_layers[0].name)
        return time.perf_counter() - t0


def compare(ref: list, test: list) -> tuple[float, float]:
    scores = [ssim(load_gray(a), load_gray(b)) for a, b in zip(ref, test, strict=True)]
    return min(s[0] for s in scores), min(s[1] for s in scores)


def side_by_side(ref: str, best: str, path: str) -> None:
    """reference | optimized | difference ×8, for eyeballing what changed."""
    def rgba(p):
        img = bpy.data.images.load(p, check_existing=False)
        w, h = img.size
        a = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(a)
        bpy.data.images.remove(img)
        return a.reshape(h, w, 4)

    a, b = rgba(ref), rgba(best)
    diff = np.clip(np.abs(a - b) * 8, 0, 1)
    diff[..., 3] = 1
    out = np.concatenate([a, b, diff], axis=1)
    h, w = out.shape[:2]
    img = bpy.data.images.new("compare", w, h, alpha=True)
    img.pixels.foreach_set(out.ravel())
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)


# ----------------------------------------------------------------------------- main

def main() -> None:
    args = parse_args({
        "--out": {"required": True},
        "--frames": {"default": ""},
        "--min-ssim": {"type": float, "default": 0.985},
        "--scale": {"type": int, "default": 100},
        "--save": {"default": ""},
        "--info-only": {"action": "store_true"},
    })
    scene = bpy.context.scene
    if bpy.context.window:
        bpy.context.window.scene = scene
    r = scene.render
    if scene.camera is None:
        raise SystemExit("The scene has no camera.")
    first, last = scene.frame_start, scene.frame_end
    frames = ([int(f) for f in args.frames.split(",") if f.strip()] if args.frames
              else sorted({first, (first + last) // 2, last}))
    keep = (r.resolution_percentage, r.filepath)

    info = {"scene": scene.name, "engine": r.engine, "frames": [first, last],
            "fps": scene.render.fps / scene.render.fps_base,
            "resolution": [r.resolution_x, r.resolution_y, keep[0]],
            "samples": scene.cycles.samples if r.engine == "CYCLES" else
            scene.eevee.taa_render_samples, "sample_frames": frames}
    emit("info", **info)
    if args.info_only:
        return
    os.makedirs(args.out, exist_ok=True)
    r.resolution_percentage = max(1, min(100, round(r.resolution_percentage * args.scale / 100)))

    bench = Bench(scene, frames, args.out)
    ref, ref_s = bench.render("reference")
    emit("variant", label="reference (your current settings)", seconds=round(ref_s, 3),
         ssim=1.0, worst=1.0, kept=True)
    best_s, kept, best_paths = ref_s, [], ref
    floor = args.min_ssim - 0.05
    mid = len(frames) // 2

    for knob in knobs(scene):
        for change in knob():  # mild → aggressive; stop at the first that fails
            change.apply()
            try:
                paths, secs = bench.render(re.sub(r"[^A-Za-z0-9]+", "_", change.label)[:28])
                mean, worst = compare(ref, paths)
            except Exception as exc:  # a setting this Blender build doesn't support
                change.revert()
                emit("variant", label=change.label, error=str(exc), kept=False)
                break
            ok = mean >= args.min_ssim and worst >= floor and secs < best_s * (1 - MIN_GAIN)
            alt = None
            if not ok and secs * BIG_WIN <= best_s:  # much faster but looks different: show it
                alt = os.path.join(args.out, f"alt_{bench.n:02d}.png")
                side_by_side(ref[mid], paths[mid], alt)
            emit("variant", label=change.label, seconds=round(secs, 3), ssim=round(mean, 4),
                 worst=round(worst, 4), kept=ok, alt=alt,
                 speedup=round(best_s / secs, 2) if secs else None)
            if not ok:
                change.revert()
                break
            best_s, best_paths = secs, paths
            kept.append(change.label)

    compare_png = os.path.join(args.out, "compare.png")
    side_by_side(ref[mid], best_paths[mid], compare_png)

    r.resolution_percentage, r.filepath = keep
    if args.save:
        bpy.ops.wm.save_as_mainfile(filepath=args.save, copy=True, compress=True)
    total = last - first + 1
    result = {
        "before_s": round(ref_s, 3), "after_s": round(best_s, 3),
        "speedup": round(ref_s / best_s, 2) if best_s else None,
        "total_frames": total, "before_total_min": round(ref_s * total / 60, 1),
        "after_total_min": round(best_s * total / 60, 1), "kept": kept,
        "compare": compare_png, "saved": args.save or None, "scale": args.scale,
        "gpu": bpy.context.preferences.addons["cycles"].preferences.compute_device_type
        if r.engine == "CYCLES" and scene.cycles.device == "GPU" else None, **info,
    }
    with open(os.path.join(args.out, "report.json"), "w") as f:
        json.dump(result, f, indent=2)
    emit("result", **result)


main()
