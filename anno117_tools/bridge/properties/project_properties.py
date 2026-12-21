"""AnnoProjectProperties: Scene.anno_project, project-wide state and the issue list (docs/architecture.md)."""

from __future__ import annotations

import logging

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    StringProperty,
)

from .issue_item import AnnoIssueItem

log = logging.getLogger(__name__)


def _refresh_lights(self: bpy.types.PropertyGroup, context: bpy.types.Context) -> None:
    """Update callback of the light preview settings: recolour every light."""
    try:
        from ..mapping.light_color import refresh_all_lights

        refresh_all_lights(context.scene)
    except Exception:
        log.exception("light preview update failed")


class AnnoProjectProperties(bpy.types.PropertyGroup):
    __annotations__ = {
        "light_preview_mode": EnumProperty(
            name="Light Colors",
            items=(
                ("DEFAULT", "Default", "Lights without Diffuse show the first key of their ColorGraph"),
                ("TIME", "Time", "Lights without Diffuse show their ColorGraph at the preview time"),
            ),
            default="DEFAULT",
            update=_refresh_lights,
        ),
        "light_preview_t": FloatProperty(
            name="Time", min=0.0, max=1.0, default=0.0, update=_refresh_lights, description="ColorGraph time t"
        ),
        "mod_root": StringProperty(name="Mod Root", default="", subtype="DIR_PATH"),
        # mod folders that imported files came from, besides mod_root; one path per line, read but never written
        "source_roots": StringProperty(name="Source Mods", default=""),
        "night_preview": BoolProperty(name="Night Preview", default=False),
        "player_color": FloatVectorProperty(
            name="Player Color",
            size=3,
            subtype="COLOR",
            min=0.0,
            max=1.0,
            default=(1.0, 1.0, 1.0),
            description="Colour of the player-dyed (mask) regions in the material preview",
        ),
        "issues": CollectionProperty(name="Issues", type=AnnoIssueItem),
        "active_issue": IntProperty(name="Active Issue", default=-1),
    }


BPY_CLASSES = (AnnoProjectProperties,)
REGISTER_PRIORITY = 10
