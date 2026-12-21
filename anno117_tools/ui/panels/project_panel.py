"""ANNO_PT_project: setup checklist (09 section 1.1); ✓ / ⚠ in the header."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, ClassVar

import bpy

from ...bridge.error_log import report_error
from ...bridge.handlers.dispatcher import timing_lines
from ...bridge.services.project_service import ProjectService
from ...bridge.services.settings_provider import debug_timing
from ...bridge.session_state import get_session
from .catalog_widgets import draw_reload_catalogs
from .panel_helpers import draw_operator

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 50


def checklist(context: Any) -> list[tuple[str, bool, str]]:
    """Rows ``(label, ok, detail)`` for game folder, cache folder and mod folder."""
    service = ProjectService(context)
    game = service.game_dir
    game_ok = game is not None and (game / "data").is_dir()
    cache = Path(service.settings.cache_dir)
    mod = service.mod_root
    return [
        ("Game folder", game_ok, str(game) if game else "not set (add-on preferences)"),
        ("Cache folder", cache.is_dir(), str(cache)),
        ("Mod folder", mod is not None and mod.is_dir(), str(mod) if mod else "not set"),
    ]


def draw_errors(layout: Any) -> None:
    """``N errors`` with the buttons to show them, open the log and clear the list."""
    count = len(get_session().errors)
    if not count:
        return
    row = layout.row(align=True)
    row.label(text=f"⚠ {count} error{'' if count == 1 else 's'}")
    draw_operator(row, "anno117.show_errors", text="Show", icon="VIEWZOOM")
    draw_operator(row, "anno117.open_log", text="Open Log", icon="TEXT")
    draw_operator(row, "anno117.clear_errors", text="Clear", icon="X")


def draw_timings(layout: Any) -> None:
    """The update handler totals while the debug timing preference is on."""
    timings = get_session().timings
    if not debug_timing() or not timings:
        return
    box = layout.box().column(align=True)
    for line in timing_lines(timings):
        box.label(text=line)


class ANNO_PT_project(bpy.types.Panel):
    bl_idname = "ANNO_PT_project"
    bl_label = "Project"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Anno"
    bl_order = 0
    bl_options: ClassVar[set[str]] = {"DEFAULT_CLOSED"}

    def draw_header(self, context: Any) -> None:
        """✓ when every folder is set up, ⚠ when one is missing or there are errors."""
        try:
            ok = all(row_ok for _label, row_ok, _detail in checklist(context)) and not get_session().errors
            self.layout.label(text="", icon="CHECKMARK" if ok else "ERROR")
        except Exception:
            report_error("project panel header failed to draw", once=True, logger=log)

    def draw(self, context: Any) -> None:
        """Checklist, Set up button, errors and the mod folder field."""
        layout = self.layout
        try:
            for label, ok, detail in checklist(context):
                row = layout.row()
                row.label(text=f"{label}: {detail}", icon="CHECKMARK" if ok else "ERROR")
            row = layout.row(align=True)
            draw_operator(row, "anno.setup_game_folder", text="Set Up", icon="PREFERENCES")
            draw_reload_catalogs(layout)
            draw_errors(layout)
            draw_timings(layout)
            layout.prop(context.scene.anno_project, "mod_root", text="Mod Folder")
            for line in str(context.scene.anno_project.source_roots).splitlines():
                layout.label(text=f"Also reading: {line}", icon="FILE_FOLDER")
        except Exception:
            report_error("project panel failed to draw", once=True, logger=log)
            layout.label(text="Project panel failed, see the log", icon="ERROR")


BPY_CLASSES = (ANNO_PT_project,)
