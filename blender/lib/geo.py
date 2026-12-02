"""Geometry + text primitives. Text stands upright facing the camera (-Y)."""

import math

import bpy

UPRIGHT = (math.radians(90), 0.0, 0.0)


class Builder:
    """Creates objects inside one shot scene, under one parent, with a shared look."""

    def __init__(self, scene: bpy.types.Scene, measure_scene: bpy.types.Scene) -> None:
        self.scene = scene
        self.measure_scene = measure_scene

    def link(self, obj: bpy.types.Object, parent: bpy.types.Object | None = None) -> bpy.types.Object:
        self.scene.collection.objects.link(obj)
        if parent is not None:
            obj.parent = parent
        obj.color = (1, 1, 1, 1)
        return obj

    def empty(self, name: str, loc=(0, 0, 0), parent=None) -> bpy.types.Object:
        obj = bpy.data.objects.new(name, None)
        obj.location = loc
        return self.link(obj, parent)

    def text(self, body: str, font, size: float, mat, *, align: str = "CENTER", width: float = 0.0,
             loc=(0, 0, 0), parent=None, name: str = "Text") -> bpy.types.Object:
        curve = bpy.data.curves.new(name, "FONT")
        curve.body = body
        curve.font = font
        curve.size = size
        curve.align_x = align
        curve.align_y = "CENTER"
        curve.space_line = 1.05
        if width > 0:
            curve.text_boxes[0].width = width  # absolute units
            curve.align_y = "TOP_BASELINE"
        obj = bpy.data.objects.new(name, curve)
        obj.data.materials.append(mat)
        obj.location = loc
        obj.rotation_euler = UPRIGHT
        return self.link(obj, parent)

    def measure(self, obj: bpy.types.Object) -> tuple[float, float]:
        """World width/height of an object (evaluated in a scratch scene)."""
        tmp = obj.copy()
        tmp.parent = None
        tmp.rotation_euler = (0, 0, 0)
        tmp.scale = (1, 1, 1)
        self.measure_scene.collection.objects.link(tmp)
        self.measure_scene.view_layers[0].update()
        w, h = tmp.dimensions.x, tmp.dimensions.y
        bpy.data.objects.remove(tmp)
        return w, h

    def text_width(self, body: str, font, size: float) -> float:
        curve = bpy.data.curves.new("measure", "FONT")
        curve.body, curve.font, curve.size = body, font, size
        obj = bpy.data.objects.new("measure", curve)
        self.measure_scene.collection.objects.link(obj)
        self.measure_scene.view_layers[0].update()
        w = obj.dimensions.x
        bpy.data.objects.remove(obj)
        bpy.data.curves.remove(curve)
        return w

    def box(self, name: str, size: tuple[float, float, float], mat, *, loc=(0, 0, 0), parent=None,
            bevel: float = 0.0) -> bpy.types.Object:
        mesh = bpy.data.meshes.new(name)
        sx, sy, sz = (s / 2 for s in size)
        verts = [(x * sx, y * sy, z * sz) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
        faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
        mesh.from_pydata(verts, [], faces)
        obj = bpy.data.objects.new(name, mesh)
        obj.data.materials.append(mat)
        obj.location = loc
        if bevel > 0:
            mod = obj.modifiers.new("Bevel", "BEVEL")
            mod.width, mod.segments = bevel, 4
        return self.link(obj, parent)

    def plane(self, name: str, w: float, h: float, mat, *, loc=(0, 0, 0), parent=None) -> bpy.types.Object:
        """Upright plane facing the camera, UV-mapped 0..1 (for images)."""
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([(-w / 2, 0, -h / 2), (w / 2, 0, -h / 2), (w / 2, 0, h / 2), (-w / 2, 0, h / 2)],
                         [], [(0, 1, 2, 3)])
        uv = mesh.uv_layers.new()
        for loop, co in zip(uv.data, [(0, 0), (1, 0), (1, 1), (0, 1)]):
            loop.uv = co
        obj = bpy.data.objects.new(name, mesh)
        obj.data.materials.append(mat)
        obj.location = loc
        return self.link(obj, parent)

    def sphere(self, name: str, radius: float, mat, *, loc=(0, 0, 0), parent=None) -> bpy.types.Object:
        mesh = bpy.data.meshes.new(name)
        segs, rings = 24, 12
        verts = [(0, 0, radius)]
        for r in range(1, rings):
            phi = math.pi * r / rings
            for s in range(segs):
                th = 2 * math.pi * s / segs
                verts.append((radius * math.sin(phi) * math.cos(th), radius * math.sin(phi) * math.sin(th),
                              radius * math.cos(phi)))
        verts.append((0, 0, -radius))
        faces = [(0, 1 + (s + 1) % segs, 1 + s) for s in range(segs)]
        for r in range(rings - 2):
            a, b = 1 + r * segs, 1 + (r + 1) * segs
            faces += [(a + s, a + (s + 1) % segs, b + (s + 1) % segs, b + s) for s in range(segs)]
        last, base = len(verts) - 1, 1 + (rings - 2) * segs
        faces += [(base + s, base + (s + 1) % segs, last) for s in range(segs)]
        mesh.from_pydata(verts, [], faces)
        for p in mesh.polygons:
            p.use_smooth = True
        obj = bpy.data.objects.new(name, mesh)
        obj.data.materials.append(mat)
        obj.location = loc
        return self.link(obj, parent)

    def ring(self, name: str, radius: float, thickness: float, mat, *, loc=(0, 0, 0), parent=None):
        """Flat upright ring (annulus) facing the camera."""
        mesh = bpy.data.meshes.new(name)
        segs = 96
        verts = []
        for s in range(segs):
            th = 2 * math.pi * s / segs
            for r in (radius - thickness / 2, radius + thickness / 2):
                verts.append((r * math.cos(th), 0, r * math.sin(th)))
        faces = [(2 * s, 2 * s + 1, 2 * ((s + 1) % segs) + 1, 2 * ((s + 1) % segs)) for s in range(segs)]
        mesh.from_pydata(verts, [], faces)
        obj = bpy.data.objects.new(name, mesh)
        obj.data.materials.append(mat)
        obj.location = loc
        return self.link(obj, parent)
