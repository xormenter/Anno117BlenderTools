"""Loading and switching the LOD meshes of a model object."""

from __future__ import annotations

import logging
from typing import Any

import bpy

from ...core.domain.data_path import DataPath
from .lod_files import mesh_object_of
from .model_mesh_flow import MeshLoadContext, get_rdm_mesh

log = logging.getLogger(__name__)


def lod_item(obj: bpy.types.Object, lod: int) -> Any:
    """The LOD list item of level ``lod`` (the list lives on the object holding the element)."""
    return next((i for i in obj.anno.model.lods if int(i.lod) == lod), None)


def load_lod(obj: bpy.types.Object, lod: int, ctx_like: MeshLoadContext) -> bool:
    """Make sure the mesh of ``lod`` is loaded (cached per rdm); False when the level or its file is missing."""
    item = lod_item(obj, lod)
    if item is None:
        return False
    if item.mesh is None and item.data_path:
        mesh = get_rdm_mesh(DataPath.of(str(item.data_path)), str(item.data_path), ctx_like)
        if mesh is not None:
            item.mesh = mesh
    return item.mesh is not None


def load_lods(obj: bpy.types.Object, ctx_like: MeshLoadContext) -> int:
    """Build every LOD mesh of ``obj`` that is not loaded yet (cached per rdm); returns how many were added."""
    added = 0
    for item in obj.anno.model.lods:
        if item.mesh is None and item.data_path and load_lod(obj, int(item.lod), ctx_like):
            added += 1
    return added


def set_active_lod(obj: bpy.types.Object, lod: int) -> bool:
    """Swap the model's mesh to the one of ``lod`` keeping the material slots; False if it is not loaded."""
    model = obj.anno.model
    target = lod_item(obj, lod)
    if target is None or target.mesh is None:
        return False
    holder = mesh_object_of(obj)
    keep = [(s.material, s.link) for s in holder.material_slots]
    if holder.data != target.mesh:
        holder.data = target.mesh
    mesh: Any = holder.data
    while len(mesh.materials) < len(keep):
        mesh.materials.append(None)
    for slot, (material, _link) in zip(holder.material_slots, keep, strict=False):
        slot.link = "OBJECT"
        slot.material = material
    model.active_lod = lod
    sync_lod_index(obj)
    return True


def sync_lod_index(obj: bpy.types.Object) -> None:
    """Point the list highlight at the row of the active LOD (without re-triggering its update)."""
    model = obj.anno.model
    row = next((n for n, i in enumerate(model.lods) if int(i.lod) == int(model.active_lod)), -1)
    if row >= 0 and int(model.lod_index) != row:
        model["lod_index"] = row  # raw ID-property write: no update callback
