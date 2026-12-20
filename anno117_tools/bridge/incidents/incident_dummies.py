"""The ifo ``Dummy`` boxes of an asset as ``DummyInfo`` (asset space, Anno axes) and the build-blocker footprint."""

from __future__ import annotations

import logging
import re
from typing import Any

from ...core.domain.dummy_categories import dummy_prefix
from ...core.geometry.coordinate_system import rotation_to_anno
from ...core.incidents.dummy_info import DummyInfo
from .. import kinds
from ..properties.field_access import get_scalar

log = logging.getLogger(__name__)

DUMMY_SPEC = "IFO_Dummy"
BLOCKER_SPEC = "IFO_BuildBlocker"
_NUMBER = re.compile(r"_(\d+)$")


def is_ifo_dummy(obj: Any) -> bool:
    """Whether ``obj`` is an ifo ``<Dummy>`` box."""
    return str(obj.anno.kind) == kinds.IFO_BOX and str(obj.anno.element.spec) == DUMMY_SPEC


def dummy_name(obj: Any) -> str:
    """The dummy's ``Name`` field (the object name is made unique by Blender, the field is not)."""
    value = get_scalar(obj.anno.element.fields, "Name")
    return str(value) if value else obj.name


def dummy_info(obj: Any, root: Any) -> DummyInfo:
    """``obj`` relative to ``root`` in Anno axes (as ``InfoBoxMapper.extract`` writes it)."""
    local = root.matrix_world.inverted() @ obj.matrix_world
    loc, quat, scale = local.decompose()
    return DummyInfo(
        dummy_name(obj),
        (loc.x, loc.z, loc.y),
        rotation_to_anno((quat.x, quat.y, quat.z, quat.w)),
        (abs(scale.x), abs(scale.z), abs(scale.y)),
    )


def ifo_dummies(root: Any) -> list[tuple[Any, DummyInfo]]:
    """Every ifo dummy object below ``root`` with its ``DummyInfo``; broken objects are logged and skipped."""
    found: list[tuple[Any, DummyInfo]] = []
    for obj in root.children_recursive:
        try:
            if is_ifo_dummy(obj):
                found.append((obj, dummy_info(obj, root)))
        except Exception:
            log.exception("ifo dummy %s could not be read", obj.name)
    return found


def footprint(root: Any) -> tuple[float, float, float, float] | None:
    """``(min_x, min_z, max_x, max_z)`` of the asset's build blockers in Anno axes, or ``None``."""
    to_local = root.matrix_world.inverted()
    xs: list[float] = []
    zs: list[float] = []
    for obj in root.children_recursive:
        if obj.type != "MESH" or str(obj.anno.kind) != kinds.IFO_POLYGON:
            continue
        if str(obj.anno.element.spec) != BLOCKER_SPEC:
            continue
        matrix = to_local @ obj.matrix_world
        for vertex in obj.data.vertices:
            point = matrix @ vertex.co
            xs.append(point.x)
            zs.append(point.y)
    if not xs:
        return None
    return min(xs), min(zs), max(xs), max(zs)


def next_dummy_name(root: Any, prefix: str) -> str:
    """``<prefix>_<n>`` with ``n`` one above the highest number of that prefix in the asset."""
    highest = -1
    for obj in root.children_recursive:
        if not is_ifo_dummy(obj):
            continue
        name = dummy_name(obj)
        match = _NUMBER.search(name)
        if match and dummy_prefix(name) == prefix:
            highest = max(highest, int(match.group(1)))
    return f"{prefix}_{highest + 1}"
