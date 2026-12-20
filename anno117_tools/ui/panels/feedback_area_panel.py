"""Sidebar panel for the FeedbackArea grids: which layer is shown, cell editing, resize and AQ derivation."""

from __future__ import annotations

import logging
from typing import Any

import bpy

from ...bridge.mapping.info_feedback_area_mapper import aq_child, element_object, is_grid_object
from ..operators.feedback_area import cell_counts, layer_of

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 40


class ANNO_PT_feedback_area(bpy.types.Panel):
    bl_idname = "ANNO_PT_feedback_area"
    bl_label = "Feedback Area"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Anno"
    bl_order = 21

    @classmethod
    def poll(cls, context: Any) -> bool:
        """Shown when either grid of a feedback area is active."""
        return element_object(context.active_object) is not None

    def draw(self, context: Any) -> None:
        layout = self.layout
        try:
            obj = context.active_object
            xz = element_object(obj)
            aq = aq_child(xz)
            current = layer_of(obj)
            active, total = cell_counts(obj)
            name = "Normal (XZ)" if current == "XZ" else "45° rotated (AQ)"
            layout.label(text=f"Showing: {name}", icon="MESH_GRID")
            layout.label(text=f"{active} of {total} cells active")

            row = layout.row(align=True)
            op = row.operator("anno.feedback_edit_cells", text="Edit XZ", depress=current == "XZ")
            op.layer = "XZ"
            sub = row.row(align=True)
            sub.enabled = aq is not None
            op = sub.operator("anno.feedback_edit_cells", text="Edit AQ", depress=current == "AQ")
            op.layer = "AQ"

            box = layout.box()
            if is_grid_object(obj) and obj.mode == "EDIT":
                box.label(text="Click cells, or press C and drag to paint a selection", icon="INFO")
                row = box.row(align=True)
                op = row.operator("anno.feedback_set_cells", text="Activate", icon="ADD")
                op.active, op.scope = True, "SELECTED"
                op = row.operator("anno.feedback_set_cells", text="Deactivate", icon="REMOVE")
                op.active, op.scope = False, "SELECTED"
                row = box.row(align=True)
                op = row.operator("anno.feedback_set_cells", text="All On")
                op.active, op.scope = True, "ALL"
                op = row.operator("anno.feedback_set_cells", text="All Off")
                op.active, op.scope = False, "ALL"
                op = row.operator("anno.feedback_set_cells", text="Invert")
                op.scope = "INVERT"
                box.operator("object.mode_set", text="Finish Editing (back to Object Mode)", icon="CHECKMARK").mode = "OBJECT"
            else:
                box.label(text="Press Edit XZ / Edit AQ to change cells", icon="INFO")

            col = layout.column(align=True)
            col.label(text="Size and 45° layer")
            col.operator("anno.feedback_fit_blocker", icon="FULLSCREEN_ENTER")
            col.operator("anno.feedback_derive_aq", icon="DRIVER_ROTATIONAL_DIFFERENCE")
            if aq is not None:
                col.label(text="Derived AQ is an estimate: check it", icon="ERROR")
        except Exception:
            log.exception("feedback area panel failed to draw")
            layout.label(text="Feedback Area panel failed, see the log", icon="ERROR")


BPY_CLASSES = (ANNO_PT_feedback_area,)
