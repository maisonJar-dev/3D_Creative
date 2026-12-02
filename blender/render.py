"""blender -b project.blend -P render.py -- --jobs render_jobs.json [--dry-run]

Renders only frames whose state fingerprint changed since the last render (see
lib/fingerprint.py), for many scenes in one Blender process so shaders compile once.

Job: {"scene", "frames": [..], "out": "dir/{frame:04d}.png" or one file, "salt",
      optional "width", "height", "samples", "gpu" (Cycles backend, e.g. "OPTIX")}.
Fingerprints live next to the output (fingerprints.json / <file>.fp.json).
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bpy  # noqa: E402

from lib import gpu  # noqa: E402
from lib.fingerprint import Fingerprinter  # noqa: E402
from lib.protocol import emit, parse_args  # noqa: E402


def fp_path(job: dict) -> str:
    if "{frame" in job["out"]:
        return os.path.join(os.path.dirname(job["out"]), "fingerprints.json")
    return job["out"] + ".fp.json"


def load(path: str) -> dict:
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def use_scene(scene) -> None:
    """Point the window at `scene` so its depsgraph is the one evaluated and rendered."""
    if bpy.context.window:
        bpy.context.window.scene = scene


def plan(job: dict) -> tuple:
    """Evaluate (not render) every frame; return the fingerprints and the frames that changed."""
    scene = bpy.data.scenes[job["scene"]]
    use_scene(scene)
    if job.get("gpu") or (scene.render.engine == "CYCLES" and scene.cycles.device == "GPU"):
        gpu.enable(job.get("gpu"))
    if "width" in job:  # studio scenes; a user's own .blend keeps its settings
        scene.render.resolution_x = job["width"]
        scene.render.resolution_y = job["height"]
        scene.eevee.taa_render_samples = job["samples"]
    fpr = Fingerprinter(scene, job.get("salt", ""))
    depsgraph = bpy.context.evaluated_depsgraph_get()
    old = load(fp_path(job))
    new, todo = {}, []
    for frame in job["frames"]:
        scene.frame_set(frame)
        new[str(frame)] = fpr.frame(depsgraph)
        if old.get(str(frame)) != new[str(frame)] or not os.path.exists(job["out"].format(frame=frame)):
            todo.append(frame)
    emit("plan", scene=scene.name, frames=len(job["frames"]), render=len(todo))
    return scene, new, todo


def main() -> None:
    args = parse_args({"--jobs": {"required": True}, "--dry-run": {"action": "store_true"}})
    with open(args.jobs) as f:
        jobs = json.load(f)["jobs"]
    plans = [(job, *plan(job)) for job in jobs]
    if args.dry_run:
        return

    for job, scene, new, todo in plans:
        use_scene(scene)
        path_fp = fp_path(job)
        pending = {str(f) for f in todo}
        stored = {k: v for k, v in new.items() if k not in pending}
        save(path_fp, stored)
        for frame in todo:
            scene.frame_set(frame)
            path = job["out"].format(frame=frame)
            scene.render.filepath = path
            t0 = time.time()
            bpy.ops.render.render(write_still=True, scene=scene.name, layer=scene.view_layers[0].name)
            if not os.path.exists(path):
                raise RuntimeError(f"Blender did not write {path}")
            stored[str(frame)] = new[str(frame)]
            save(path_fp, stored)  # after every frame: a crash keeps everything already rendered
            emit("frame", scene=scene.name, frame=frame, path=path, seconds=round(time.time() - t0, 3))
        emit("job_done", scene=scene.name, rendered=len(todo))


main()
