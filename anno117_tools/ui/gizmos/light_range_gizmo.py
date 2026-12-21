"""Gizmo for the active LIGHT: range handle along the light direction and a range sphere (three rings).

Spot cones are Blender's own light gizmos (spot size/blend); this group adds what Blender lacks: the Range
(cutoff distance), which the LightMapper treats as native-backed.
"""

from __future__ import annotations

import logging
import math
from typing import Any, ClassVar

import bpy
from mathutils import Matrix

from ...bridge import kinds
from ...bridge.mapping.light_color import refresh_light
from ..overlays.overlay_settings import overlay_enabled

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 60
_MIN_RANGE = 0.01
DEFAULT_RANGE = 10.0


def light_gizmo_poll(context: Any) -> bool:
    """True when the active object is an Anno LIGHT with light data and the toggle is on."""
    try:
        obj = context.active_object
        if obj is None or obj.anno.kind != kinds.LIGHT or obj.type != "LIGHT":
            return False
        return overlay_enabled(context.scene, "show_light_range")
    except Exception:
        log.exception("light gizmo poll failed")
        return False


def light_range(light: Any) -> float:
    """Range to draw: the custom distance when enabled, else ``DEFAULT_RANGE``."""
    if getattr(light, "use_custom_distance", False):
        return max(_MIN_RANGE, float(light.cutoff_distance))
    return DEFAULT_RANGE


class ANNO_GGT_light_range(bpy.types.GizmoGroup):
    """Arrow handle on the cutoff distance plus three rings approximating the range sphere."""

    bl_idname = "ANNO_GGT_light_range"
    bl_label = "Anno light range"
    bl_space_type = "VIEW_3D"
    bl_region_type = "WINDOW"
    bl_options: ClassVar[set[str]] = {"3D", "PERSISTENT"}

    @classmethod
    def poll(cls, context: Any) -> bool:
        """Only for the active LIGHT."""
        return light_gizmo_poll(context)

    def setup(self, context: Any) -> None:
        """Create the handle arrow and the rings."""
        try:
            arrow = self.gizmos.new("GIZMO_GT_arrow_3d")
            arrow.color = (1.0, 0.9, 0.3)
            arrow.alpha = 0.8
            arrow.color_highlight = (1.0, 1.0, 1.0)
            arrow.alpha_highlight = 1.0
            arrow.target_set_handler("offset", get=self._get_range, set=self._set_range)
            self.arrow = arrow
            self.rings = []
            for _ in range(3):
                ring = self.gizmos.new("GIZMO_GT_dial_3d")
                ring.color = (1.0, 0.9, 0.3)
                ring.alpha = 0.35
                ring.hide_select = True
                self.rings.append(ring)
        except Exception:
            log.exception("light gizmo setup failed")

    def refresh(self, context: Any) -> None:
        """Follow the active light and its range."""
        try:
            obj = context.active_object
            base = obj.matrix_world.normalized()
            radius = light_range(obj.data)
            self.arrow.matrix_basis = base @ Matrix.Rotation(math.pi, 4, "X")
            rotations = (
                Matrix.Identity(4),
                Matrix.Rotation(math.pi / 2, 4, "X"),
                Matrix.Rotation(math.pi / 2, 4, "Y"),
            )
            for ring, rotation in zip(self.rings, rotations, strict=True):
                ring.matrix_basis = base @ rotation
                ring.scale_basis = radius
        except Exception:
            log.exception("light gizmo refresh failed")

    def _get_range(self) -> float:
        try:
            return light_range(bpy.context.active_object.data)
        except Exception:
            log.exception("light gizmo read failed")
            return DEFAULT_RANGE

    def _set_range(self, value: float) -> None:
        try:
            obj = bpy.context.active_object
            light = obj.data
            light.use_custom_distance = True
            light.cutoff_distance = max(_MIN_RANGE, float(value))
            refresh_light(obj)  # the preview energy follows the range
        except Exception:
            log.exception("light gizmo write failed")


BPY_CLASSES = (ANNO_GGT_light_range,)
