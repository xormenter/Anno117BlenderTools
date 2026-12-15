"""Object.anno_feedback_preview: settings and saved preview-range state of the feedback preview.

Attached to the asset root in ``register_extra`` (like ``Scene.anno_library``). Update callbacks only schedule work.
"""

from __future__ import annotations

import logging
from typing import Any

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty

from .feedback_hidden_item import AnnoFeedbackHiddenItem

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 5


def _show_changed(self: bpy.types.PropertyGroup, context: Any) -> None:
    try:
        from ..feedback.actor_driver import schedule_show

        schedule_show(self.id_data)
    except Exception:
        log.exception("feedback preview toggle failed")


def _materials_changed(self: bpy.types.PropertyGroup, _context: Any) -> None:
    try:
        from ..feedback.actor_driver import schedule_materials

        schedule_materials(self.id_data)
    except Exception:
        log.exception("feedback preview materials could not be scheduled")


def _resim(self: bpy.types.PropertyGroup, _context: Any) -> None:
    try:
        from ..feedback.actor_driver import schedule_resim

        schedule_resim(self.id_data)
    except Exception:
        log.exception("feedback preview re-sim could not be scheduled")


class AnnoFeedbackPreviewProperties(bpy.types.PropertyGroup):
    show: BoolProperty(name="Show Feedback", default=False, update=_show_changed)  # type: ignore[valid-type]
    seed: IntProperty(name="Seed", default=1, update=_resim)  # type: ignore[valid-type]
    loop: IntProperty(name="Loop", min=0, default=0, update=_resim)  # type: ignore[valid-type]
    hidden: CollectionProperty(type=AnnoFeedbackHiddenItem)  # type: ignore[valid-type]
    window_auto: BoolProperty(name="Auto Window", default=True, update=_resim)  # type: ignore[valid-type]
    window_seconds: FloatProperty(name="Window", min=1.0, default=60.0, subtype="TIME_ABSOLUTE", update=_resim)  # type: ignore[valid-type]
    roll_create_chance: BoolProperty(name="Roll Create Chance", default=False, update=_resim)  # type: ignore[valid-type]
    show_lanes: BoolProperty(name="Show Lanes", default=False)  # type: ignore[valid-type]
    animate: BoolProperty(
        name="Animate Units",
        description="Play the unit animations. Off: units glide along their paths in one pose, which plays much faster",
        default=False,
        update=_resim,
    )  # type: ignore[valid-type]
    show_props: BoolProperty(
        name="Props",
        description="Tools and goods the units carry. Off plays faster with many units",
        default=True,
        update=_resim,
    )  # type: ignore[valid-type]
    simple_materials: BoolProperty(
        name="Simple Materials",
        description=(
            "Units get a plain material (diffuse texture and dye colours) instead of the full Anno preview: "
            "Material Preview plays much faster. Off: the full materials, with normal maps, metal and gloss"
        ),
        default=True,
        update=_materials_changed,
    )  # type: ignore[valid-type]
    sequence_fallback: BoolProperty(
        name="Sequence Fallback",
        description=(
            "When a unit has no sequence for the requested animation, play its closest one (same action info, "
            "else an idle). Off: only the exact sequence of the feedback file, as written"
        ),
        default=False,
        update=_resim,
    )  # type: ignore[valid-type]
    unit_lod: EnumProperty(
        name="Unit Detail",
        description="Mesh detail (LOD) of the preview units",
        items=(
            ("LOW", "Low", "The lowest LOD of each unit (fastest)"),
            ("MEDIUM", "Medium", "LOD 1"),
            ("HIGH", "High", "LOD 0, as in close-ups"),
        ),
        default="HIGH",
        update=_resim,
    )  # type: ignore[valid-type]
    lanes_config_filter: IntProperty(name="Config Filter", min=-1, default=-1)  # type: ignore[valid-type]  # -1 = all
    window_used: FloatProperty(name="Window Used", default=0.0)  # type: ignore[valid-type]
    # Saved preview range (restored when the preview is switched off).
    range_saved: BoolProperty(default=False)  # type: ignore[valid-type]
    range_use: BoolProperty(default=False)  # type: ignore[valid-type]
    range_start: IntProperty(default=1)  # type: ignore[valid-type]
    range_end: IntProperty(default=250)  # type: ignore[valid-type]
    range_synced: BoolProperty(default=True)  # type: ignore[valid-type]
    range_last_start: IntProperty(default=0)  # type: ignore[valid-type]
    range_last_end: IntProperty(default=0)  # type: ignore[valid-type]


BPY_CLASSES = (AnnoFeedbackPreviewProperties,)


def register_extra() -> None:
    bpy.types.Object.anno_feedback_preview = bpy.props.PointerProperty(type=AnnoFeedbackPreviewProperties)  # type: ignore[attr-defined]


def unregister_extra() -> None:
    if hasattr(bpy.types.Object, "anno_feedback_preview"):
        del bpy.types.Object.anno_feedback_preview
