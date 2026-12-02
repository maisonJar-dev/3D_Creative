"""Look of every shot: colours, fonts, materials, world, lights, bloom, render settings."""

import math
import os
import subprocess
from pathlib import Path

import bpy

STAGE_DISTANCE = 10.0  # camera distance from the stage plane (y = 0)


def hex_to_linear(hex_colour: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    h = hex_colour.lstrip("#")
    srgb = [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb]
    return (lin[0], lin[1], lin[2], alpha)


class Palette:
    def __init__(self, style: dict) -> None:
        self.style = style
        for key in ("background", "surface", "accent", "accent_2", "text", "muted"):
            setattr(self, key, hex_to_linear(style[key]))


# ---------------------------------------------------------------- fonts

_FONT_DIRS = ["/usr/share/fonts", "/usr/local/share/fonts", str(Path.home() / ".local/share/fonts"),
              str(Path(__file__).resolve().parent.parent / "fonts")]
_font_cache: dict[str, bpy.types.VectorFont] = {}


def _find_font_file(name: str) -> str | None:
    if os.path.isfile(name):
        return name
    want = name.lower().replace(" ", "").replace("-", "")
    for root in _FONT_DIRS:
        for dirpath, _, files in os.walk(root):
            for f in files:
                stem, ext = os.path.splitext(f)
                if ext.lower() in (".ttf", ".otf") and stem.lower().replace("-", "").replace("_", "") in (
                    want, want + "regular"):
                    return os.path.join(dirpath, f)
    try:
        family, _, weight = name.partition(" ")
        pattern = f"{family}:style={weight}" if weight else family
        out = subprocess.run(["fc-match", "-f", "%{file}", pattern], capture_output=True, text=True,
                             timeout=10)
        if out.returncode == 0 and os.path.isfile(out.stdout.strip()):
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def load_font(name: str) -> bpy.types.VectorFont:
    if name not in _font_cache:
        path = _find_font_file(name)
        _font_cache[name] = bpy.data.fonts.load(path, check_existing=True) if path else bpy.data.fonts["Bfont Regular"]
    return _font_cache[name]


# ---------------------------------------------------------------- materials
# Every material fades with its object's colour alpha (Object Info > Alpha), so the
# animation helpers can fade anything by keyframing obj.color[3].

_mat_cache: dict[tuple, bpy.types.Material] = {}


def _alpha_mix(nt: bpy.types.NodeTree, shader_socket) -> None:
    info = nt.nodes.new("ShaderNodeObjectInfo")
    transparent = nt.nodes.new("ShaderNodeBsdfTransparent")
    mix = nt.nodes.new("ShaderNodeMixShader")
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(info.outputs["Alpha"], mix.inputs[0])
    nt.links.new(transparent.outputs[0], mix.inputs[1])
    nt.links.new(shader_socket, mix.inputs[2])
    nt.links.new(mix.outputs[0], out.inputs["Surface"])


def _new_material(name: str, blended: bool) -> bpy.types.Material:
    """Blended = smooth fades but sorted per object (for text/glows). Dithered = depth-correct
    (for solid panels/images, so a panel can never draw over its own text)."""
    mat = bpy.data.materials.new(name)
    mat.node_tree.nodes.clear()
    mat.surface_render_method = "BLENDED" if blended else "DITHERED"
    mat.use_transparency_overlap = True
    return mat


def emission(colour: tuple, strength: float = 1.0) -> bpy.types.Material:
    key = ("emit", colour, strength)
    if key not in _mat_cache:
        mat = _new_material("Emit", blended=True)
        em = mat.node_tree.nodes.new("ShaderNodeEmission")
        em.inputs["Color"].default_value = colour
        em.inputs["Strength"].default_value = strength
        _alpha_mix(mat.node_tree, em.outputs[0])
        _mat_cache[key] = mat
    return _mat_cache[key]


def surface(colour: tuple, roughness: float = 0.45, sheen: tuple | None = None) -> bpy.types.Material:
    key = ("surf", colour, roughness, sheen)
    if key not in _mat_cache:
        mat = _new_material("Surface", blended=False)
        bsdf = mat.node_tree.nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.inputs["Base Color"].default_value = colour
        bsdf.inputs["Roughness"].default_value = roughness
        if sheen:
            bsdf.inputs["Emission Color"].default_value = sheen
            bsdf.inputs["Emission Strength"].default_value = 0.06
        _alpha_mix(mat.node_tree, bsdf.outputs[0])
        _mat_cache[key] = mat
    return _mat_cache[key]


def image_material(path: str) -> bpy.types.Material:
    key = ("img", path)
    if key not in _mat_cache:
        mat = _new_material("Image", blended=False)
        tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.load(path, check_existing=True)
        em = mat.node_tree.nodes.new("ShaderNodeEmission")
        mat.node_tree.links.new(tex.outputs["Color"], em.inputs["Color"])
        _alpha_mix(mat.node_tree, em.outputs[0])
        _mat_cache[key] = mat
    return _mat_cache[key]


# ---------------------------------------------------------------- scene setup

def _world(pal: Palette) -> bpy.types.World:
    world = bpy.data.worlds.get("StudioWorld") or bpy.data.worlds.new("StudioWorld")
    bg = world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = pal.background
    bg.inputs["Strength"].default_value = 1.0
    return world


def _compositor(scene: bpy.types.Scene, glow: float) -> bpy.types.NodeTree:
    """Per-scene bloom: the Render Layers node must point at its own scene."""
    ng = bpy.data.node_groups.new(f"Bloom_{scene.name}", "CompositorNodeTree")
    ng.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    rl = ng.nodes.new("CompositorNodeRLayers")
    rl.scene = scene
    out = ng.nodes.new("NodeGroupOutput")
    if glow <= 0:
        ng.links.new(rl.outputs["Image"], out.inputs[0])
        return ng
    glare = ng.nodes.new("CompositorNodeGlare")
    glare.inputs["Type"].default_value = "Bloom"
    glare.inputs["Threshold"].default_value = 0.9
    glare.inputs["Smoothness"].default_value = 0.3
    glare.inputs["Strength"].default_value = glow
    glare.inputs["Size"].default_value = 0.55
    ng.links.new(rl.outputs["Image"], glare.inputs["Image"])
    ng.links.new(glare.outputs["Image"], out.inputs[0])
    return ng


def setup_scene(scene: bpy.types.Scene, pal: Palette, fps: int, frames: int) -> None:
    r = scene.render
    r.engine = "BLENDER_EEVEE"
    r.fps, r.fps_base = fps, 1.0
    r.resolution_x, r.resolution_y, r.resolution_percentage = 1920, 1080, 100
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGB"
    r.use_compositing = True
    scene.frame_start, scene.frame_end = 1, max(1, frames)
    scene.eevee.taa_render_samples = 32
    scene.eevee.use_raytracing = False
    scene.eevee.use_fast_gi = False
    try:
        scene.view_settings.view_transform = "Standard"
        scene.view_settings.look = "None"
    except TypeError:
        pass
    scene.world = _world(pal)
    scene.compositing_node_group = _compositor(scene, float(pal.style.get("glow", 0.6)))


def add_lights(scene: bpy.types.Scene, pal: Palette) -> None:
    def area(name, loc, rot, energy, colour, size):
        data = bpy.data.lights.new(name, "AREA")
        data.energy, data.size, data.color = energy, size, colour[:3]
        obj = bpy.data.objects.new(name, data)
        obj.location, obj.rotation_euler = loc, [math.radians(a) for a in rot]
        scene.collection.objects.link(obj)

    area("Key", (-4, -6, 5), (55, 0, -35), 900, (1, 1, 1), 6)
    area("Rim", (5, 4, 3), (-60, 0, 140), 400, pal.accent, 4)
