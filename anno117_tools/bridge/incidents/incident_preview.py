"""The incident effect preview: one Empty per planned spawn in the collection ``Incident Preview (<root>)``.

A spawn on a dummy follows it through a Child Of constraint without scale (the dummy box is scaled by its extents);
fallback spawns follow the asset root. Preview objects are neither parented to the asset nor given an ``anno.kind``,
so export never sees them. Each Empty instances its cfg from the library or shows a sphere until the library has it.
"""

from __future__ import annotations

import logging
from pathlib import PurePosixPath
from typing import Any

import bpy
from mathutils import Matrix, Quaternion, Vector

from ...core.game_data.incident_effect import IncidentEffect
from ...core.incidents.placement import plan_spawns
from ...core.incidents.spawn import Spawn
from ..feedback.object_uid import ensure_uid, get_uid
from .incident_dummies import footprint, ifo_dummies

log = logging.getLogger(__name__)

COLLECTION = "Incident Preview"
OWNER_KEY = "anno_incident_owner"
CFG_KEY = "anno_incident_cfg"
PLACEHOLDER_SIZE = 0.15


def collection_of(root: Any) -> Any:
    """The preview collection of ``root``, or ``None``."""
    uid = get_uid(root)
    if not uid:
        return None
    return next((c for c in bpy.data.collections if c.get(OWNER_KEY) == uid), None)


def clear(root: Any) -> None:
    """Remove the preview of ``root`` (objects and collection)."""
    collection = collection_of(root)
    if collection is not None:
        bpy.data.batch_remove([*collection.objects, collection])


def _ensure_collection(context: Any, root: Any) -> Any:
    collection = collection_of(root)
    if collection is None:
        collection = bpy.data.collections.new(f"{COLLECTION} ({root.name})")
        collection[OWNER_KEY] = ensure_uid(root)
        context.scene.collection.children.link(collection)
    return collection


def build(
    context: Any, root: Any, effect: IncidentEffect, seed: int, factor: float | None, every_dummy: bool = False
) -> tuple[Spawn, ...]:
    """Replace the preview of ``root`` with the spawns of ``effect``; returns them. Missing cfgs get placeholders.

    Starts a library build for cfgs that are not built yet; its completion rebuilds the preview.
    """
    clear(root)
    dummies = ifo_dummies(root)
    by_name = {info.name: obj for obj, info in dummies}
    upright = {info.name for _obj, info in dummies if not info.horizontal}
    spawns = plan_spawns(effect, [info for _obj, info in dummies], footprint(root), seed, factor, every_dummy)
    if not spawns:
        return spawns
    collection = _ensure_collection(context, root)
    from ..feedback.actor_builder import unit_collection

    instances: dict[str, Any] = {}
    for spawn in spawns:
        try:
            if spawn.cfg not in instances:
                instances[spawn.cfg] = unit_collection(context, spawn.cfg)
            obj = bpy.data.objects.new(f"{PurePosixPath(spawn.cfg).stem}", None)
            collection.objects.link(obj)
            obj[CFG_KEY] = spawn.cfg
            obj.hide_select = True
            if instances[spawn.cfg] is not None:
                obj.instance_type = "COLLECTION"
                obj.instance_collection = instances[spawn.cfg]
                obj.empty_display_type = "PLAIN_AXES"
                obj.empty_display_size = 0.01
            else:
                obj.empty_display_type = "SPHERE"
                obj.empty_display_size = PLACEHOLDER_SIZE
            target = by_name.get(spawn.dummy) if spawn.dummy is not None else root
            offset = Vector((0.0, 0.0, 0.0))
            if spawn.dummy is None:
                x, y, z = spawn.position
                offset = Vector((x, z, y))
            # Upright dummies emit along local X: stand the effect's up axis on it, so a
            # rubble model sits on the roof instead of lying on its side.
            rotation = _upright_turn() if spawn.dummy in upright else None
            obj.matrix_basis = Matrix.LocRotScale(offset, rotation, Vector((spawn.scale,) * 3))
            constraint = obj.constraints.new("CHILD_OF")
            constraint.target = target
            constraint.use_scale_x = constraint.use_scale_y = constraint.use_scale_z = False
            constraint.inverse_matrix = Matrix.Identity(4)
        except Exception:
            log.exception("incident preview spawn of %s failed", spawn.cfg)
    _start_builds(context, root)
    return spawns


def _upright_turn() -> Any:
    """+90 deg about local Y, turning the effect's Z (Anno up) onto the dummy's X."""
    return Quaternion((0.5**0.5, 0.0, 0.5**0.5, 0.0))


def _start_builds(context: Any, root: Any) -> None:
    try:
        from ..feedback.actor_builder import _linker
        from .incident_driver import schedule_rebuild

        name = root.name
        _linker(context).start_queued_builds(context, lambda: schedule_rebuild(name))
    except Exception:
        log.exception("library build for the incident preview could not start")
