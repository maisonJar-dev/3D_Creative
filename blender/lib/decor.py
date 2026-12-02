"""Ambient background decoration, deterministic per shot (seeded)."""

import math
import random

import bpy

from lib import anim
from lib import style as st


def orbs(b, pal, frames: int, rng: random.Random) -> None:
    """Small soft lights far behind the stage, kept out of the central reading area."""
    for i in range(6):
        colour = pal.accent if i % 2 == 0 else pal.accent_2
        side = -1 if i % 2 else 1
        x = side * rng.uniform(4.5, 9.0)
        z = rng.uniform(-3.5, 3.5)
        orb = b.sphere(f"orb_{i}", rng.uniform(0.1, 0.3), st.emission(colour, rng.uniform(0.5, 1.2)),
                       loc=(x, rng.uniform(7, 14), z))
        anim.drift(orb, frames, (rng.uniform(-0.6, 0.6), 0, rng.uniform(-0.3, 0.3)))


def grid(b, pal, frames: int, rng: random.Random) -> None:
    mesh = bpy.data.meshes.new("grid")
    verts, faces, t, half, z = [], [], 0.012, 15, -2.2
    for i in range(-half, half + 1):
        for (x0, y0, x1, y1) in ((i, -5, i, 25), (-half, i + 10, half, i + 10)):
            n = len(verts)
            dx, dy = (t, 0) if x0 == x1 else (0, t)
            verts += [(x0 - dx, y0 - dy, z), (x1 - dx, y1 - dy, z), (x1 + dx, y1 + dy, z), (x0 + dx, y0 + dy, z)]
            faces.append((n, n + 1, n + 2, n + 3))
    mesh.from_pydata(verts, [], faces)
    obj = bpy.data.objects.new("grid", mesh)
    obj.data.materials.append(st.emission(pal.accent, 0.5))
    b.link(obj)
    obj.color[3] = 0.35
    anim.drift(obj, frames, (0, -1.5, 0))


def rings(b, pal, frames: int, rng: random.Random) -> None:
    for i, r in enumerate((2.6, 3.3, 4.1)):
        ring = b.ring(f"ring_{i}", r, 0.025, st.emission(pal.accent if i != 1 else pal.accent_2, 2.0),
                      loc=(0, 3 + i * 0.8, -0.2))
        ring.scale = (1, 1, 0.55)
        ring.rotation_euler = (math.radians(rng.uniform(-8, 8)), 0, math.radians(rng.uniform(-10, 10)))
        anim.key(ring, "rotation_euler", 1, tuple(ring.rotation_euler))
        spin = tuple(ring.rotation_euler)
        anim.key(ring, "rotation_euler", frames, (spin[0], spin[1] + math.radians(25 * (1 if i % 2 else -1)),
                                                  spin[2]))


DECOR = {"orbs": orbs, "grid": grid, "rings": rings}


def add(b, pal, kind: str, frames: int, seed: int) -> None:
    fn = DECOR.get(kind)
    if fn:
        fn(b, pal, frames, random.Random(seed))
