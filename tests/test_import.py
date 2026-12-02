from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from studio.config import get_settings

from .conftest import needs_blender, needs_ffmpeg

# A 4 x 2 x 10 box (OBJ is Y-up) floating far from the origin in big units: the import must fit it.
BOX = """v 96 500 48
v 100 500 48
v 100 500 50
v 96 500 50
v 96 510 48
v 100 510 48
v 100 510 50
v 96 510 50
f 1 2 3 4
f 5 8 7 6
f 1 5 6 2
f 2 6 7 3
f 3 7 8 4
f 4 8 5 1
"""

PROBE = """
import bpy
from mathutils import Vector
o = bpy.data.objects["Box"] if "Box" in bpy.data.objects else next(
    o for o in bpy.data.objects if o.type == "MESH" and o.name != "Backdrop")
pts = [o.matrix_world @ Vector(c) for c in o.bound_box]
lo = [min(p[i] for p in pts) for i in range(3)]
hi = [max(p[i] for p in pts) for i in range(3)]
s = bpy.context.scene
print("PROBE", *[round(v, 3) for v in lo + hi], s.frame_end, s.camera is not None)
"""


def studio(*args: str, cwd: Path) -> str:
    env = {k: v for k, v in os.environ.items() if k != "STUDIO_PROJECT"}
    proc = subprocess.run(
        [sys.executable, "-m", "studio.cli", *args],
        capture_output=True,
        text=True,
        cwd=cwd,
        env=env,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


@needs_blender
@needs_ffmpeg
def test_import_fits_model_and_sketch_compares_to_reference(tmp_path: Path) -> None:
    repo = Path(__file__).resolve().parents[1]
    model = tmp_path / "box.obj"
    model.write_text(BOX)
    out = studio("import", str(model), "--seconds", "1", "--fps", "8", cwd=repo)
    assert "6 faces" in out and "original size 4 × 2 × 10" in out
    blend = tmp_path / "box.blend"
    assert blend.is_file()

    probe = subprocess.run(
        [get_settings().blender_bin, "-b", "--factory-startup", str(blend), "--python-expr", PROBE],
        capture_output=True,
        text=True,
    )
    line = next(x for x in probe.stdout.splitlines() if x.startswith("PROBE"))
    *bounds, frame_end, has_camera = line.split()[1:]
    lo_x, lo_y, lo_z, hi_x, hi_y, hi_z = map(float, bounds)
    assert abs(lo_z) < 1e-3 and abs(hi_z - 2.0) < 1e-3  # standing on the floor, 2 units tall
    assert abs(lo_x + hi_x) < 1e-3 and abs(lo_y + hi_y) < 1e-3  # centred on the spin axis
    assert frame_end == "8" and has_camera == "True"

    ref = tmp_path / "photo.png"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=200x400",
            "-frames:v",
            "1",
            str(ref),
        ],
        check=True,
    )
    out = studio("sketch", str(blend), "--scale", "10", "--reference", str(ref), cwd=repo)
    sheet = tmp_path / "box.reference.png"
    assert sheet.is_file() and "Reference | frames 1, 5" in out
    assert (tmp_path / "box.sketch.mp4").is_file()


def test_import_rejects_unknown_format(tmp_path: Path) -> None:
    bad = tmp_path / "model.xyz"
    bad.write_text("nope")
    env = {k: v for k, v in os.environ.items() if k != "STUDIO_PROJECT"}
    proc = subprocess.run(
        [sys.executable, "-m", "studio.cli", "import", str(bad)],
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode != 0 and "Can't import .xyz" in proc.stdout + proc.stderr
