"""Emit direction of every fire/riot/disease ifo dummy: a long arrow for window (Horizontal) dummies, a short stub
for upright ones, in the dummy's category colour. Effects are emitted along the dummy's local Anno X, which is also the
Blender local X of the box Empty (``core/domain/dummy_categories.py`` decides what counts as horizontal)."""

from __future__ import annotations

import logging
import math
from typing import Any

import bpy
from mathutils import Vector

from ...bridge.incidents.incident_dummies import dummy_name, is_ifo_dummy
from ...bridge.mapping.info_colors import DUMMY_COLORS
from ...bridge.session_state import get_session
from ...core.domain.dummy_categories import HORIZONTAL_MAX_TILT_DEG, incident_category
from .overlay_settings import overlay_enabled

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 60
WINDOW_LENGTH = 0.6
UP_LENGTH = 0.25
LINE_WIDTH = 3.0
_NAME = "incident_dummies"

Point = tuple[float, float, float]


def arrow_segments(origin: Point, direction: Point, length: float) -> list[Point]:
    """Line pairs of an arrow from ``origin`` along the unit vector ``direction``."""
    o, d = Vector(origin), Vector(direction)
    side = d.orthogonal().normalized() * (length * 0.15)
    tip = o + d * length
    back = tip - d * (length * 0.3)
    pairs = [o, tip, tip, back + side, tip, back - side]
    return [(p.x, p.y, p.z) for p in pairs]


def emit_frame(obj: Any) -> tuple[Point, Point, bool]:
    """World origin, unit emit direction and whether it counts as horizontal (tilt from the world XY plane)."""
    direction = (obj.matrix_world.to_3x3().normalized() @ Vector((1.0, 0.0, 0.0))).normalized()
    t = obj.matrix_world.translation
    tilt = abs(math.degrees(math.asin(max(-1.0, min(1.0, direction.z)))))
    return (t.x, t.y, t.z), (direction.x, direction.y, direction.z), tilt <= HORIZONTAL_MAX_TILT_DEG


def draw_arrows() -> None:
    """Draw callback (POST_VIEW). Never raises."""
    try:
        context = bpy.context
        if not overlay_enabled(context.scene, "show_incident_dummies"):
            return
        import gpu
        from gpu_extras.batch import batch_for_shader

        used: list[tuple[Any, str]] = []
        for obj in context.visible_objects:
            if obj.type != "EMPTY" or not is_ifo_dummy(obj):
                continue
            category = incident_category(dummy_name(obj))
            if category is not None:
                used.append((obj, category))
        if not used:
            return
        cache = get_session().incident_markers
        signature = tuple((obj.as_pointer(), tuple(map(tuple, obj.matrix_world)), cat) for obj, cat in used)
        shader = gpu.shader.from_builtin("POLYLINE_FLAT_COLOR")
        batch = cache.get("batch") if cache.get("signature") == signature else None
        if batch is None:
            positions: list[Point] = []
            colors: list[tuple[float, float, float, float]] = []
            for obj, category in used:
                origin, direction, horizontal = emit_frame(obj)
                segments = arrow_segments(origin, direction, WINDOW_LENGTH if horizontal else UP_LENGTH)
                positions += segments
                colors += [DUMMY_COLORS[category]] * len(segments)
            batch = batch_for_shader(shader, "LINES", {"pos": positions, "color": colors})
            cache["batch"], cache["signature"] = batch, signature
        gpu.state.blend_set("ALPHA")
        gpu.state.depth_test_set("LESS_EQUAL")
        shader.bind()
        shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        shader.uniform_float("lineWidth", LINE_WIDTH)
        batch.draw(shader)
        gpu.state.blend_set("NONE")
    except Exception:
        log.exception("incident dummy overlay draw failed")


def register_extra() -> None:
    """Install the draw handler (replacing an earlier one)."""
    unregister_extra()
    get_session().set_draw_handler(_NAME, bpy.types.SpaceView3D, draw_arrows, "POST_VIEW")


def unregister_extra() -> None:
    """Remove the draw handler (safe when none is installed)."""
    get_session().remove_draw_handler(_NAME)


BPY_CLASSES: tuple[type, ...] = ()
