"""Keyframe helpers. Pure keyframes (no handlers), so project.blend plays the same in the GUI.

Bezier interpolation (Blender's default) gives every move an ease-in/ease-out for free.
"""

import bpy

# Entrance motion per anim kind: (x offset, z offset) the object travels from.
ENTER_OFFSETS = {
    "fade_up": (0.0, -0.35),
    "fade": (0.0, 0.0),
    "build_words": (0.0, -0.15),
    "build_letters": (0.0, -0.2),
    "slide_left": (0.8, 0.0),
    "scale_in": (0.0, 0.0),
}


def key(obj: bpy.types.Object, path: str, frame: float, value, index: int = -1) -> None:
    prop = getattr(obj, path)
    if index >= 0:
        prop[index] = value
    else:
        prop[:] = value
    obj.keyframe_insert(path, index=index, frame=frame)


def alpha(obj: bpy.types.Object, frame: float, value: float) -> None:
    obj.color[3] = value
    obj.keyframe_insert("color", index=3, frame=frame)


def fade_in(objs: list, start: float, duration: float) -> None:
    for obj in objs:
        alpha(obj, start, 0.0)
        alpha(obj, start + duration, 1.0)


def move_in(obj: bpy.types.Object, kind: str, start: float, duration: float) -> None:
    """Travel from an offset (or a smaller scale) to where the layout put the object."""
    dx, dz = ENTER_OFFSETS.get(kind, (0.0, 0.0))
    end = start + duration
    if dx or dz:
        home = tuple(obj.location)
        key(obj, "location", start, (home[0] + dx, home[1], home[2] + dz))
        key(obj, "location", end, home)
    if kind == "scale_in":
        home = tuple(obj.scale)
        key(obj, "scale", start, tuple(s * 0.6 for s in home))
        key(obj, "scale", start + duration * 0.7, tuple(s * 1.06 for s in home))
        key(obj, "scale", end, home)


def exit(faders: list, stage: bpy.types.Object, transition: str, start: float, end: float) -> None:
    """Animate content out at the end of a shot; the hard cut to the next shot hides the rest."""
    if transition == "cut" or end <= start:
        return
    for obj in faders:
        alpha(obj, start, 1.0)
        alpha(obj, end, 0.0)
    if transition == "slide":
        home = tuple(stage.location)
        key(stage, "location", start, home)
        key(stage, "location", end, (home[0] - 1.6, home[1], home[2]))


def drift(obj: bpy.types.Object, frames: int, amount: tuple[float, float, float]) -> None:
    home = tuple(obj.location)
    key(obj, "location", 1, tuple(h - a / 2 for h, a in zip(home, amount)))
    key(obj, "location", frames, tuple(h + a / 2 for h, a in zip(home, amount)))
