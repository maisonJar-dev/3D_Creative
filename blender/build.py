"""blender -b -P build.py -- --spec build_spec.json --out project.blend

Builds one scene per shot (shot_01, shot_02, ...) from the spec the Python app writes, and saves
them all into project.blend. A broken shot becomes a red error card instead of failing the build.
"""

import json
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bpy  # noqa: E402

from lib import style as st  # noqa: E402
from lib.geo import Builder  # noqa: E402
from lib.protocol import emit, parse_args  # noqa: E402
from lib.shot import build_shot  # noqa: E402


def error_scene(spec: dict, style: dict, fps: int, measure, message: str) -> None:
    scene = bpy.data.scenes.new(f"shot_{spec['index']:02d}")
    pal = st.Palette(style)
    st.setup_scene(scene, pal, fps, int(spec["frames"]))
    b = Builder(scene, measure)
    b.text(f"Shot {spec['index']} failed to build:\n{message[:160]}", st.load_font(style["font"]), 0.22,
           st.emission((1, 0.15, 0.15, 1)), width=6.5, loc=(-3.2, 0, 1))
    cam = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    cam.location, cam.rotation_euler = (0, -st.STAGE_DISTANCE, 0), (1.5708, 0, 0)
    b.link(cam)
    scene.camera = cam


def main() -> None:
    args = parse_args({"--spec": {"required": True}, "--out": {"required": True}})
    with open(args.spec) as f:
        spec = json.load(f)
    measure = bpy.context.scene
    measure.name = "_measure"
    for shot in spec["shots"]:
        try:
            build_shot(shot, spec["style"], spec["fps"], measure)
        except Exception as exc:  # noqa: BLE001 - report and keep building the other shots
            emit("warning", shot=shot["index"], message=f"shot {shot['index']}: {exc}")
            traceback.print_exc()
            stale = bpy.data.scenes.get(f"shot_{shot['index']:02d}")
            if stale:
                bpy.data.scenes.remove(stale)
            error_scene(shot, spec["style"], spec["fps"], measure, str(exc))
        emit("built", shot=shot["index"])
    for obj in list(measure.objects):
        bpy.data.objects.remove(obj)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(args.out), compress=True)
    emit("saved", path=os.path.abspath(args.out))


main()
