"""blender -b -P import_model.py -- --model FILE --save OUT.blend [--anim turntable|wobble|none]
        [--seconds 4] [--fps 24] [--background white|dark|transparent] [--size 1920x1080]
        [--engine eevee|cycles]

Turn any 3D model (an image-to-3D result, a downloaded or bought asset) into a ready-to-render
scene: imported, scaled and centred, standing on a product-shot backdrop with studio lighting,
framed by a camera, and animated. The result goes through sketch -> optimize -> go like any .blend.
"""

import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402

from lib.protocol import emit, parse_args  # noqa: E402

FIT = 2.0  # the model's largest dimension after import, in scene units
IMPORTERS = {
    ".glb": lambda f: bpy.ops.import_scene.gltf(filepath=f),
    ".gltf": lambda f: bpy.ops.import_scene.gltf(filepath=f),
    ".obj": lambda f: bpy.ops.wm.obj_import(filepath=f),
    ".fbx": lambda f: bpy.ops.import_scene.fbx(filepath=f),
    ".stl": lambda f: bpy.ops.wm.stl_import(filepath=f),
    ".ply": lambda f: bpy.ops.wm.ply_import(filepath=f),
    ".usd": lambda f: bpy.ops.wm.usd_import(filepath=f),
    ".usdz": lambda f: bpy.ops.wm.usd_import(filepath=f),
    ".usdc": lambda f: bpy.ops.wm.usd_import(filepath=f),
}


def import_model(path: str) -> list:
    ext = os.path.splitext(path)[1].lower()
    if ext not in IMPORTERS:
        raise SystemExit(f"Can't import {ext} files; use one of {', '.join(sorted(IMPORTERS))}")
    before = set(bpy.data.objects)
    IMPORTERS[ext](path)
    new = [o for o in bpy.data.objects if o not in before]
    for o in [o for o in new if o.type in ("CAMERA", "LIGHT")]:  # we bring our own
        bpy.data.objects.remove(o)
    objs = [o for o in bpy.data.objects if o not in before]
    if not any(o.type == "MESH" for o in objs):
        raise SystemExit("The file has no mesh to show.")
    return objs


def bounds(objs: list) -> tuple[Vector, Vector]:
    dg = bpy.context.evaluated_depsgraph_get()
    pts = [o.evaluated_get(dg).matrix_world @ Vector(c)
           for o in objs if o.type == "MESH" for c in o.bound_box]
    lo = Vector(min(p[i] for p in pts) for i in range(3))
    hi = Vector(max(p[i] for p in pts) for i in range(3))
    return lo, hi


def rig(objs: list) -> tuple:
    """Pivot (at the base centre, animated) -> Fit (scales and centres) -> the imported objects.
    Two empties, so the animation pivots on the model's base, not wherever its origin was."""
    scene = bpy.context.scene
    pivot = bpy.data.objects.new("Pivot", None)
    fit = bpy.data.objects.new("Fit", None)
    scene.collection.objects.link(pivot)
    scene.collection.objects.link(fit)
    fit.parent = pivot
    for o in objs:
        if o.parent is None:
            o.parent = fit
    bpy.context.view_layer.update()
    lo, hi = bounds(objs)
    size = hi - lo
    s = FIT / max(size.x, size.y, size.z, 1e-6)
    fit.scale = (s, s, s)
    fit.location = (-(lo.x + hi.x) / 2 * s, -(lo.y + hi.y) / 2 * s, -lo.z * s)
    bpy.context.view_layer.update()
    return pivot, size, bounds(objs)


