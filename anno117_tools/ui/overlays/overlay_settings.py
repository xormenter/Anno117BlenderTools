"""Scene toggles for the viewport aids (gizmos and overlays), attached as ``Scene.anno_overlays``.

EXCEPTION to "properties live in bridge/properties" : this small PropertyGroup is registered here and attached to
the scene in ``register_extra`` (removed in ``unregister_extra``). All but the dummy names default to on; use
``overlay_enabled`` which also answers True when the property is missing (e.g. before registration).
"""

from __future__ import annotations

import logging
from typing import Any

import bpy
from bpy.props import BoolProperty, PointerProperty

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 0

TOGGLE_NAMES: tuple[str, ...] = (
    "show_dummy_extents",
    "show_dummy_orientation",
    "show_dummy_pick_handles",
    "show_dummy_names",
    "show_decal_plane",
    "show_light_range",
    "show_blocker_grid",
    "show_incident_dummies",
)


class AnnoOverlaySettings(bpy.types.PropertyGroup):
    """Which Anno viewport aids are drawn."""

    show_dummy_extents: BoolProperty(name="Dummy extents", default=True)  # type: ignore[valid-type]
    show_dummy_orientation: BoolProperty(name="Dummy front/up", default=True)  # type: ignore[valid-type]
    show_dummy_pick_handles: BoolProperty(name="Dummy click handles", default=True)  # type: ignore[valid-type]
    show_dummy_names: BoolProperty(name="Dummy names", default=False)  # type: ignore[valid-type]
    show_decal_plane: BoolProperty(name="Decal plane", default=True)  # type: ignore[valid-type]
    show_light_range: BoolProperty(name="Light range", default=True)  # type: ignore[valid-type]
    show_blocker_grid: BoolProperty(name="Blocker grid", default=True)  # type: ignore[valid-type]
    show_incident_dummies: BoolProperty(name="Incident dummy direction", default=True)  # type: ignore[valid-type]


def overlay_enabled(scene: Any, name: str) -> bool:
    """True when toggle ``name`` is on for ``scene`` (True when settings or scene are unavailable)."""
    settings = getattr(scene, "anno_overlays", None)
    if settings is None:
        return True
    return bool(getattr(settings, name, True))


def register_extra() -> None:
    """Attach ``Scene.anno_overlays``."""
    bpy.types.Scene.anno_overlays = PointerProperty(type=AnnoOverlaySettings)  # type: ignore[attr-defined]


def unregister_extra() -> None:
    """Remove ``Scene.anno_overlays`` (safe when missing)."""
    if hasattr(bpy.types.Scene, "anno_overlays"):
        del bpy.types.Scene.anno_overlays


BPY_CLASSES = (AnnoOverlaySettings,)
