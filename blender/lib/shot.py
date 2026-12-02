"""Assemble one shot scene: stage layout, reveal timing, camera, decoration, exit transition."""

import bpy

from lib import anim, camera, decor, elements
from lib import style as st
from lib.geo import Builder

STAGE_H = 3.5
GAP = 0.42


class Timeline:
    """Turns seconds into frames and keeps every reveal inside the shot."""

    def __init__(self, fps: int, frames: int) -> None:
        self.fps, self.frames = fps, frames
        self.exit_len = 0 if frames < 12 else min(round(0.5 * fps), round(frames * 0.15))
        self.exit_start = frames - self.exit_len
        self.enter_len = max(2, min(round(0.6 * fps), round(frames * 0.2)))
        self.latest_start = max(1, self.exit_start - self.enter_len - round(0.2 * fps))

    def f(self, seconds: float) -> int:
        return 1 + round(seconds * self.fps)

    def clamp(self, frame: float) -> float:
        return max(1, min(frame, self.latest_start))


def build_shot(spec: dict, style: dict, fps: int, measure_scene) -> bpy.types.Scene:
    frames = int(spec["frames"])
    scene = bpy.data.scenes.new(f"shot_{spec['index']:02d}")
    pal = st.Palette(style)
    st.setup_scene(scene, pal, fps, frames)
    st.add_lights(scene, pal)
    b = Builder(scene, measure_scene)
    tl = Timeline(fps, frames)

    ctx = elements.Ctx(
        b=b, pal=pal, font=st.load_font(style["font"]), font_bold=st.load_font(style["font_bold"]),
        alone=len(spec["elements"]) == 1,
        image_max_h=3.2 if len(spec["elements"]) == 1 else 2.3,
    )
    stage = b.empty("stage")
    blocks = [elements.build(ctx, el, stage) for el in spec["elements"]]

    total = sum(bl.height for bl in blocks) + GAP * (len(blocks) - 1)
    scale = min(1.0, STAGE_H / total) if total > 0 else 1.0
    stage.scale = (scale, scale, scale)
    top = total / 2
    for bl in blocks:
        bl.root.location.z = top
        top -= bl.height + GAP

    _animate_reveals(spec, blocks, tl)
    every = [o for bl in blocks for u in bl.units for o in u.faders]
    anim.exit(every, stage, spec["transition"], tl.exit_start, frames)

    camera.add_camera(b, spec["camera"], style.get("camera_energy", "moderate"), frames, tl.exit_start,
                      spec["transition"])
    decor.add(b, pal, style.get("ambient", "orbs"), frames, seed=spec["index"] * 7919)
    return scene


def _animate_reveals(spec: dict, blocks: list, tl: Timeline) -> None:
    els = spec["elements"]
    n_units = sum(len(bl.units) for bl in blocks)
    auto_gap = min(0.35 * tl.fps, (tl.latest_start - tl.f(0.15)) / max(n_units, 1))
    cursor = tl.f(0.15)
    for el, bl in zip(els, blocks):
        start = tl.f(el["at"]) if el.get("at") is not None else cursor
        gap = auto_gap
        if bl.letter_mode:
            per = 0.035 if el["anim"] == "build_letters" else 0.09
            gap = min(per * tl.fps, (tl.latest_start - start) / max(len(bl.units), 1))
        f = start
        for unit in bl.units:
            frame = tl.clamp(f)
            kind = unit.kind or el.get("anim", "fade_up")
            anim.fade_in(unit.faders, frame, tl.enter_len)
            anim.move_in(unit.mover, kind, frame, tl.enter_len)
            f += max(gap, 1)
        cursor = max(cursor, f)
