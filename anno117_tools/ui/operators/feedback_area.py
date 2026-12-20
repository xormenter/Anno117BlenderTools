"""Operators for the FeedbackArea grids: edit cells, switch layer, fit the grid to the build blocker, derive AQ."""

from __future__ import annotations

import logging
from typing import Any

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty

from ...bridge import kinds
from ...bridge.mapping.info_feedback_area_mapper import (
    ACTIVE_SLOT,
    LAYER_PROP,
    aq_child,
    element_object,
    is_grid_object,
    read_grid,
    write_grid,
)
from ...bridge.mapping.part_mapper import asset_root_of
from ...core.domain.feedback_grid import DERIVE_THRESHOLD, current_margin, derive_aq, fit_to_bounds

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 30
BLOCKER_SPEC = "IFO_BuildBlocker"


def _active_grid(context: Any) -> Any:
    obj = context.active_object
    return obj if is_grid_object(obj) else None


def blocker_bounds(obj: bpy.types.Object) -> tuple[float, float, float, float] | None:
    """(min_x, min_z, max_x, max_z) in asset space of all build blockers of the object's asset."""
    root = asset_root_of(obj)
    to_local = root.matrix_world.inverted()
    xs: list[float] = []
    zs: list[float] = []
    for other in root.children_recursive:
        if other.type != "MESH" or str(other.anno.kind) != kinds.IFO_POLYGON:
            continue
        if str(other.anno.element.spec) != BLOCKER_SPEC:
            continue
        matrix = to_local @ other.matrix_world
        for v in other.data.vertices:
            p = matrix @ v.co
            xs.append(p.x)
            zs.append(p.y)
    if not xs:
        return None
    return (min(xs), min(zs), max(xs), max(zs))


def _show_only(context: Any, target: bpy.types.Object, other: bpy.types.Object | None) -> None:
    if context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    if other is not None:
        other.hide_set(True)
    target.hide_set(False)
    for selected in context.selected_objects:
        selected.select_set(False)
    target.select_set(True)
    context.view_layer.objects.active = target


class ANNO_OT_feedback_edit_cells(bpy.types.Operator):
    """Edit the cells of this layer: select faces (click, or C to paint a selection), then Activate / Deactivate"""

    bl_idname = "anno.feedback_edit_cells"
    bl_label = "Edit Cells"
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    layer: EnumProperty(name="Layer", items=(("XZ", "Normal (XZ)", ""), ("AQ", "45° (AQ)", "")), default="XZ")

    @classmethod
    def poll(cls, context: Any) -> bool:
        return element_object(context.active_object) is not None

    def execute(self, context: Any) -> set[str]:
        xz = element_object(context.active_object)
        aq = aq_child(xz)
        target, other = (xz, aq) if self.layer == "XZ" else (aq, xz)
        if target is None:
            self.report({"WARNING"}, "This feedback area has no AQ layer")
            return {"CANCELLED"}
        _show_only(context, target, other)
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_mode(type="FACE")
        bpy.ops.mesh.select_all(action="DESELECT")
        return {"FINISHED"}


class ANNO_OT_feedback_set_cells(bpy.types.Operator):
    """Make the selected cells active (part of the feedback area) or inactive"""

    bl_idname = "anno.feedback_set_cells"
    bl_label = "Set Cells"
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    active: BoolProperty(name="Active", default=True)
    scope: EnumProperty(
        name="Cells",
        items=(("SELECTED", "Selected", ""), ("ALL", "All", ""), ("INVERT", "Invert All", "")),
        default="SELECTED",
    )

    @classmethod
    def poll(cls, context: Any) -> bool:
        obj = _active_grid(context)
        return obj is not None and obj.mode == "EDIT"

    def execute(self, context: Any) -> set[str]:
        obj = context.active_object
        bm = bmesh.from_edit_mesh(obj.data)
        slot = ACTIVE_SLOT if self.active else 0
        count = 0
        for face in bm.faces:
            if self.scope == "INVERT":
                face.material_index = 0 if face.material_index == ACTIVE_SLOT else ACTIVE_SLOT
                count += 1
            elif self.scope == "ALL" or face.select:
                face.material_index = slot
                count += 1
        bmesh.update_edit_mesh(obj.data)
        if count == 0:
            self.report({"INFO"}, "No cells selected: click faces or press C and drag to select some")
        return {"FINISHED"}