def backdrop(kind: str) -> None:
    """A seamless sweep (floor curving up into a wall), like a product photo studio."""
    if kind == "transparent":
        bpy.context.scene.render.film_transparent = True
        return
    import bmesh

    mesh = bpy.data.meshes.new("Backdrop")
    bm = bmesh.new()
    profile = [(y, 0.0) for y in (-25.0, -6.0, 0.0, 2.0)]
    radius = 4.0
    for i in range(1, 12):  # quarter circle from the floor up into the wall
        a = math.pi / 2 * i / 12
        profile.append((2.0 + radius * math.sin(a), radius * (1 - math.cos(a))))
    profile += [(2.0 + radius, z) for z in (radius, 12.0, 25.0)]
    rows = [[bm.verts.new((x, y, z)) for y, z in profile] for x in (-30.0, 30.0)]
    for i in range(len(profile) - 1):
        bm.faces.new((rows[0][i], rows[0][i + 1], rows[1][i + 1], rows[1][i]))
    bm.to_mesh(mesh)
    bm.free()
    for poly in mesh.polygons:
        poly.use_smooth = True
    obj = bpy.data.objects.new("Backdrop", mesh)
    bpy.context.scene.collection.objects.link(obj)
    mat = bpy.data.materials.new("Backdrop")
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    shade = 0.9 if kind == "white" else 0.025
    bsdf.inputs["Base Color"].default_value = (shade, shade, shade, 1)
    bsdf.inputs["Roughness"].default_value = 0.7
    mat.diffuse_color = (shade, shade, shade, 1)
    mesh.materials.append(mat)


def lights(kind: str, height: float) -> None:
    def area(name, loc, energy, size, colour=(1, 1, 1)):
        data = bpy.data.lights.new(name, "AREA")
        data.energy, data.size, data.color = energy, size, colour
        obj = bpy.data.objects.new(name, data)
        obj.location = loc
        bpy.context.scene.collection.objects.link(obj)
        aim = obj.constraints.new("TRACK_TO")
        aim.target = bpy.data.objects["Target"]
        return obj

    key_e = 550 if kind == "white" else 250  # watts for a 2-unit model ~5 units away
    # A small key light gives a crisp shadow, like a product photo.
    area("Key", (-3.5, -4.0, height + 3.0), key_e, 2.0, (1.0, 0.97, 0.92))
    area("Fill", (4.0, -3.5, height + 0.5), key_e * 0.35, 5.0, (0.92, 0.95, 1.0))
    area("Rim", (2.0, 4.0, height + 2.5), key_e * (0.6 if kind == "white" else 1.2), 2.0)
    world = bpy.data.worlds.new("World")
    world.use_nodes = True
    bpy.context.scene.world = world
    bg = world.node_tree.nodes["Background"]
    tone = 0.8 if kind != "dark" else 0.02
    bg.inputs["Color"].default_value = (tone, tone, tone, 1)
    bg.inputs["Strength"].default_value = 0.6 if kind == "white" else 0.25


