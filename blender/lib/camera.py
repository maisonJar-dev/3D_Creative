"""Camera rig: a camera that always tracks the stage centre, moved along a path per shot."""

import math

import bpy

from lib import anim
from lib.style import STAGE_DISTANCE as D

ENERGY = {"calm": 0.5, "moderate": 1.0, "dynamic": 1.6}


def _path(move: str, e: float):
    """Return pos(u) for u in [0, 1]."""

    def lerp(a, c):
        return lambda u: tuple(a[i] + (c[i] - a[i]) * u for i in range(3))

    if move == "dolly_in":
        return lerp((0, -D - 1.4 * e, 0.3), (0, -D + 0.7 * e, 0.0))
    if move == "dolly_out":
        return lerp((0, -D + 0.7 * e, 0.0), (0, -D - 1.4 * e, 0.3))
    if move == "pan":
        return lerp((-1.0 * e, -D, 0.15), (1.0 * e, -D, 0.0))
    if move == "push_past":
        return lerp((-1.5 * e, -D - 0.3, 0.35), (1.3 * e, -D + 1.6 * e, 0.0))
    if move == "orbit":
        a = math.radians(14 * e)
        return lambda u: (D * math.sin(-a + 2 * a * u), -D * math.cos(-a + 2 * a * u), 0.2 - 0.2 * u)
    return lerp((0, -D, 0.1), (0.15 * e, -D + 0.15 * e, 0.05))  # static: a barely-there drift


def add_camera(b, move: str, energy: str, frames: int, exit_start: int, transition: str):
    e = ENERGY.get(energy, 1.0)
    target = b.empty("cam_target", loc=(0, 0, -0.1))
    cam_data = bpy.data.cameras.new("Camera")
    cam_data.lens = 50
    cam_data.dof.use_dof = True
    cam_data.dof.focus_object = target
    cam_data.dof.aperture_fstop = 2.8
    cam = bpy.data.objects.new("Camera", cam_data)
    b.link(cam)
    track = cam.constraints.new("TRACK_TO")
    track.target = target
    track.track_axis, track.up_axis = "TRACK_NEGATIVE_Z", "UP_Y"
    b.scene.camera = cam

    pos = _path(move, e)
    last = exit_start if transition == "zoom" else frames
    steps = 4 if move == "orbit" else 1
    for i in range(steps + 1):
        u = i / steps
        anim.key(cam, "location", 1 + (last - 1) * u, pos(u * (last - 1) / max(frames - 1, 1)))
    if transition == "zoom" and frames > exit_start:
        end = pos((exit_start - 1) / max(frames - 1, 1))
        anim.key(cam, "location", frames, tuple(c * 0.45 for c in end))
    return cam
