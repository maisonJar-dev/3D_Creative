"""Cycles GPU setup. Blender runs here with --factory-startup, which ignores the user's saved
preferences, so the GPU must be switched on explicitly in every process that renders."""

import bpy

BACKENDS = ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL")


def enable(backend: str | None = None) -> str | None:
    """Turn on the first available GPU backend (or the given one). Returns its name, or None."""
    addon = bpy.context.preferences.addons.get("cycles")
    if addon is None:
        return None
    prefs = addon.preferences
    for kind in [backend] if backend else BACKENDS:
        try:
            prefs.compute_device_type = kind
        except TypeError:  # backend not built into this Blender
            continue
        prefs.get_devices()
        gpus = [d for d in prefs.devices if d.type == kind]
        if gpus:
            for d in prefs.devices:
                d.use = d.type == kind
            return kind
    prefs.compute_device_type = "NONE"
    return None
