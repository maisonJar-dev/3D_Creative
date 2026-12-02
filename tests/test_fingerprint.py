import json
import subprocess
from pathlib import Path

from studio.config import get_settings
from tests.conftest import needs_blender

LIB = Path(__file__).resolve().parents[1] / "blender"

# A curve whose end is pinned by a Hook to an empty, and whose bevel draws in over frames 1-10.
# Frames 1/5/10 differ only in curve data (bevel factor); 20/30 only in where the hooked empty is.
SCENE = f"""
import json, sys
sys.path.insert(0, {str(LIB)!r})
import bpy
from lib.fingerprint import Fingerprinter

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
cam = bpy.data.objects.new("Cam", bpy.data.cameras.new("Cam"))
sc.collection.objects.link(cam)
sc.camera = cam
anchor = bpy.data.objects.new("Anchor", None)
sc.collection.objects.link(anchor)
cu = bpy.data.curves.new("Thread", "CURVE")
cu.dimensions, cu.bevel_depth = "3D", 0.05
sp = cu.splines.new("BEZIER")
sp.bezier_points.add(1)
sp.bezier_points[1].co = (2, 0, 0)
thread = bpy.data.objects.new("Thread", cu)
sc.collection.objects.link(thread)
hook = thread.modifiers.new("Hook", "HOOK")
hook.object = anchor
hook.vertex_indices_set([3, 4, 5])
cu.bevel_factor_end = 0.0
cu.keyframe_insert("bevel_factor_end", frame=1)
cu.bevel_factor_end = 1.0
cu.keyframe_insert("bevel_factor_end", frame=10)
anchor.location = (0, 0, 0)
anchor.keyframe_insert("location", frame=20)
anchor.location = (0, 0, 1)
anchor.keyframe_insert("location", frame=30)

fp = Fingerprinter(sc, "test")
out = {{}}
for f in (1, 5, 10, 20, 30):
    sc.frame_set(f)
    out[f] = fp.frame(bpy.context.evaluated_depsgraph_get())
print("RESULT " + json.dumps(out))
"""


@needs_blender
def test_fingerprint_sees_hooks_and_animated_curves() -> None:
    proc = subprocess.run(
        [get_settings().blender_bin, "-b", "--factory-startup", "--python-expr", SCENE],
        capture_output=True,
        text=True,
        timeout=120,
    )
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT ")), None)
    assert line, proc.stdout[-2000:] + proc.stderr[-2000:]
    h = {int(k): v for k, v in json.loads(line.removeprefix("RESULT ")).items()}
    # a Hook modifier's matrix settings no longer crash the hash, and:
    assert h[1] != h[5] != h[10]  # the bevel drawing in changes it
    assert h[10] == h[20]  # nothing moved in between: same frame
    assert h[20] != h[30]  # the hooked end moving changes it, though the curve's matrix doesn't


# A point light whose energy is keyed (frames 1-10), then a camera whose lens is keyed (20-30).
LIGHTS = f"""
import json, sys
sys.path.insert(0, {str(LIB)!r})
import bpy
from lib.fingerprint import Fingerprinter

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
cam = bpy.data.objects.new("Cam", bpy.data.cameras.new("Cam"))
sc.collection.objects.link(cam)
sc.camera = cam
lamp = bpy.data.lights.new("Flash", "POINT")
sc.collection.objects.link(bpy.data.objects.new("Flash", lamp))
lamp.energy = 0.0
lamp.keyframe_insert("energy", frame=1)
lamp.energy = 1000.0
lamp.keyframe_insert("energy", frame=10)
cam.data.lens = 50.0
cam.data.keyframe_insert("lens", frame=20)
cam.data.lens = 85.0
cam.data.keyframe_insert("lens", frame=30)

fp = Fingerprinter(sc, "test")
out = {{}}
for f in (1, 5, 10, 20, 30):
    sc.frame_set(f)
    out[f] = fp.frame(bpy.context.evaluated_depsgraph_get())
print("RESULT " + json.dumps(out))
"""


@needs_blender
def test_fingerprint_sees_animated_lights_and_cameras() -> None:
    proc = subprocess.run(
        [get_settings().blender_bin, "-b", "--factory-startup", "--python-expr", LIGHTS],
        capture_output=True,
        text=True,
        timeout=120,
    )
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT ")), None)
    assert line, proc.stdout[-2000:] + proc.stderr[-2000:]
    h = {int(k): v for k, v in json.loads(line.removeprefix("RESULT ")).items()}
    # keyed light/camera data no longer crashes the hash (they have no geometry), and:
    assert h[1] != h[5] != h[10]  # the light's energy changing changes it
    assert h[10] == h[20]  # nothing changed in between: same frame
    assert h[20] != h[30]  # the camera's lens changing changes it
