"""anno.import_rdp / anno.export_rdp / anno.reset_particle_edit: .rdp particle files with or without a cfg."""

from __future__ import annotations

import logging
from pathlib import Path

import bpy
from bpy.props import BoolProperty, StringProperty

from ...bridge import kinds
from ...bridge.error_log import report_error
from ...bridge.mapping.new_elements import new_particle
from ...bridge.particles.particle_editing import edited_rdp, file_system, forget_source, init_edit, refresh
from ...bridge.particles.particle_preview import build_preview, set_input
from ...bridge.particles.playback_nodes import LOOP, START
from ...bridge.properties.field_access import find_field, set_scalar
from ...bridge.services.project_service import ProjectService
from ...core.domain.data_path import DataPath
from ...core.domain.element import FieldValue
from ...core.schema.field_spec import FieldKind
from ...core.vfs.path_resolver import relative_data_path
from ..menus.menu_item import MenuItem
from .context_helpers import active_asset, build_context, build_part, resolve_file, schema_registry, select_only

log = logging.getLogger(__name__)


def _project_relative(context: bpy.types.Context, file: Path) -> DataPath | None:
    project = ProjectService(context)
    roots = [*project.mod_roots, *([project.game_dir] if project.game_dir is not None else [])]
    return relative_data_path(file, roots)


def edit_owner(context: bpy.types.Context) -> bpy.types.Object | None:
    obj = getattr(context, "active_object", None)
    return obj if obj is not None and obj.anno.particle.initialized else None


class ANNO_OT_import_rdp(bpy.types.Operator):
    bl_idname = "anno.import_rdp"
    bl_label = "Import Particle Effect (.rdp)"
    bl_description = "Import one .rdp particle effect into the active asset (or as a plain effect without one)"
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    filepath: StringProperty(name="File", subtype="FILE_PATH", options={"SKIP_SAVE"})
    filter_glob: StringProperty(default="*.rdp", options={"HIDDEN"})

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event) -> set[str]:
        if self.filepath and Path(bpy.path.abspath(self.filepath)).is_file():
            return self.execute(context)
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            path = Path(bpy.path.abspath(self.filepath))
            if not path.is_file():
                self.report({"ERROR"}, f"File not found: {path.name}")
                return {"CANCELLED"}
            data_path, fs = resolve_file(context, path)
            source_dir = "" if _project_relative(context, path) is not None else str(path.parent)
            root = active_asset(context)
            if root is not None:
                element = new_particle(schema_registry(), data_path.stem).with_field(
                    FieldValue("FileName", data_path.text)
                )
                obj = build_part(context, element, root, root, "Particles", fs=fs)
                if source_dir and obj.anno.particle.initialized:
                    obj.anno.particle["source_dir"] = source_dir
                    self.report({"WARNING"}, f"{path.name} is outside the mod and game folders; export it into the mod")
            else:
                ctx = build_context(context, None, fs)
                obj = bpy.data.objects.new(ctx.unique_name(data_path.stem), None)
                obj.empty_display_type = "SPHERE"
                obj.empty_display_size = 0.3
                context.scene.collection.objects.link(obj)
                obj.anno.kind = kinds.NONE
                obj.location = context.scene.cursor.location
                preview = build_preview(obj, data_path.text, ctx)
                if preview is None:
                    bpy.data.objects.remove(obj)
                    ctx.remove_created()
                    self.report({"ERROR"}, f"Cannot read {path.name}")
                    return {"CANCELLED"}
                set_input(preview, START, 0.0)
                set_input(preview, LOOP, True)  # no sequence drives it: keep it playing
                init_edit(obj, data_path.text, fs, source_dir)
            select_only(context, obj)
            self.report({"INFO"}, f"Imported {path.name}")
            return {"FINISHED"}
        except Exception:
            report_error(f"rdp import of {self.filepath} failed", logger=log)
            self.report({"ERROR"}, "RDP import failed (see log)")
            return {"CANCELLED"}