class ANNO_OT_feedback_fit_blocker(bpy.types.Operator):
    """Resize the XZ grid to the asset's build blocker plus a margin (in metres), then optionally re-derive AQ"""

    bl_idname = "anno.feedback_fit_blocker"
    bl_label = "Fit to Build Blocker"
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    margin: FloatProperty(name="Margin", min=0.0, max=50.0, step=25, precision=2, unit="LENGTH", default=0.0)
    fill: BoolProperty(name="Fill Grid", description="Make every cell active (else keep the cells where they are)")
    derive: BoolProperty(name="Re-derive AQ", description="Rebuild the 45° layer from the new XZ grid", default=True)

    @classmethod
    def poll(cls, context: Any) -> bool:
        return element_object(context.active_object) is not None

    def invoke(self, context: Any, event: Any) -> set[str]:
        xz = element_object(context.active_object)
        bounds = blocker_bounds(xz)
        if bounds is None:
            self.report({"WARNING"}, "This asset has no build blocker")
            return {"CANCELLED"}
        grid, _ = read_grid(xz)
        self.margin = current_margin(grid, bounds)
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context: Any) -> set[str]:
        xz = element_object(context.active_object)
        bounds = blocker_bounds(xz)
        if bounds is None:
            self.report({"WARNING"}, "This asset has no build blocker")
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        grid, _ = read_grid(xz)
        new = fit_to_bounds(grid, bounds, self.margin, self.fill)
        write_grid(xz, new)
        aq = aq_child(xz)
        if self.derive and aq is not None:
            write_grid(aq, derive_aq(new))
        self.report({"INFO"}, f"XZ grid is now {new.cols} x {new.rows} cells")
        return {"FINISHED"}


class ANNO_OT_feedback_derive_aq(bpy.types.Operator):
    """Rebuild the 45° (AQ) layer from the normal (XZ) layer. An estimate: check and touch it up afterwards"""

    bl_idname = "anno.feedback_derive_aq"
    bl_label = "Derive AQ from XZ"
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    threshold: FloatProperty(
        name="Coverage",
        description="How much of a 45° cell the rotated footprint must cover to make it active",
        min=0.01,
        max=1.0,
        default=DERIVE_THRESHOLD,
        subtype="FACTOR",
    )
    scale: FloatProperty(
        name="Scale",
        description="Grow the footprint before rotating: the game enlarges many buildings slightly at 45°",
        min=0.5,
        max=2.0,
        default=1.0,
    )

    @classmethod
    def poll(cls, context: Any) -> bool:
        xz = element_object(context.active_object)
        return xz is not None and aq_child(xz) is not None

    def execute(self, context: Any) -> set[str]:
        xz = element_object(context.active_object)
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        grid, _ = read_grid(xz)
        aq = aq_child(xz)
        write_grid(aq, derive_aq(grid, self.threshold, scale=self.scale))
        _show_only(context, aq, xz)
        return {"FINISHED"}


def cell_counts(obj: bpy.types.Object) -> tuple[int, int]:
    """(active, total) cells of a grid object (reads the edit mesh in Edit Mode)."""
    if obj.mode == "EDIT":
        bm = bmesh.from_edit_mesh(obj.data)
        return sum(1 for f in bm.faces if f.material_index == ACTIVE_SLOT), len(bm.faces)
    polys = obj.data.polygons
    return sum(1 for p in polys if p.material_index == ACTIVE_SLOT), len(polys)


def layer_of(obj: bpy.types.Object) -> str:
    """'XZ' or 'AQ'."""
    return str(obj.get(LAYER_PROP, ""))


BPY_CLASSES = (
    ANNO_OT_feedback_edit_cells,
    ANNO_OT_feedback_set_cells,
    ANNO_OT_feedback_fit_blocker,
    ANNO_OT_feedback_derive_aq,
)
