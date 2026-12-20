"""Incident dummy categories of ifo ``<Dummy>`` names, and the facing rule behind ``Direction Horizontal``.

An ifo dummy is named ``<Prefix>_<n>`` (``FireDummy_104``). Incident effects in ``assets.xml`` select dummies by
the prefix (``DummyData/Name``). The facing axis and the tilt limit of a "horizontal" (wall/window) dummy are
inferred from the vanilla dummies' rotations, not confirmed by the game: change them here only.
"""

from __future__ import annotations

import math
import re

FIRE = "FireDummy"
RIOT = "RiotDummy"
DISEASE = "DiseaseDummy"
INCIDENT_PREFIXES = (FIRE, RIOT, DISEASE)

# Local axis (Anno space, Y up) along which a dummy emits, and how far it may tilt from level to count as horizontal.
# Measured on 3000 vanilla incident dummies: local Y is either straight up (roof/ground dummies, ~40%) or level
# (wall/window dummies); local Z is level in ~99% of them, so it cannot be the deciding axis. The split is clean,
# any limit between ~15 and ~75 degrees gives the same result.
FACING_AXIS: tuple[float, float, float] = (0.0, 1.0, 0.0)
HORIZONTAL_MAX_TILT_DEG = 45.0

_SUFFIX = re.compile(r"_\d+$")


def dummy_prefix(name: str) -> str:
    """The name without its ``_<n>`` number: ``FireDummy_104`` -> ``FireDummy``."""
    return _SUFFIX.sub("", name)


def incident_category(name: str) -> str | None:
    """The incident prefix of a dummy name, or ``None`` when the dummy is not an incident dummy."""
    prefix = dummy_prefix(name)
    return prefix if prefix in INCIDENT_PREFIXES else None


def facing_vector(rotation: tuple[float, float, float, float]) -> tuple[float, float, float]:
    """``FACING_AXIS`` rotated by the quaternion ``(x, y, z, w)``, in Anno space."""
    qx, qy, qz, qw = rotation
    vx, vy, vz = FACING_AXIS
    # v' = v + 2w(q x v) + 2 q x (q x v)
    cx, cy, cz = qy * vz - qz * vy, qz * vx - qx * vz, qx * vy - qy * vx
    ccx, ccy, ccz = qy * cz - qz * cy, qz * cx - qx * cz, qx * cy - qy * cx
    return vx + 2.0 * (qw * cx + ccx), vy + 2.0 * (qw * cy + ccy), vz + 2.0 * (qw * cz + ccz)


def tilt_deg(rotation: tuple[float, float, float, float]) -> float:
    """Angle in degrees between the facing vector and the ground plane (0 = level, 90 = straight up or down)."""
    x, y, z = facing_vector(rotation)
    length = math.sqrt(x * x + y * y + z * z)
    if length < 1e-9:
        return 90.0
    return abs(math.degrees(math.asin(max(-1.0, min(1.0, y / length)))))


def is_horizontal(rotation: tuple[float, float, float, float]) -> bool:
    """Whether a dummy with this rotation passes the ``Direction Horizontal`` filter."""
    return tilt_deg(rotation) <= HORIZONTAL_MAX_TILT_DEG
