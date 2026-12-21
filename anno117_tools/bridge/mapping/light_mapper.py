"""LightMapper: LIGHT parts as Blender point/spot lights."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import bpy

from ...core.domain.element import Element, FieldValue
from .. import kinds
from .light_color import refresh_light
from .part_mapper import asset_root_of
from .transform_binding import apply_transform, extract_transform

if TYPE_CHECKING:
    from .build_context import BuildContext
    from .extract_context import ExtractContext

# ASSUMPTION (unverified against the engine): Type 2 is a spot light, every other value a point light.
SPOT_TYPE = 2
_TOL = 1e-5


def _floats(element: Element, key: str, n: int, default: float) -> list[float]:
    value = element.value(key)
    out = [default] * n
    if isinstance(value, tuple):
        for i, c in enumerate(value[:n]):
            if c is not None:
                out[i] = float(c)
    return out


def _num(element: Element, key: str, default: float) -> float:
    value = element.value(key)
    return float(value) if isinstance(value, (int, float)) else default


class LightMapper:
    """Maps Range -> cutoff distance, Phi -> spot size (spots only).

    Diffuse stays an element field edited in the sidebar; the light colour is derived from it (or the ColorGraph,
    see light_color), as are the preview energy and shadows; none of them is read back on export.
    """

    kind: str = kinds.LIGHT
    spec_names: tuple[str, ...] = ("LIGHT",)
    native_fields: frozenset[str] = frozenset({"Range", "Phi"})
    object_lists: tuple[str, ...] = ()

    def build(self, element: Element, parent: bpy.types.Object, ctx: BuildContext) -> bpy.types.Object:
        spot = element.value("Type") == SPOT_TYPE
        name = element.value("Name")
        base = name if isinstance(name, str) and name else "LIGHT"
        light = bpy.data.lights.new(ctx.unique_name(base), "SPOT" if spot else "POINT")
        ctx.track(light)
        if element.field("Range") is not None:
            light.use_custom_distance = True
            light.cutoff_distance = _num(element, "Range", 1.0)
        if spot and element.field("Phi") is not None:
            light.spot_size = min(max(_num(element, "Phi", 0.8), 0.0175), math.pi)
        obj = bpy.data.objects.new(ctx.unique_name(base), light)
        ctx.link(obj)
        obj.parent = parent
        obj.anno.kind = self.kind
        ctx.store(element, obj.anno.element)
        refresh_light(obj)
        apply_transform(obj, element, asset_root_of(parent), ctx)
        return obj

    def extract(self, obj: bpy.types.Object, ctx: ExtractContext) -> Element:
        element = ctx.load(obj.anno.element)
        light = obj.data
        if light is not None:
            # Diffuse and ColorGraph live in the element (sidebar); light.color is display only.
            if light.use_custom_distance and abs(_num(element, "Range", 0.0) - light.cutoff_distance) > _TOL:
                element = element.with_field(FieldValue("Range", float(light.cutoff_distance)))
            if light.type == "SPOT" and abs(_num(element, "Phi", 0.0) - light.spot_size) > _TOL:
                element = element.with_field(FieldValue("Phi", float(light.spot_size)))
        return extract_transform(obj, element, asset_root_of(obj), ctx)


MAPPERS: tuple[LightMapper, ...] = (LightMapper(),)
