"""LodService: load a LOD level of a model on demand and show it (the LOD list rows and Export Mesh use it)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import bpy

from ..mapping.build_context import BuildContext
from ..mapping.lod_tools import load_lod, set_active_lod, sync_lod_index
from .project_service import ProjectService

if TYPE_CHECKING:
    from bpy.types import Object

log = logging.getLogger(__name__)


def _context(obj: Object) -> BuildContext:
    project = ProjectService(bpy.context)
    collection = obj.users_collection[0] if obj.users_collection else bpy.context.scene.collection
    return BuildContext(
        registry=project.registry(),
        mappers=project.mappers(),
        fs=project.file_system(),
        settings=project.settings,
        collection=collection,
    )


def ensure_lod(obj: Object, lod: int) -> bool:
    """Load the mesh of ``lod`` if needed; False when the level has no readable file."""
    item = next((i for i in obj.anno.model.lods if int(i.lod) == lod), None)
    if item is None:
        return False
    if item.mesh is not None:
        return True
    return load_lod(obj, lod, _context(obj))


def show_lod(obj: Object, lod: int) -> bool:
    """Load ``lod`` if needed and display it; False (and the list keeps the shown row) when it cannot be loaded."""
    if ensure_lod(obj, lod) and set_active_lod(obj, lod):
        return True
    sync_lod_index(obj)
    return False


def on_lod_index(self: object, _context: object) -> None:
    """The LOD list row changed: show that level."""
    try:
        obj = self.id_data  # type: ignore[attr-defined]
        model = obj.anno.model
        row = int(model.lod_index)
        if 0 <= row < len(model.lods) and not show_lod(obj, int(model.lods[row].lod)):
            log.warning("%s: LOD %s could not be loaded", obj.name, model.lods[row].lod)
    except Exception:
        log.exception("switching the LOD failed")
