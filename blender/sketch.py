"""blender -b scene.blend -P sketch.py -- --out DIR [--style solid|wire] [--scale 50] [--step 1]

A quick-and-dirty animatic: the whole animation through Workbench (the viewport's Solid or
Wireframe shading), in seconds instead of minutes. Enough to judge motion, framing, timing and
colour before paying for a real render. The .blend is never saved.
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bpy  # noqa: E402

from lib.protocol import emit, parse_args  # noqa: E402


def surface_colour(mat):
    """The colour a material reads as: Principled base colour, else emission, else None."""
    if not mat.use_nodes or mat.node_tree is None:
        return None
    for node in mat.node_tree.nodes:
        for name in ("Base Color", "Color", "Emission Color"):
            sock = node.inputs.get(name) if hasattr(node, "inputs") else None
            if sock is not None and not sock.is_linked and hasattr(sock, "default_value"):
                value = tuple(sock.default_value)
                if len(value) >= 3:
                    return (*value[:3], 1.0)
    return None


def setup(scene, style: str, scale: int) -> None:
    r = scene.render
    r.engine = "BLENDER_WORKBENCH"
    r.resolution_percentage = max(1, min(100, round(r.resolution_percentage * scale / 100)))
    r.image_settings.file_format = "PNG"
    r.film_transparent = False
    r.use_stamp = True  # burn the frame number in, so notes can say "at frame 40…"
    for flag in ("date", "time", "render_time", "filename", "camera", "lens", "scene",
                 "marker", "memory", "hostname", "frame_range", "sequencer_strip"):
        if hasattr(r, f"use_stamp_{flag}"):
            setattr(r, f"use_stamp_{flag}", False)
    r.use_stamp_frame = True
    r.stamp_font_size = max(12, r.resolution_y * r.resolution_percentage // 100 // 30)

    scene.display.render_aa = "FXAA"
    shading = scene.display.shading
    shading.light = "STUDIO"
    shading.color_type = "TEXTURE"  # image textures where present, else the material colour
    if style == "wire":
        shading.type = "WIREFRAME"
    else:
        shading.type = "SOLID"
        shading.show_cavity = True
        shading.cavity_type = "BOTH"
        shading.show_object_outline = True
        shading.show_shadows = True
        shading.shadow_intensity = 0.4
        shading.show_specular_highlight = True

    for mat in bpy.data.materials:  # Workbench uses the viewport colour, not the node colour
        colour = surface_colour(mat)
        if colour:
            mat.diffuse_color = colour
    world = scene.world
    if world and world.use_nodes and world.node_tree:
        bg = world.node_tree.nodes.get("Background")
        if bg and not bg.inputs["Color"].is_linked:
            world.color = tuple(bg.inputs["Color"].default_value)[:3]


def main() -> None:
    args = parse_args({
        "--out": {"required": True},
        "--style": {"choices": ["solid", "wire"], "default": "solid"},
        "--scale": {"type": int, "default": 50},
        "--step": {"type": int, "default": 1},
    })
    scene = bpy.context.scene
    if bpy.context.window:
        bpy.context.window.scene = scene
    if scene.camera is None:
        raise SystemExit("The scene has no camera.")
    setup(scene, args.style, args.scale)
    frames = list(range(scene.frame_start, scene.frame_end + 1, max(1, args.step)))
    emit("plan", scene=scene.name, frames=len(frames),
         fps=scene.render.fps / scene.render.fps_base / max(1, args.step))
    os.makedirs(args.out, exist_ok=True)
    for i, frame in enumerate(frames, start=1):
        scene.frame_set(frame)
        path = os.path.join(args.out, f"{i:04d}.png")  # sequential, so a --step clip encodes
        scene.render.filepath = path
        t0 = time.perf_counter()
        bpy.ops.render.render(write_still=True, scene=scene.name,
                              layer=scene.view_layers[0].name)
        emit("frame", frame=frame, path=path, seconds=round(time.perf_counter() - t0, 3))


main()
