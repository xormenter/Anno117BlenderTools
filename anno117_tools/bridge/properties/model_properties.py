"""AnnoModelProperties: LOD list and skinning flag of a model object (docs/architecture.md)."""

from __future__ import annotations

import bpy
from bpy.props import BoolProperty, CollectionProperty, IntProperty

from .list_selection import on_active_clip
from .lod_item import AnnoLodItem


def _on_lod_index(self: object, context: object) -> None:
    from ..services.lod_service import on_lod_index  # lazy: services import the property modules

    on_lod_index(self, context)


class AnnoModelProperties(bpy.types.PropertyGroup):
    __annotations__ = {
        "lods": CollectionProperty(name="LODs", type=AnnoLodItem),
        "active_lod": IntProperty(name="Active LOD", description="The LOD level the model shows", default=0),
        "lod_index": IntProperty(
            name="LOD List Index",
            description="Row picked in the LOD list; picking a row loads and shows that LOD (UI only)",
            default=0,
            update=_on_lod_index,
        ),
        "skinned": BoolProperty(name="Skinned", default=False),
        "active_clip": IntProperty(
            name="Clip List Index",
            description="Index into the sub-elements of the clip picked in the Animations list (UI only)",
            default=-1,
            update=on_active_clip,
        ),
    }


BPY_CLASSES = (AnnoModelProperties,)
REGISTER_PRIORITY = 7
