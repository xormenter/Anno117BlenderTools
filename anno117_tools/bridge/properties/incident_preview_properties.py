"""Object.anno_incident_preview: which incident effect configuration the preview shows on an asset root.

Attached in ``register_extra``. Update callbacks only schedule the rebuild.
"""

from __future__ import annotations

import logging
from typing import Any

import bpy
from bpy.props import BoolProperty, FloatProperty, IntProperty

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 5
DEFAULT_EFFECT = 23870  # Infection Fire


def _rebuild(self: bpy.types.PropertyGroup, _context: Any) -> None:
    try:
        from ..incidents.incident_driver import schedule_rebuild

        schedule_rebuild(self.id_data.name)
    except Exception:
        log.exception("incident preview rebuild could not be scheduled")


class AnnoIncidentPreviewProperties(bpy.types.PropertyGroup):
    show: BoolProperty(  # type: ignore[valid-type]
        name="Show Incident",
        description="Show the chosen incident effect on this asset",
        default=False,
        update=_rebuild,
    )
    effect_guid: IntProperty(  # type: ignore[valid-type]
        name="Effect",
        description="GUID of the effect configuration to preview",
        default=DEFAULT_EFFECT,
        update=_rebuild,
    )
    every_dummy: BoolProperty(  # type: ignore[valid-type]
        name="All Dummies",
        description="Put each item on every matching dummy. Off: a random Amount of them, as in the game",
        default=True,
        update=_rebuild,
    )
    seed: IntProperty(  # type: ignore[valid-type]
        name="Seed", description="Random seed of the dummy and cfg choice", default=1, update=_rebuild
    )
    auto_size: BoolProperty(  # type: ignore[valid-type]
        name="Auto Size",
        description="Scale the amounts by the build-blocker area. Off: use the size factor",
        default=True,
        update=_rebuild,
    )
    size_factor: FloatProperty(  # type: ignore[valid-type]
        name="Size Factor",
        description="0 = smallest building (Amount Min), 1 = big building (Amount Max), for size-scaled items",
        min=0.0,
        max=1.0,
        default=0.5,
        subtype="FACTOR",
        update=_rebuild,
    )


BPY_CLASSES = (AnnoIncidentPreviewProperties,)


def register_extra() -> None:
    bpy.types.Object.anno_incident_preview = bpy.props.PointerProperty(type=AnnoIncidentPreviewProperties)  # type: ignore[attr-defined]


def unregister_extra() -> None:
    if hasattr(bpy.types.Object, "anno_incident_preview"):
        del bpy.types.Object.anno_incident_preview
