"""Per-frame state fingerprints: a hash of everything that can change a rendered frame's pixels.

Two frames with the same fingerprint render to the same image, so a frame only needs rendering
when its fingerprint differs from the one stored next to the last render. Evaluating a frame
(scene.frame_set) costs milliseconds; rendering it costs seconds.
"""

import hashlib

import bpy

R = 5  # decimal places; finer than any visible difference


def _flat(values):
    """Numbers out of any nesting: a Vector, a Matrix (rows of Vectors), a generator..."""
    for v in values:
        if hasattr(v, "__len__") and not isinstance(v, str):
            yield from _flat(v)
        else:
            yield v


def _r(values) -> tuple:
    return tuple(round(float(v), R) for v in _flat(values))


# Modifiers whose result moves with other objects or with time, so the geometry they produce
# must be hashed every frame (the object's own matrix doesn't show it).
_DEFORMERS = {"HOOK", "ARMATURE", "LATTICE", "CURVE", "SHRINKWRAP", "CAST", "SIMPLE_DEFORM",
              "WAVE", "MESH_DEFORM", "SURFACE_DEFORM", "LAPLACIANDEFORM", "WARP", "DISPLACE"}
# Object types that evaluate to a mesh (Object.to_mesh). Lights and cameras have no geometry.
_GEOMETRY = {"MESH", "CURVE", "SURFACE", "FONT", "META"}


def _socket_value(sock):
    v = getattr(sock, "default_value", None)
    if v is None:
        return None
    if isinstance(v, (str, bool, int, float)):
        return round(v, R) if isinstance(v, float) else v
    try:
        return _r(v)
    except TypeError:
        return str(v)


_PLAIN = {"BOOLEAN", "INT", "FLOAT", "ENUM", "STRING"}


def _rna(struct) -> tuple:
    """Every plain setting of a Blender struct (modifier, render engine settings...), so any
    change that can alter pixels changes the hash, without hand-maintained lists."""
    if struct is None:
        return ()
    out = []
    for prop in struct.bl_rna.properties:
        if prop.type not in _PLAIN or prop.identifier in ("rna_type", "name", "filepath"):
            continue
        value = getattr(struct, prop.identifier, None)
        if isinstance(value, set):  # enum flags: sets have no stable order
            value = tuple(sorted(value))
        elif value is not None and not isinstance(value, str) and hasattr(value, "__len__"):
            value = _r(value)
        out.append((prop.identifier, round(value, R) if isinstance(value, float) else value))
    return tuple(out)


