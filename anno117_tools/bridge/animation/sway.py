"""Procedural sway while the timeline plays, from the winning ANIMATION_TRANSFORM.

``Oscillation`` is taken as the swing angle in degrees, about the axes whose ``Rotation`` is not zero (the sign
of ``Rotation`` is the direction). Without an ``Oscillation``, ``Rotation`` itself is the angle. Both readings are
inferred from the game's data, not documented.

``PositionOffset`` moves the part to and fro by that distance, ``PositionSpeed`` times per second (inferred too).

Both motions follow the part's own (local) axes. They are delta transforms of the object, never part of its
ORIENTATION: ``animation_driven`` counts a swaying object as animated, so the write-back guards skip it,
and ``clear_sway`` removes it when playback stops.
"""

from __future__ import annotations

import logging
import math
from typing import Any

from mathutils import Euler, Vector

from ..mapping.condition_state import (
    ANIMATION,
    SWAY_KEY,
    effective_conditions,
    element_objects,
    transformer_subs,
    winners,
)
from ..properties.field_access import get_scalar, get_vector

log = logging.getLogger(__name__)

_AXES = (0, 2, 1)  # Anno (x, y, z) -> Blender axis: the up axis differs
_MIRROR = -1.0  # swapping two axes mirrors the space, so a rotation turns the other way


def _entry(obj: Any, active: int) -> Any:
    """The winning ANIMATION_TRANSFORM of ``obj``, None for none."""
    data = obj.anno.element
    subs = transformer_subs(data)
    position = winners(data, active, subs).get(ANIMATION)
    return None if position is None else subs[position]


def can_sway(obj: Any) -> bool:
    """Whether ``obj`` has an ANIMATION_TRANSFORM under any condition, or still carries a sway."""
    return bool(obj.get(SWAY_KEY)) or any(sub.spec == ANIMATION for sub in transformer_subs(obj.anno.element))


def sway_parts(root: Any) -> list[Any]:
    """The parts of ``root`` ``apply_sway`` has to look at: most assets have none."""
    return [obj for obj in element_objects(root) if can_sway(obj)]


def _vector(sub: Any, key: str) -> list[float]:
    values = get_vector(sub.fields, key) or ()
    return [0.0 if v is None else float(v) for v in values[:3]] + [0.0] * (3 - len(values[:3]))


def _speed(sub: Any, key: str) -> float:
    speed = get_scalar(sub.fields, key, 1.0)
    return float(speed) if isinstance(speed, (int, float)) else 1.0


def offset_of(obj: Any, active: int, sub: Any = False) -> tuple[tuple[float, float, float], float] | None:
    """(Blender position amplitude, cycles per second) of the winning ANIMATION_TRANSFORM, None for none.

    ``sub``: that winning entry (or None) when already looked up."""
    sub = _entry(obj, active) if sub is False else sub
    if sub is None:
        return None
    anno = _vector(sub, "PositionOffset")
    if not any(anno):
        return None
    return (anno[_AXES[0]], anno[_AXES[1]], anno[_AXES[2]]), _speed(sub, "PositionSpeed")


def sway_of(obj: Any, active: int, sub: Any = False) -> tuple[tuple[float, float, float], float] | None:
    """(Blender Euler amplitude in radians, cycles per second) of the winning ANIMATION_TRANSFORM, None for none.

    ``sub``: that winning entry (or None) when already looked up."""
    sub = _entry(obj, active) if sub is False else sub
    if sub is None:
        return None
    anno = _vector(sub, "Rotation")
    if not any(anno):
        return None
    oscillation = get_scalar(sub.fields, "Oscillation", 0.0)
    if isinstance(oscillation, (int, float)) and oscillation:
        anno = [math.copysign(float(oscillation), v) if v else 0.0 for v in anno]
    cycles = _speed(sub, "RotationSpeed")
    amplitude = tuple(_MIRROR * math.radians(anno[i]) for i in _AXES)
    return (amplitude[0], amplitude[1], amplitude[2]), cycles


def apply_sway(root: Any, seconds: float, parts: list[Any] | None = None) -> None:
    """Set the sway of every swaying part of ``root`` for the time ``seconds``.

    ``parts``: ``sway_parts(root)`` when cached by the caller (playback calls this every frame)."""
    active = effective_conditions(root)
    for obj in element_objects(root) if parts is None else parts:
        entry = _entry(obj, active)
        turn = sway_of(obj, active, entry)
        move = offset_of(obj, active, entry)
        if obj.get(SWAY_KEY):
            clear_object(obj)
        if turn is None and move is None:
            continue
        base = obj.matrix_basis.to_3x3().normalized()
        obj[SWAY_KEY] = True
        if turn is not None:
            amplitude, cycles = turn
            phase = math.sin(2.0 * math.pi * cycles * seconds)
            local = Euler(tuple(a * phase for a in amplitude), "XYZ").to_matrix()
            # a delta rotation is applied after the object's own rotation (in its parent's axes): conjugate it so
            # the sway turns about the part's own axes, R @ local == delta @ R
            obj.delta_rotation_euler = (base @ local @ base.inverted()).to_euler("XYZ")
        if move is not None:
            offset, cycles = move
            obj.delta_location = base @ Vector(offset) * math.sin(2.0 * math.pi * cycles * seconds)


def clear_object(obj: Any) -> None:
    obj.delta_rotation_euler = (0.0, 0.0, 0.0)
    obj.delta_location = (0.0, 0.0, 0.0)
    if SWAY_KEY in obj:
        del obj[SWAY_KEY]


def clear_sway(root: Any) -> None:
    """Remove the sway from every part of ``root``."""
    for obj in element_objects(root):
        if obj.get(SWAY_KEY):
            clear_object(obj)
