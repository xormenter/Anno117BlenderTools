"""anno.export_asset, anno.export_asset_as (target folder, part toggles M5), anno.export_all."""

import logging
from collections.abc import Generator
from pathlib import Path

import bpy
from bpy.props import BoolProperty, StringProperty

from ...bridge import kinds
from ...bridge.error_log import report_error
from ...bridge.jobs.job import CancelToken, Job, Progress
from ...bridge.jobs.job_runner import start_job
from ...bridge.particles.particle_editing import unsaved_edits
from ...bridge.services.export_service import ExportReport, ExportService, destination_of
from ...bridge.services.project_service import ProjectService
from ...bridge.validation.bridge_rules import asset_objects
from ...core.domain.data_path import DataPath
from ..menus.menu_item import MenuItem
from .context_helpers import active_asset, all_assets

log = logging.getLogger(__name__)

MOD_FOLDER_MESSAGE = "Set a mod folder first"


def _mod_folder_set(context: bpy.types.Context) -> bool:
    return ProjectService(context).mod_root is not None


def _finish_message(job: Job) -> tuple[str, str]:
    """(report type, text) describing the outcome of an export job."""
    if job.error is not None:
        return "ERROR", f"Export blocked: {job.error}"
    report = job.result
    if isinstance(report, ExportReport):
        text = f"Exported {len(report.written)} file(s), {len(report.skipped)} unchanged"
        pending = sum(i.code.endswith(("_not_written", "_game_file")) for i in report.issues)
        if pending:
            return "WARNING", f"{text}; {pending} edited file(s) NOT written (see Validation)"
        return "INFO", text
    return "INFO", "Export finished"


class ANNO_OT_export_asset(bpy.types.Operator):
    bl_idname = "anno.export_asset"
    bl_label = "Export Anno Asset"
    bl_description = "Write cfg, ifo and fc to the mod folder (meshes and textures are exported separately)"
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    block_on_warnings: BoolProperty(name="Block on Warnings", default=False)

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        if active_asset(context) is None:
            cls.poll_message_set("Select an Anno asset")
            return False
        if not _mod_folder_set(context):
            cls.poll_message_set(MOD_FOLDER_MESSAGE)
            return False
        return True

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event) -> set[str]:
        root = active_asset(context)
        mod = ProjectService(context).mod_root
        text = str(root.anno.asset.data_path) if root is not None else ""
        try:
            where = str(destination_of(mod, DataPath.of(text))) if mod is not None and text else f"{mod} / {text}"
        except Exception:
            where = f"{mod} / {text}"
        return set(context.window_manager.invoke_confirm(self, event, message=f"Write the cfg to: {where}"))

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            root = active_asset(context)
            assert root is not None
            unsaved = unsaved_edits(asset_objects(root), context)
            if unsaved:
                names = ", ".join(o.name for o in unsaved)
                self.report({"WARNING"}, f"Unsaved particle edits are not exported: {names} (Save .rdp first)")
            job = ExportService(context).export_job(root, block_on_warnings=self.block_on_warnings)
            start_job(context, job)
            if job.done:
                kind, text = _finish_message(job)
                self.report({kind}, text)
                return {"CANCELLED"} if job.error is not None else {"FINISHED"}
            return {"FINISHED"}
        except Exception:
            report_error("export failed", logger=log)
            self.report({"ERROR"}, "Export failed (see log)")
            return {"CANCELLED"}