def camera(height: float, radius: float, width: int, height_px: int) -> None:
    scene = bpy.context.scene
    target = bpy.data.objects.new("Target", None)
    target.location = (0, 0, height * 0.5)
    scene.collection.objects.link(target)
    cam_data = bpy.data.cameras.new("Camera")
    cam_data.lens = 70
    cam_data.sensor_fit = "AUTO"
    cam = bpy.data.objects.new("Camera", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    half_w = 36 / 2 if width >= height_px else 36 / 2 * width / height_px
    half_h = half_w * height_px / width
    need_v = (height / 2) * 1.2 / (half_h / cam_data.lens)  # distance to fit height + margin
    need_h = radius * 1.25 / (half_w / cam_data.lens)  # ...and the widest it gets while turning
    dist = max(need_v, need_h)
    elev = math.radians(8)
    cam.location = (0, -dist * math.cos(elev), height * 0.5 + dist * math.sin(elev))
    aim = cam.constraints.new("TRACK_TO")
    aim.target = target


def animate(pivot, kind: str, frames: int) -> None:
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, frames
    if kind == "turntable":  # one full turn; frame frames+1 == frame 1, so it loops seamlessly
        bpy.context.preferences.edit.keyframe_new_interpolation_type = "LINEAR"
        pivot.rotation_euler.z = 0
        pivot.keyframe_insert("rotation_euler", index=2, frame=1)
        pivot.rotation_euler.z = 2 * math.pi
        pivot.keyframe_insert("rotation_euler", index=2, frame=frames + 1)
    elif kind == "wobble":  # dashboard-doll sway on its base: two side-to-side swings per loop
        amp = math.radians(7)
        for i in range(9):
            f = 1 + frames * i / 8
            pivot.rotation_euler.y = amp * math.sin(math.pi * i / 2)
            pivot.rotation_euler.x = amp * 0.35 * math.sin(math.pi * i / 2 + math.pi / 4)
            pivot.keyframe_insert("rotation_euler", index=1, frame=f)
            pivot.keyframe_insert("rotation_euler", index=0, frame=f)


def render_settings(engine: str, width: int, height: int, fps: int) -> None:
    scene = bpy.context.scene
    r = scene.render
    r.resolution_x, r.resolution_y, r.resolution_percentage = width, height, 100
    r.fps = fps
    r.image_settings.file_format = "PNG"
    # AgX rolls highlights off like a camera instead of clipping (the white backdrop and glossy
    # paint would blow out under "Standard"); "Punchy" keeps painted colours saturated.
    scene.view_settings.view_transform = "AgX"
    try:
        scene.view_settings.look = "AgX - Punchy"
    except TypeError:
        pass
    if engine == "cycles":
        r.engine = "CYCLES"
        scene.cycles.samples = 128
        scene.cycles.use_denoising = True
        scene.cycles.use_adaptive_sampling = True
    else:
        r.engine = "BLENDER_EEVEE"
        scene.eevee.taa_render_samples = 64
        if hasattr(scene.eevee, "use_raytracing"):
            scene.eevee.use_raytracing = True  # glossy resin needs reflections


def main() -> None:
    args = parse_args({
        "--model": {"required": True},
        "--save": {"required": True},
        "--anim": {"choices": ["turntable", "wobble", "none"], "default": "turntable"},
        "--seconds": {"type": float, "default": 4.0},
        "--fps": {"type": int, "default": 24},
        "--background": {"choices": ["white", "dark", "transparent"], "default": "white"},
        "--size": {"default": "1920x1080"},
        "--engine": {"choices": ["eevee", "cycles"], "default": "eevee"},
    })
    width, height_px = (int(v) for v in args.size.lower().split("x"))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    objs = import_model(os.path.abspath(args.model))
    pivot, original_size, (lo, hi) = rig(objs)
    h = hi.z - lo.z
    if args.anim == "turntable":  # farthest any corner gets from the spin axis
        radius = math.hypot(max(abs(lo.x), abs(hi.x)), max(abs(lo.y), abs(hi.y)))
    else:
        radius = max(abs(lo.x), abs(hi.x)) * 1.15  # room for the sway
    camera(h, radius, width, height_px)
    backdrop(args.background)
    lights(args.background, h)
    frames = max(1, round(args.seconds * args.fps))
    animate(pivot, args.anim, frames)
    render_settings(args.engine, width, height_px, args.fps)
    try:  # textures inside the .blend, so it renders anywhere
        bpy.ops.file.pack_all()
    except RuntimeError as exc:
        emit("note", text=f"Some textures could not be packed: {exc}")
    meshes = [o for o in objs if o.type == "MESH"]
    faces = sum(len(o.data.polygons) for o in meshes)
    mats = {s.material.name for o in meshes for s in o.material_slots if s.material}
    images = [i for i in bpy.data.images if i.source == "FILE"]
    os.makedirs(os.path.dirname(os.path.abspath(args.save)), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(args.save), compress=True)
    emit("imported", file=args.save, meshes=len(meshes), faces=faces, materials=len(mats),
         textures=len(images), size=[round(v, 4) for v in original_size],
         frames=frames, fps=args.fps, anim=args.anim)


main()
