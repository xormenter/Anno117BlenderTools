"""ANNO_PT_simulation: the feedback simulation controls, a sub-panel of Feedback."""

from __future__ import annotations

import logging
from typing import Any, ClassVar

import bpy

from ...bridge.error_log import report_error
from ...bridge.feedback.feedback_nodes import find_feedback_group
from ...bridge.feedback.feedback_services import cached_result
from .panel_helpers import draw_operator, find_asset_root

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 51  # after its parent ANNO_PT_feedback


def window_text(result: Any) -> str:
    """``"Window 84 s (longest round: config 0 · actor 2)"`` of a SimResult; empty without one."""
    if result is None:
        return ""
    config, actor = result.longest
    text = f"Window {result.window:.0f} s"
    return text if config < 0 else f"{text} (longest round: config {config} · actor {actor})"


def draw_simulation(layout: Any, root: Any) -> None:
    """Draw the preview controls of the asset root."""
    props = root.anno_feedback_preview
    layout.prop(props, "show", toggle=True, icon="PLAY")
    col = layout.column()
    col.enabled = bool(props.show)
    col.prop(props, "loop")
    row = col.row(align=True)
    row.prop(props, "seed")
    draw_operator(row, "anno.feedback_preview_reroll", text="Reroll", icon="FILE_REFRESH")
    row = col.row(align=True)
    row.prop(props, "window_auto", text="Auto")
    sub = row.row(align=True)
    sub.enabled = not props.window_auto
    sub.prop(props, "window_seconds", text="")
    row = col.row(align=True)
    draw_operator(row, "anno.feedback_preview_extend", text="Extend", icon="ADD")
    draw_operator(row, "anno.feedback_preview_fit_range", text="Fit Range", icon="FULLSCREEN_ENTER")
    label = window_text(cached_result(root))
    if label:
        col.label(text=label)
    row = col.row(align=True)
    row.prop(props, "animate")
    row.prop(props, "unit_lod", text="")
    row = col.row(align=True)
    row.prop(props, "show_props")
    row.prop(props, "sequence_fallback", text="Fallback")
    col.prop(props, "simple_materials")
    col.prop(props, "roll_create_chance")
    col.prop(props, "show_lanes", text="Show Lanes in Timeline")
    draw_operator(layout, "anno.feedback_preview_clear", text="Clear Simulation", icon="TRASH")


class ANNO_PT_simulation(bpy.types.Panel):
    bl_idname = "ANNO_PT_simulation"
    bl_label = "Simulation"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Anno Animation"
    bl_parent_id = "ANNO_PT_feedback"
    bl_order = 0
    bl_options: ClassVar[set[str]] = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context: Any) -> bool:
        """The parent's rule: the active object belongs to an asset with a Feedback group."""
        try:
            return find_feedback_group(getattr(context, "active_object", None)) is not None
        except Exception:
            log.exception("simulation panel poll failed")
            return False

    def draw(self, context: Any) -> None:
        """Draw the controls."""
        try:
            root = find_asset_root(context.active_object)
            if root is not None:
                draw_simulation(self.layout, root)
        except Exception:
            report_error("simulation panel failed to draw", once=True, logger=log)
            self.layout.label(text="Simulation panel failed, see the log", icon="ERROR")


BPY_CLASSES = (ANNO_PT_simulation,)