class ANNO_OT_export_asset_as(bpy.types.Operator):
    bl_idname = "anno.export_asset_as"
    bl_label = "Export Anno Asset As..."
    bl_description = (
        "Write the active asset's cfg to a chosen file (ifo and fc next to it), choosing which parts to write"
    )
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    filepath: StringProperty(name="CFG File", subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.cfg", options={"HIDDEN"})
    export_cfg: BoolProperty(name="Export cfg", default=True)
    export_ifo: BoolProperty(name="Export ifo", default=True)
    export_fc: BoolProperty(name="Export fc", default=True)
    block_on_warnings: BoolProperty(name="Block on Warnings", default=False)

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        if active_asset(context) is None:
            cls.poll_message_set("Select an Anno asset")
            return False
        return True

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event) -> set[str]:
        root = active_asset(context)
        if root is not None:
            props = root.anno.asset
            self.export_cfg = bool(props.export_cfg)
            self.export_ifo = bool(props.export_ifo)
            self.export_fc = bool(props.export_fc)
        if not self.filepath and root is not None:
            name = Path(str(root.anno.asset.data_path)).name or f"{root.name}.cfg"
            mod = ProjectService(context).mod_root
            self.filepath = str((mod / name) if mod is not None else Path(name))
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            root = active_asset(context)
            assert root is not None
            if not self.filepath:
                self.report({"ERROR"}, "Choose a cfg file")
                return {"CANCELLED"}
            props = root.anno.asset
            props.export_cfg = self.export_cfg
            props.export_ifo = self.export_ifo
            props.export_fc = self.export_fc
            cfg_file = Path(bpy.path.abspath(self.filepath))
            if cfg_file.suffix.lower() != ".cfg":
                cfg_file = cfg_file.with_suffix(".cfg")
            job = ExportService(context).export_job(root, cfg_file=cfg_file, block_on_warnings=self.block_on_warnings)
            start_job(context, job)
            if job.done:
                kind, text = _finish_message(job)
                self.report({kind}, text)
                return {"CANCELLED"} if job.error is not None else {"FINISHED"}
            return {"FINISHED"}
        except Exception:
            report_error("export as failed", logger=log)
            self.report({"ERROR"}, "Export failed (see log)")
            return {"CANCELLED"}


def _export_all_steps(
    context: bpy.types.Context, roots: list[bpy.types.Object], token: CancelToken
) -> Generator[Progress, None, tuple[int, int]]:
    """Export every root in turn; one failing asset does not stop the others. Result: (exported, failed)."""
    service = ExportService(context)
    done = failed = 0
    for index, root in enumerate(roots):
        job = service.export_job(root)
        while not job.done:
            if token.cancelled:
                job.cancel()
                return done, failed
            step = job.step()
            if step is not None:
                yield Progress(step.phase, (index + step.fraction) / len(roots), root.name)
        if job.error is None and not job.cancelled:
            done += 1
        else:
            failed += 1
            log.error("export of %s failed: %s", root.name, job.error)
    return done, failed


class ANNO_OT_export_all(bpy.types.Operator):
    bl_idname = "anno.export_all"
    bl_label = "Export All Anno Assets"
    bl_description = "Export every Anno asset of the scene to the mod folder"
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        if not all_assets(context):
            cls.poll_message_set("There is no Anno asset in the scene")
            return False
        if not _mod_folder_set(context):
            cls.poll_message_set(MOD_FOLDER_MESSAGE)
            return False
        return True

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            roots = all_assets(context)
            job = Job("Export all", lambda token: _export_all_steps(context, roots, token))
            start_job(context, job)
            if job.done:
                done, failed = job.result if job.result is not None else (0, len(roots))
                self.report({"WARNING" if failed else "INFO"}, f"Exported {done} asset(s), {failed} blocked")
            return {"FINISHED"}
        except Exception:
            report_error("export all failed", logger=log)
            self.report({"ERROR"}, "Export failed (see log)")
            return {"CANCELLED"}


MENU_ITEMS = (
    MenuItem("EXPORT", "anno.export_asset", "Anno Asset", "EXPORT", 10),
    MenuItem("EXPORT", "anno.export_asset_as", "Anno Asset As...", "EXPORT", 20),
    MenuItem("EXPORT", "anno.export_all", "All Anno Assets", "EXPORT", 30),
    MenuItem(
        "OBJECT_CONTEXT",
        "anno.export_asset",
        "Export Anno Asset",
        "EXPORT",
        10,
        tuple(k for k in kinds.ALL_KINDS if k != kinds.NONE),
    ),
    MenuItem("OBJECT_CONTEXT", "anno.export_asset_as", "Export Anno Asset As...", "FILE_FOLDER", 15, (kinds.ASSET,)),
)
BPY_CLASSES = (ANNO_OT_export_asset, ANNO_OT_export_asset_as, ANNO_OT_export_all)
REGISTER_PRIORITY = 30
