"""anno.set_mod_folder: after an import from another mod, offer to make that the mod folder."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path

import bpy
from bpy.props import StringProperty

from ...bridge.error_log import report_error
from ...bridge.services.project_service import ProjectService

log = logging.getLogger(__name__)


class ANNO_OT_set_mod_folder(bpy.types.Operator):
    bl_idname = "anno.set_mod_folder"
    bl_label = "Set as Mod Folder"
    bl_description = "Export into this folder from now on"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}  # noqa: RUF012

    folder: StringProperty(name="Folder", subtype="DIR_PATH", options={"SKIP_SAVE"})

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event) -> set[str]:
        current = ProjectService(context).mod_root
        message = f"Set {self.folder} as the mod folder?"
        if current is not None:
            message += f" It replaces {current}."
        return set(context.window_manager.invoke_confirm(self, event, title="Mod folder", message=message))

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            project = ProjectService(context)
            old = project.mod_root
            if old is not None:  # files imported from it must stay readable
                project.remember_source(old)
            context.scene.anno_project.mod_root = self.folder
            return {"FINISHED"}
        except Exception:
            report_error("could not set the mod folder", logger=log)
            self.report({"ERROR"}, "Could not set the mod folder (see log)")
            return {"CANCELLED"}


def offer_mod_folder(context: bpy.types.Context, known: Sequence[Path]) -> None:
    """Ask about the first mod folder an import added to ``known`` (the ``mod_roots`` before it)."""
    try:
        added = [r for r in ProjectService(context).mod_roots if r not in known]
        if not added or bpy.app.background:
            return
        window = context.window or context.window_manager.windows[0]
        with context.temp_override(window=window):
            bpy.ops.anno.set_mod_folder("INVOKE_DEFAULT", folder=str(added[0]))
    except Exception:
        report_error("could not ask about the mod folder", logger=log)


BPY_CLASSES = (ANNO_OT_set_mod_folder,)
