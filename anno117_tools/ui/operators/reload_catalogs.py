"""anno.reload_catalogs: drop the cached game catalogs so the panels load them again (retries failed loads)."""

from __future__ import annotations

import logging
from typing import Any

import bpy

from ...bridge.catalog_status import CatalogPhase
from ...bridge.error_log import report_error
from ...bridge.services.project_service import ProjectService
from ...core.infra.cache_directory import CacheDirectory
from ..panels.catalog_access import CACHE_SUBDIR, LABELS, catalog_status, reset_catalogs

log = logging.getLogger(__name__)


class ANNO_OT_reload_catalogs(bpy.types.Operator):
    bl_idname = "anno.reload_catalogs"
    bl_label = "Reload Catalogs"
    bl_description = "Load the asset, sequence and condition catalogs of the game folder again"
    bl_options = {"INTERNAL"}  # noqa: RUF012

    @classmethod
    def description(cls, _context: Any, _properties: Any) -> str:
        failed = [
            f"{label} ({catalog_status(name).error})"
            for name, label in LABELS.items()
            if catalog_status(name).phase is CatalogPhase.FAILED
        ]
        if not failed:
            return cls.bl_description
        return f"Failed to load: {'; '.join(failed)}. Load the catalogs again"

    def execute(self, context: Any) -> set[str]:
        try:
            reset_catalogs()
            for area in context.screen.areas if context.screen else ():
                area.tag_redraw()
        except Exception:
            report_error("catalog reload failed", logger=log)
            self.report({"ERROR"}, "Could not reload the catalogs (see log)")
            return {"CANCELLED"}
        self.report({"INFO"}, "Catalogs will be reloaded")
        return {"FINISHED"}


class ANNO_OT_rebuild_catalog_caches(bpy.types.Operator):
    bl_idname = "anno.rebuild_catalog_caches"
    bl_label = "Rebuild Catalog Caches"
    bl_description = (
        "Delete the cached asset, incident, sequence and other catalogs and read them again from the game files"
    )
    bl_options = {"INTERNAL"}  # noqa: RUF012

    def execute(self, context: Any) -> set[str]:
        try:
            folder = CacheDirectory(ProjectService(context).settings.cache_dir).subdir(CACHE_SUBDIR)
            removed = 0
            for path in folder.glob("*.json"):
                path.unlink(missing_ok=True)
                removed += 1
            reset_catalogs()
            for area in context.screen.areas if context.screen else ():
                area.tag_redraw()
        except Exception:
            report_error("catalog cache rebuild failed", logger=log)
            self.report({"ERROR"}, "Could not rebuild the catalog caches (see log)")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Deleted {removed} catalog caches; the catalogs are read again")
        return {"FINISHED"}


BPY_CLASSES = (ANNO_OT_reload_catalogs, ANNO_OT_rebuild_catalog_caches)