class ANNO_OT_export_rdp(bpy.types.Operator):
    bl_idname = "anno.export_rdp"
    bl_label = "Save .rdp"
    bl_description = "Write the active particle effect with its edits as an .rdp file"
    bl_options = {"REGISTER"}  # noqa: RUF012

    filepath: StringProperty(name="File", subtype="FILE_PATH", options={"SKIP_SAVE"})
    filter_glob: StringProperty(default="*.rdp", options={"HIDDEN"})
    use_in_cfg: BoolProperty(
        name="Use In Asset",
        default=True,
        description="Point the particle's FileName (and further edits) at the exported file",
    )

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        return edit_owner(context) is not None

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event) -> set[str]:
        owner = edit_owner(context)
        assert owner is not None
        source = DataPath.of(str(owner.anno.particle.source))
        mod = ProjectService(context).mod_root
        if not self.filepath:
            self.filepath = str(mod.joinpath(*source.text.split("/")) if mod is not None else Path(source.name))
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context: bpy.types.Context) -> set[str]:
        owner = edit_owner(context)
        if owner is None:
            return {"CANCELLED"}
        try:
            path = Path(bpy.path.abspath(self.filepath))
            if path.suffix.lower() != ".rdp":
                path = path.with_suffix(".rdp")
            data = edited_rdp(owner, context).write()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            relative = _project_relative(context, path)
            if relative is not None:
                forget_source(relative)
            if self.use_in_cfg:
                self._repoint(context, owner, path, relative)
            self.report({"INFO"}, f"Exported {path.name}")
            return {"FINISHED"}
        except Exception:
            report_error(f"rdp export to {self.filepath} failed", logger=log)
            self.report({"ERROR"}, "RDP export failed (see log)")
            return {"CANCELLED"}

    def _repoint(
        self, context: bpy.types.Context, owner: bpy.types.Object, path: Path, relative: DataPath | None
    ) -> None:
        if owner.anno.kind == kinds.PARTICLE:
            if relative is None:
                self.report({"WARNING"}, "Exported outside the mod and game folders: the asset still uses the old file")
                return
            fields = owner.anno.element.fields
            item = find_field(fields, "FileName")
            if item is not None:
                item.string_value = relative.text
            else:
                set_scalar(fields, "FileName", FieldKind.PATH, relative.text)
        text = relative.text if relative is not None else path.name
        source_dir = "" if relative is not None else str(path.parent)
        forget_source(DataPath.of(text))
        init_edit(owner, text, file_system(context, source_dir), source_dir)
        refresh(owner, context)


class ANNO_OT_reset_particle_edit(bpy.types.Operator):
    bl_idname = "anno.reset_particle_edit"
    bl_label = "Revert"
    bl_description = "Drop the unsaved edits and go back to the values of the source .rdp"
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        return edit_owner(context) is not None

    def execute(self, context: bpy.types.Context) -> set[str]:
        owner = edit_owner(context)
        assert owner is not None
        edit = owner.anno.particle
        try:
            init_edit(owner, str(edit.source), file_system(context, str(edit.source_dir)), str(edit.source_dir))
            refresh(owner, context)
        except Exception:
            report_error("particle edit revert failed", logger=log)
            self.report({"ERROR"}, "Revert failed (see log)")
            return {"CANCELLED"}
        return {"FINISHED"}


MENU_ITEMS = (
    MenuItem("IMPORT", "anno.import_rdp", "Anno Particle Effect (.rdp)", "IMPORT", 25),
    MenuItem("EXPORT", "anno.export_rdp", "Anno Particle Effect (.rdp)", "EXPORT", 60),
)
BPY_CLASSES = (ANNO_OT_import_rdp, ANNO_OT_export_rdp, ANNO_OT_reset_particle_edit)
REGISTER_PRIORITY = 30
