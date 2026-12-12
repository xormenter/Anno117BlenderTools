"""Front/up marker of every feedback dummy: a long arrow where the feedback unit looks, a short stub for up.

The front is the dummy's local +X (``DUMMY_FRONT_LOCAL``, Blender axes); a ring at the dummy's height shows the ground
plane and its colour the height adaptation (green adapts, orange fixed, blue other). The draw handle is kept in
``SessionState`` so a second ``register_extra`` replaces the first one.
"""

from __future__ import annotations

import logging
import math
from typing import Any

import bpy
from mathutils import Vector

from ...bridge import kinds
from ...bridge.properties.field_access import get_scalar
from ...bridge.session_state import get_session
from ...core.domain.dummy_height import HEIGHT_MODE_ADAPT, HEIGHT_MODE_FIELD, HEIGHT_MODE_FIXED
from .overlay_settings import overlay_enabled

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 60
DUMMY_FRONT_LOCAL = (1.0, 0.0, 0.0)
ARROW_LENGTH = 0.15
UP_LENGTH = 0.08
RING_SEGMENTS = 24
RING_RADIUS = 0.05  # 0.1 m diameter
LINE_WIDTH = 2.0
ACTIVE_ALPHA = 1.0
IDLE_ALPHA = 0.55
COLORS = {HEIGHT_MODE_ADAPT: (0.3, 0.9, 0.4), HEIGHT_MODE_FIXED: (1.0, 0.6, 0.2)}
OTHER_COLOR = (0.4, 0.7, 1.0)
_NAME = "dummy_orientation"

Point = tuple[float, float, float]
# (cos, sin) of the ring's corners, from step 1 round to the start again
_RING = tuple(
    (math.cos(2.0 * math.pi * step / RING_SEGMENTS), math.sin(2.0 * math.pi * step / RING_SEGMENTS))
    for step in range(1, RING_SEGMENTS + 1)
)


def marker_segments(origin: Point, front: Point, up: Point, length: float = ARROW_LENGTH) -> list[Point]:
    """Line-segment end points (pairs): arrow shaft and head along ``front``, a stub along ``up`` and a ground ring.

    ``front`` and ``up`` are unit vectors; the ring lies in the plane perpendicular to ``up``.
    """
    o, f, u = Vector(origin), Vector(front), Vector(up)
    side = u.cross(f)
    tip = o + f * length
    back = tip - f * (length * 0.25)
    wing = length * 0.12
    pairs: list[Vector] = [o, tip, tip, back + side * wing, tip, back - side * wing]
    pairs += [o, o + u * UP_LENGTH]
    previous = o + f * RING_RADIUS
    ring_f, ring_side = f * RING_RADIUS, side * RING_RADIUS
    for cos, sin in _RING:
        current = o + ring_f * cos + ring_side * sin
        pairs += [previous, current]
        previous = current
    return [(p.x, p.y, p.z) for p in pairs]


def mode_color(obj: Any) -> tuple[float, float, float]:
    """Marker colour of a dummy from its ``HeightAdaptationMode``."""
    try:
        mode = get_scalar(obj.anno.element.fields, HEIGHT_MODE_FIELD)
        return COLORS.get(int(mode), OTHER_COLOR) if mode is not None else OTHER_COLOR
    except Exception:
        log.exception("dummy marker colour failed")
        return OTHER_COLOR


def dummy_frame(obj: Any) -> tuple[Point, Point, Point]:
    """World ``(origin, front, up)`` of a dummy (front along ``DUMMY_FRONT_LOCAL``, up along the object's Z)."""
    rotation = obj.matrix_world.to_3x3().normalized()
    front = (rotation @ Vector(DUMMY_FRONT_LOCAL)).normalized()
    up = (rotation @ Vector((0.0, 0.0, 1.0))).normalized()
    t = obj.matrix_world.translation
    return (t.x, t.y, t.z), (front.x, front.y, front.z), (up.x, up.y, up.z)


def draw_markers() -> None:
    """Draw callback (POST_VIEW). Never raises."""
    try:
        context = bpy.context
        if not overlay_enabled(context.scene, "show_dummy_orientation"):
            return
        import gpu
        from gpu_extras.batch import batch_for_shader

        active = context.active_object
        # every marker in one batch with per-vertex colours (a batch and draw call per dummy cost the forum's ~250
        # dummies ~24 ms per redraw); the lines of a dummy are kept until it moves, the batch until any changes
        cache = get_session().dummy_markers
        lines: dict[int, Any] = cache.setdefault("lines", {})
        used: list[tuple[int, Any]] = []
        for obj in context.visible_objects:
            if str(obj.anno.kind) != kinds.DUMMY:
                continue
            key = (tuple(map(tuple, obj.matrix_world)), obj == active, mode_color(obj))
            pointer = obj.as_pointer()
            known = lines.get(pointer)
            if known is None or known[0] != key:
                origin, front, up = dummy_frame(obj)
                known = lines[pointer] = (key, marker_segments(origin, front, up))
            used.append((pointer, key))
        if not used:
            return
        signature = tuple(used)
        shader = gpu.shader.from_builtin("POLYLINE_FLAT_COLOR")
        batch = cache.get("batch") if cache.get("signature") == signature else None
        if batch is None:
            positions: list[Point] = []
            colors: list[tuple[float, float, float, float]] = []
            for pointer, (_matrix, is_active, rgb) in used:
                segments = lines[pointer][1]
                positions += segments
                colors += [(*rgb, ACTIVE_ALPHA if is_active else IDLE_ALPHA)] * len(segments)
            batch = batch_for_shader(shader, "LINES", {"pos": positions, "color": colors})
            cache["batch"], cache["signature"] = batch, signature
            if len(lines) > 4 * len(used):  # forget dummies that are gone
                keep = {pointer for pointer, _key in used}
                for pointer in [p for p in lines if p not in keep]:
                    del lines[pointer]
        gpu.state.blend_set("ALPHA")
        gpu.state.depth_test_set("LESS_EQUAL")
        shader.bind()
        shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        shader.uniform_float("lineWidth", LINE_WIDTH)
        batch.draw(shader)
        gpu.state.blend_set("NONE")
    except Exception:
        log.exception("dummy orientation overlay draw failed")


def register_extra() -> None:
    """Install the draw handler (replacing an earlier one)."""
    unregister_extra()
    get_session().set_draw_handler(_NAME, bpy.types.SpaceView3D, draw_markers, "POST_VIEW")


def unregister_extra() -> None:
    """Remove the draw handler (safe when none is installed)."""
    get_session().remove_draw_handler(_NAME)


BPY_CLASSES: tuple[type, ...] = ()