class Fingerprinter:
    """Caches the per-datablock signatures (they don't animate); only transforms and alpha do."""

    def __init__(self, scene: bpy.types.Scene, salt: str) -> None:
        self.scene = scene
        self._data: dict[str, str] = {}
        self._mats: dict[str, str] = {}
        self._dynamic: dict[str, bool] = {}
        self._animated: dict[str, bool] = {}
        self._static = self._scene_static(salt)

    def _node_tree(self, nt) -> str:
        if nt is None:
            return ""
        parts = []
        for node in sorted(nt.nodes, key=lambda n: n.name):
            inputs = [(s.identifier, _socket_value(s)) for s in node.inputs]
            image = getattr(node, "image", None)
            parts.append((node.bl_idname, inputs, image.filepath if image else None))
        parts.append(sorted((l.from_node.name, l.from_socket.identifier, l.to_node.name,
                             l.to_socket.identifier) for l in nt.links))
        return repr(parts)

    def _scene_static(self, salt: str) -> str:
        s, r = self.scene, self.scene.render
        engines = tuple(_rna(getattr(s, n, None)) for n in ("eevee", "cycles"))
        return repr((
            salt, r.engine, r.resolution_x, r.resolution_y, r.resolution_percentage,
            r.use_motion_blur, r.film_transparent, r.use_persistent_data, engines,
            _rna(s.view_settings), self._node_tree(s.world.node_tree if s.world else None),
            self._node_tree(s.compositing_node_group),
        ))

    def _material(self, mat) -> str:
        if mat is None:
            return ""
        if mat.name not in self._mats:
            self._mats[mat.name] = repr((mat.surface_render_method, self._node_tree(mat.node_tree)))
        return self._mats[mat.name]

    def _datablock(self, obj, fresh: bool = False) -> str:
        """Signature of the object's data, modifiers and materials. Cached, since it rarely
        animates; `fresh` re-reads it (pass the evaluated object) for animated lights/cameras."""
        data = obj.data
        key = f"{obj.type}:{data.name if data else obj.name}"
        if key in self._data and not fresh:
            return self._data[key]
        if obj.type == "FONT":
            box = data.text_boxes[0]
            sig = (data.body, round(data.size, R), data.font.filepath if data.font else "",
                   data.align_x, data.align_y, round(box.width, R), round(data.space_line, R))
        elif obj.type == "MESH":
            co = hashlib.sha1(repr(_r(c for v in data.vertices for c in v.co)).encode()).hexdigest()
            sig = (len(data.vertices), len(data.polygons), co)
        elif obj.type == "LIGHT":
            sig = (data.type, round(data.energy, R), _r(data.color), round(getattr(data, "size", 0), R))
        elif obj.type == "CAMERA":
            sig = (round(data.lens, R), data.dof.use_dof, round(data.dof.aperture_fstop, R),
                   round(data.dof.focus_distance, R))
        else:
            sig = (obj.type,)
        mods = tuple((m.type, _rna(m)) for m in obj.modifiers)
        mats = tuple(self._material(slot.material) for slot in obj.material_slots)
        out = repr((sig, mods, mats))
        if not fresh:
            self._data[key] = out
        return out

    def _data_animated(self, obj) -> bool:
        """The object's data (light energy, camera lens, curve bevel...) has keyframes."""
        if obj.name not in self._animated:
            ad = getattr(obj.data, "animation_data", None) if obj.data is not None else None
            self._animated[obj.name] = ad is not None and ad.action is not None
        return self._animated[obj.name]

    def _is_dynamic(self, obj) -> bool:
        """Geometry that can change per frame without a matrix change: curves (bevel factors and
        other animated curve settings), animated object data, and deforming modifiers. Only
        types that have geometry: animated lights and cameras are re-signed in frame()."""
        if obj.name not in self._dynamic:
            self._dynamic[obj.name] = obj.type in _GEOMETRY and (
                obj.type in ("CURVE", "SURFACE") or self._data_animated(obj)
                or any(m.type in _DEFORMERS for m in obj.modifiers))
        return self._dynamic[obj.name]

    @staticmethod
    def _geometry(ev) -> str:
        me = ev.to_mesh()
        try:
            if me is None:
                return ""
            return hashlib.sha1(repr(_r(c for v in me.vertices for c in v.co)).encode()).hexdigest()
        finally:
            ev.to_mesh_clear()

    def frame(self, depsgraph) -> str:
        """Fingerprint at the current frame. Reads the *evaluated* objects: after frame_set the
        animated values (alpha, transforms) live on the depsgraph copies, not the originals."""
        parts = []
        for obj in self.scene.objects:
            if obj.type == "EMPTY":
                continue  # empties are invisible; their effect shows in children's matrices
            ev = obj.evaluated_get(depsgraph)
            if obj.type not in ("LIGHT", "CAMERA") and ev.color[3] <= 1e-3:
                continue  # fully transparent: cannot affect the image
            geometry = self._geometry(ev) if self._is_dynamic(obj) else ""
            if obj.type not in _GEOMETRY and self._data_animated(obj):
                datablock = self._datablock(ev, fresh=True)  # e.g. a flash: its energy animates
            else:
                datablock = self._datablock(obj)
            parts.append((datablock, _r(ev.matrix_world), round(ev.color[3], 3), geometry))
        parts.sort()
        cam = self.scene.camera
        focus = ()
        if cam and cam.data.dof.focus_object:
            focus = cam.data.dof.focus_object.evaluated_get(depsgraph).matrix_world.translation
        return hashlib.sha256(repr((self._static, parts, _r(focus))).encode()).hexdigest()
