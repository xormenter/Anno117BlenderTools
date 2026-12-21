"""ANNO_PT_particle: the editable values of the active particle effect's .rdp, a sub-panel of Element (18)."""

from __future__ import annotations

import logging
from typing import Any

import bpy

from ...bridge.error_log import report_error
from ...bridge.particles.heat_haze import can_refract, shows_haze
from ...bridge.particles.particle_editing import is_modified
from .panel_helpers import draw_operator

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 51  # after its parent ANNO_PT_element


class ANNO_PT_particle(bpy.types.Panel):
    bl_idname = "ANNO_PT_particle"
    bl_label = "Particle"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Anno"
    bl_parent_id = "ANNO_PT_element"
    bl_order = 0

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        """Shown for a particle effect whose .rdp is loaded for editing."""
        try:
            obj = getattr(context, "active_object", None)
            return obj is not None and bool(obj.anno.particle.initialized)
        except Exception:
            log.exception("particle panel poll failed")
            return False

    def draw(self, context: bpy.types.Context) -> None:
        """Source file, unsaved note, Heat Haze, Timing, Whole Effect, Texture, materials, Save .rdp / Revert."""
        layout = self.layout
        try:
            obj = context.active_object
            edit = obj.anno.particle
            layout.label(text=str(edit.source).rsplit("/", 1)[-1], icon="PARTICLES")
            if is_modified(obj, context):
                layout.label(text="Unsaved: Save .rdp to keep the changes", icon="ERROR")

            if shows_haze(obj):
                column = layout.column(align=True)
                column.label(text="Heat Haze")
                draw_operator(
                    column, "anno.toggle_heat_haze", text="Distort (Raytracing)", depress=can_refract(context.scene)
                )

            column = layout.column(align=True)
            column.label(text="Timing")
            column.prop(edit, "frame_time")
            column.prop(edit, "looped")

            column = layout.column(align=True)
            column.label(text="Whole Effect")
            column.prop(edit, "size")
            column.prop(edit, "spread")
            column.prop(edit, "offset")
            column.prop(edit, "tint")

            column = layout.column(align=True)
            column.label(text="Texture")
            column.prop(edit, "texture", text="")
            for index, item in enumerate(edit.materials):
                _draw_material(layout, obj.name, index, item)

            row = layout.row(align=True)
            draw_operator(row, "anno.export_rdp", text="Save .rdp", icon="FILE_TICK")
            draw_operator(row, "anno.reset_particle_edit", text="Revert", icon="LOOP_BACK")
        except Exception:
            report_error("particle panel failed to draw", once=True, logger=log)
            layout.label(text="Particle panel failed, see the log", icon="ERROR")


def _draw_material(layout: Any, owner: str, index: int, item: Any) -> None:
    """One collapsible section per material of the effect."""
    header, body = layout.panel(f"anno_particle_mat_{owner}_{index}", default_closed=index > 0)
    header.label(text=f"Particle Material {index + 1}")
    if body is None:
        return
    column = body.column(align=True)
    column.prop(item, "additive")
    column.prop(item, "view_aligned")
    column.prop(item, "color_boost")
    if item.has_texture:
        column.prop(item, "texture")


BPY_CLASSES = (ANNO_PT_particle,)
