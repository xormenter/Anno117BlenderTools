"""Operators for the MeshHeightmap grid: fit it to the build blocker, clear its heights."""

from __future__ import annotations

import logging
from typing import Any

import bpy
from bpy.props import EnumProperty, FloatProperty, FloatVectorProperty

from ...bridge.mapping.info_heightmap_mapper import is_heightmap_object, is_readonly, read_heightmap, write_heightmap
from ...core.domain.heightmap_grid import current_margin, fit_heightmap
from .feedback_area import blocker_bounds

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 30
READONLY_MSG = "This heightmap has content the mesh cannot represent; it cannot be resized or cleared"


def _active(context: Any) -> Any:
    obj = context.active_object
    return obj if is_heightmap_object(obj) else None


class ANNO_OT_heightmap_fit_blocker(bpy.types.Operator):
    """Resize the heightmap to the asset's build blocker plus a margin. Start position, width and height are \
derived; existing heights are kept"""

    bl_idname = "anno.heightmap_fit_blocker"
    bl_label = "Fit to Build Blocker"
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    margin: FloatProperty(name="Margin", min=0.0, max=50.0, step=25, precision=2, unit="LENGTH", default=0.0)
    step: FloatVectorProperty(
        name="Step Size",
        description="Distance between points along X and Z (defaults to the current step)",
        size=2,
        min=0.05,
        max=50.0,
        precision=3,
        default=(1.0, 1.0),
    )
    fill: EnumProperty(
        name="New Points",
        description="Height of points outside the old grid",
        items=(
            ("ZERO", "Zero", "New points start at height 0"),
            ("EDGE", "Nearest Edge", "New points copy the nearest edge height of the old grid"),
        ),
        default="ZERO",
    )

    @classmethod
    def poll(cls, context: Any) -> bool:
        return _active(context) is not None

    def _check(self, obj: Any) -> tuple[float, float, float, float] | None:
        if is_readonly(obj):
            self.report({"WARNING"}, READONLY_MSG)
            return None
        bounds = blocker_bounds(obj)
        if bounds is None:
            self.report({"WARNING"}, "This asset has no build blocker")
        return bounds

    def invoke(self, context: Any, event: Any) -> set[str]:
        obj = _active(context)
        bounds = self._check(obj)
        if bounds is None:
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        try:
            grid = read_heightmap(obj)
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.step = grid.step
        self.margin = current_margin(grid, bounds)
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context: Any) -> set[str]:
        obj = _active(context)
        bounds = self._check(obj)
        if bounds is None:
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        try:
            old = read_heightmap(obj)
            new = fit_heightmap(old, bounds, self.margin, (float(self.step[0]), float(self.step[1])), self.fill)
            write_heightmap(obj, new)
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        except Exception:
            log.exception("heightmap resize of %s failed", obj.name)
            self.report({"ERROR"}, "Resizing the heightmap failed, see the log")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Heightmap is now {new.width} x {new.height} points")
        return {"FINISHED"}


class ANNO_OT_heightmap_clear(bpy.types.Operator):
    """Set every height of the heightmap to 0 (size and position stay)"""

    bl_idname = "anno.heightmap_clear"
    bl_label = "Clear Heights"
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    @classmethod
    def poll(cls, context: Any) -> bool:
        return _active(context) is not None

    def invoke(self, context: Any, event: Any) -> set[str]:
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context: Any) -> set[str]:
        obj = _active(context)
        if is_readonly(obj):
            self.report({"WARNING"}, READONLY_MSG)
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        try:
            write_heightmap(obj, read_heightmap(obj).cleared())
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        except Exception:
            log.exception("clearing heightmap %s failed", obj.name)
            self.report({"ERROR"}, "Clearing the heightmap failed, see the log")
            return {"CANCELLED"}
        return {"FINISHED"}


BPY_CLASSES = (ANNO_OT_heightmap_fit_blocker, ANNO_OT_heightmap_clear)
