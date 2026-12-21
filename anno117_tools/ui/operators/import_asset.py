"""anno.import_asset: import cfgs (and their ifo / fc) as assets; rdm files go to anno.import_rdm."""

import logging
from collections.abc import Callable
from pathlib import Path

import bpy
from bpy.props import BoolProperty, CollectionProperty, StringProperty

from ...bridge.error_log import report_error
from ...bridge.jobs.job import Job
from ...bridge.jobs.job_runner import start_job
from ...bridge.services.import_service import BatchResult, ImportService
from ...bridge.services.project_service import ProjectService
from ..menus.menu_item import MenuItem
from .context_helpers import select_only
from .set_mod_folder import offer_mod_folder

log = logging.getLogger(__name__)


def _asking(known: list[Path], then: Callable[[Job], None]) -> Callable[[Job], None]:
    """``then``, followed by the question whether a newly read mod folder becomes the mod folder."""

    def done(job: Job) -> None:
        then(job)
        offer_mod_folder(bpy.context, known)

    return done


def _selected(job: Job) -> None:
    """Completion callback: select the imported ASSET root."""
    root = job.result
    if job.error is None and not job.cancelled and root is not None:
        try:
            select_only(bpy.context, root)
        except Exception:
            report_error("could not select the imported asset", logger=log)


def _summary(result: BatchResult) -> str:
    total = len(result.roots) + len(result.failed)
    return f"Imported {len(result.roots)} of {total} assets. Failed: {', '.join(result.failed)} (see log)"


def _batch_done(job: Job) -> None:
    """Completion callback of a modal batch: the operator has returned, so failures are shown in a popup."""
    result = job.result
    if job.error is not None or job.cancelled or result is None or not result.failed:
        return
    message = _summary(result)
    log.warning("%s", message)
    bpy.context.window_manager.popup_menu(
        lambda menu, _context: menu.layout.label(text=message), title="Import", icon="ERROR"
    )


class ANNO_OT_import_asset(bpy.types.Operator):
    bl_idname = "anno.import_asset"
    bl_label = "Import Anno Asset (.cfg)"
    bl_description = "Import one or more Anno cfgs with their ifo and fc files"
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    # SKIP_SAVE: Blender would otherwise remember the last path and invoke() would re-import it without a dialog
    filepath: StringProperty(name="File", subtype="FILE_PATH", options={"SKIP_SAVE"})
    # set by the file browser and by drag and drop when several files are selected
    directory: StringProperty(subtype="DIR_PATH", options={"HIDDEN", "SKIP_SAVE"})
    files: CollectionProperty(type=bpy.types.OperatorFileListElement, options={"HIDDEN", "SKIP_SAVE"})
    filter_glob: StringProperty(default="*.cfg", options={"HIDDEN"})
    confirmed: BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    def _paths(self) -> list[Path]:
        names = [item.name for item in self.files if item.name]
        if names and self.directory:
            folder = Path(bpy.path.abspath(self.directory))
            return [folder / name for name in names]
        return [Path(bpy.path.abspath(self.filepath))] if self.filepath else []

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event) -> set[str]:
        try:
            paths = [p for p in self._paths() if p.is_file()]
            if not paths:
                context.window_manager.fileselect_add(self)
                return {"RUNNING_MODAL"}
            service = ImportService(context)
            if any(p.suffix.lower() == ".cfg" and service.needs_confirmation(p) for p in paths):
                self.confirmed = True
                return set(
                    context.window_manager.invoke_confirm(
                        self, event, title="Large asset", message="The files are larger than 20 MB. Import anyway?"
                    )
                )
            return self.execute(context)
        except Exception:
            report_error("import invoke failed", logger=log)
            self.report({"ERROR"}, "Could not start the import (see log)")
            return {"CANCELLED"}

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            paths = self._paths()
            if len(paths) > 1:
                return self._execute_many(context, paths)
            path = paths[0] if paths else Path(bpy.path.abspath(self.filepath))
            if not path.is_file():
                self.report({"ERROR"}, f"File not found: {path.name}")
                return {"CANCELLED"}
            if path.suffix.lower() == ".rdm":
                return set(bpy.ops.anno.import_rdm(filepath=str(path)))
            service = ImportService(context)
            job = service.import_job(path)
            start_job(context, job, _asking(ProjectService(context).mod_roots, _selected))
            if job.done:
                if job.error is not None:
                    self.report({"ERROR"}, f"Import failed: {job.error}")
                    return {"CANCELLED"}
                self.report({"INFO"}, f"Imported {path.name}")
            self._warn_without_game_dir(service)
            return {"FINISHED"}
        except Exception:
            report_error(f"import of {self.filepath} failed", logger=log)
            self.report({"ERROR"}, "Import failed (see log)")
            return {"CANCELLED"}

    def _execute_many(self, context: bpy.types.Context, paths: list[Path]) -> set[str]:
        # rdm files first: they go into the asset that was active before, not into one of the new ones
        meshes = [p for p in paths if p.suffix.lower() == ".rdm"]
        assets = [p for p in paths if p.suffix.lower() != ".rdm"]
        for path in meshes:
            try:
                bpy.ops.anno.import_rdm(filepath=str(path))
            except RuntimeError as exc:  # bpy raises when the called operator reports an error
                self.report({"ERROR"}, str(exc))
        if not assets:
            return {"FINISHED"}
        service = ImportService(context)
        job = service.batch_job(assets)
        background = bpy.app.background or context.window is None
        start_job(context, job, None if background else _asking(ProjectService(context).mod_roots, _batch_done))
        if job.done:
            if job.error is not None:
                self.report({"ERROR"}, f"Import failed: {job.error}")
                return {"CANCELLED"}
            result = job.result
            if result.failed:
                self.report({"WARNING"}, _summary(result))
                if not result.roots and not meshes:
                    return {"CANCELLED"}
            else:
                self.report({"INFO"}, f"Imported {len(result.roots)} assets")
        self._warn_without_game_dir(service)
        return {"FINISHED"}

    def _warn_without_game_dir(self, service: ImportService) -> None:
        if service.project.game_dir is None:
            self.report(
                {"WARNING"},
                "No game folder set in the add-on preferences: models are placeholder cubes and "
                "materials/textures are not resolved.",
            )


MENU_ITEMS = (MenuItem("IMPORT", "anno.import_asset", "Anno Asset (.cfg)", "IMPORT", 10),)
BPY_CLASSES = (ANNO_OT_import_asset,)
REGISTER_PRIORITY = 30
