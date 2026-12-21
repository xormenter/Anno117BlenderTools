"""Preview colour, energy and shadows of LIGHT objects, derived from the cfg fields and the scene preview mode.

The element data is the source of truth; ``light.color``, ``light.energy`` and ``light.use_shadow`` are display only
and never read back on export. Cfg colours are linear, like ``light.color``, so they need no conversion.
"""

from __future__ import annotations

import logging
import math
from typing import Any

import bpy

from ...core.domain.color_graph import Rgba, sample_color_graph
from .. import kinds
from ..properties.field_access import get_scalar, get_vector

log = logging.getLogger(__name__)

MODE_DEFAULT = "DEFAULT"
MODE_TIME = "TIME"
_KEY_SPEC = "LIGHT_ColorKey"
# Preview only, not the engine's formula: watts per squared Range, so a light looks equally bright at its own scale.
_WATTS_PER_SQUARED_RANGE = 2.0


def _rgba(values: tuple[float | None, ...] | None) -> Rgba | None:
    if values is None:
        return None
    padded = [1.0 if v is None or not math.isfinite(v) else float(v) for v in values[:4]]
    padded += [1.0] * (4 - len(padded))
    return (padded[0], padded[1], padded[2], padded[3])


def graph_keys(data: Any) -> list[tuple[float, Rgba]]:
    """The ColorGraph keys of an AnnoElementData as ``(t, rgba)``."""
    keys: list[tuple[float, Rgba]] = []
    for sub in data.sub_elements:
        if sub.spec != _KEY_SPEC or int(sub.parent) != -1:
            continue
        colour = _rgba(get_vector(sub.fields, "c"))
        if colour is not None:
            keys.append((float(get_scalar(sub.fields, "t", 0.0) or 0.0), colour))
    return keys


def _diffuse_rgba(data: Any) -> Rgba | None:
    """Diffuse as a displayable colour: cfgs store rgb divided by a (rgb * a peaks at about 1), often far above 1."""
    diffuse = _rgba(get_vector(data.fields, "Diffuse"))
    if diffuse is None:
        return None
    r, g, b = (max(0.0, c * diffuse[3]) for c in diffuse[:3])
    peak = max(1.0, r, g, b)
    return (r / peak, g / peak, b / peak, 1.0)


def light_rgba(data: Any, mode: str, t: float) -> Rgba:
    """TIME mode: the ColorGraph at ``t`` when it has keys.

    Otherwise Diffuse, else the lowest ColorGraph key, else white.

    Diffuse is a required field of every LIGHT, so in TIME mode it must not win over the graph.
    The alpha of a graph key is its brightness (flicker); it is 1 for Diffuse.
    """
    keys = graph_keys(data)
    if mode == MODE_TIME and keys:
        colour = sample_color_graph(keys, t)
    else:
        colour = _diffuse_rgba(data)
        if colour is None:
            colour = sample_color_graph(keys, None)
    return (1.0, 1.0, 1.0, 1.0) if colour is None else colour


def _light_range(obj: Any) -> float:
    """The live range: the native cutoff distance when in use (Range is native-backed), else the Range field."""
    if obj.data.use_custom_distance:
        return float(obj.data.cutoff_distance)
    return float(get_scalar(obj.anno.element.fields, "Range", 1.0) or 0.0)


def refresh_light(obj: Any, scene: Any | None = None) -> None:
    """Recompute colour, energy and shadows from the element data; no-op for anything but a LIGHT object."""
    if obj is None or obj.type != "LIGHT" or obj.data is None or obj.anno.kind != kinds.LIGHT:
        return
    scene = scene or bpy.context.scene
    project = scene.anno_project
    element = obj.anno.element
    r, g, b, brightness = light_rgba(element, str(project.light_preview_mode), float(project.light_preview_t))
    obj.data.color = (r, g, b)
    obj.data.energy = _WATTS_PER_SQUARED_RANGE * _light_range(obj) ** 2 * max(0.0, brightness)
    # Lights often sit inside their lamp mesh and rely on CastShadows = 0 to shine through it.
    obj.data.use_shadow = bool(get_scalar(element.fields, "CastShadows", 1))


def refresh_all_lights(scene: Any) -> None:
    """Refresh every LIGHT object in the file; one failing light is logged and skipped."""
    for obj in bpy.data.objects:
        try:
            refresh_light(obj, scene)
        except Exception:
            log.exception("light colour refresh failed for %s", obj.name)
