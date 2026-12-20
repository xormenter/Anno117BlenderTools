"""ManualExportService: write one mesh (one LOD) or one texture to a data path the user chose.

The asset export never writes rdm or dds files; this is the only place that does.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import bpy

from ...core.domain.data_path import DataPath
from ...core.errors import ExportBlockedError
from ...core.schema.field_spec import FieldKind
from ...core.validation.issue import Severity
from .. import kinds
from ..mapping.extract_context import ExtractContext, ImageExport, MeshExport
from ..mapping.lod_files import level_path, lod_gaps, mesh_object_of
from ..mapping.model_mesh_flow import export_model_mesh
from ..properties.field_access import set_scalar
from .export_service import ExportService, destination_of, plan_mesh
from .export_steps import PlannedFile, texture_step
from .lod_service import ensure_lod
from .project_service import ProjectService

if TYPE_CHECKING:
    from bpy.types import Context, Image, Mesh, Object

UNEXPORTED_KEY = "anno_unexported"  # image custom property: assigned in Blender, no dds written yet
_MODEL_KINDS = (kinds.MODEL, kinds.CLOTH)
_MOD_MARKER = "modgraphics"  # paths containing it are mod files, even if the game folder has them


def _lod_holder(obj: Object) -> Object:
    """The object holding the LOD list: the model itself, or (older files) its mesh child."""
    return obj if len(obj.anno.model.lods) else mesh_object_of(obj)


def shown_level(obj: Object) -> int:
    """The LOD level the model displays."""
    model = _lod_holder(obj).anno.model
    return int(model.active_lod) if len(model.lods) else 0


def model_data_path(obj: Object, level: int | None = None) -> str:
    """The suggested rdm path of ``level`` (default: the shown LOD; "" for a mesh that never had a file)."""
    return level_path(_lod_holder(obj), shown_level(obj) if level is None else level)


class ManualExportService:
    """Writes into the mod folder and repoints the Blender data to the new files."""

    def __init__(self, context: Context) -> None:
        self.context = context
        self.project = ProjectService(context)

    def export_mesh(
        self, obj: Object, path_text: str, *, level: int | None = None, override_game: bool = False
    ) -> list[DataPath]:
        """Write the mesh of LOD ``level`` (default: the shown one) to ``path_text``. Other levels are untouched."""
        path = DataPath.of(path_text.strip())
        if not path.text or path.suffix != ".rdm":
            raise ExportBlockedError("choose a data path ending in .rdm", path=path_text)
        mesh_obj = mesh_object_of(obj)
        mesh = mesh_obj.data
        shown = shown_level(obj)
        level = shown if level is None else level
        if level != shown:
            holder = _lod_holder(obj)
            if not ensure_lod(holder, level):
                raise ExportBlockedError(f"{obj.name}: LOD {level} has no mesh to write")
            mesh = next(i.mesh for i in holder.anno.model.lods if int(i.lod) == level)
        ctx = self._context()
        export_model_mesh(mesh_obj, ctx.load(obj.anno.element), ctx)
        errors = [i for i in ctx.issues if i.severity == Severity.ERROR]
        if errors:
            raise ExportBlockedError(errors[0].message)
        edited: MeshExport | None = next((e for e in ctx.mesh_exports if e.mesh == mesh), None)
        if edited is not None:
            edited.data_path = path
            planned = plan_mesh(edited)
        else:  # unedited: the file this very mesh was loaded from
            source = str(mesh.anno.data_path)
            if not source:
                raise ExportBlockedError(f"{obj.name} has no geometry to write")
            planned = PlannedFile(path, self.project.file_system().read(DataPath.of(source).with_suffix(".rdm")))
        written = self._write([planned], override_game)
        self._repoint(mesh_obj, mesh, level, path)
        return written

    def lod_gaps(self, obj: Object) -> list[str]:
        """Levels of ``obj`` still showing the game's mesh under its LOD 0 in the mod folder."""
        mod = self.project.mod_root
        return [] if mod is None else lod_gaps(obj, mod, self.project.game_dir)

    def export_texture(self, image: Image, path_text: str, *, override_game: bool = False) -> list[DataPath]:
        """Encode ``image`` to ``<path>_0.dds`` and point every material using it at ``path_text`` (.psd)."""
        text = path_text.strip()
        if text.lower().endswith(".dds"):
            text = text[:-4].removesuffix("_0") + ".psd"
        path = DataPath.of(text)
        if not path.text or path.suffix != ".psd":
            raise ExportBlockedError("choose a data path ending in .psd (or .dds)", path=path_text)
        ctx = self._context()
        ctx.image_exports.append(ImageExport(path, image, str(image.anno.role) or "diffuse"))
        previous = str(image.anno.source_hash)
        image.anno.source_hash = ""  # always encode, also an unedited image going to a new path
        try:
            written = self._write(texture_step.plan_textures(ctx), override_game)
        except Exception:
            image.anno.source_hash = previous
            raise
        image.anno.data_path = path.text
        if UNEXPORTED_KEY in image:
            del image[UNEXPORTED_KEY]
        for mat in bpy.data.materials:
            for item in mat.anno.element.fields:
                if item.image == image and FieldKind(item.kind) is FieldKind.PATH:
                    item.string_value = path.text
                    item.text_override = ""
        return written

    def _context(self) -> ExtractContext:
        return ExtractContext(
            registry=self.project.registry(),
            mappers=self.project.mappers(),
            settings=self.project.settings,
            depsgraph=self.context.evaluated_depsgraph_get(),
        )

    def _write(self, planned: list[PlannedFile], override_game: bool) -> list[DataPath]:
        target_root = ExportService(self.context).target_root(None)
        game = self.project.game_dir
        if game is not None and not override_game:
            for item in planned:
                if _MOD_MARKER in item.data_path.text.lower():
                    continue
                if destination_of(game, item.data_path).is_file():
                    raise ExportBlockedError(
                        f"{item.data_path.text} is a game file; choose a new path or allow the override",
                        path=item.data_path.text,
                    )
        written, skipped = ExportService.write_files(planned, target_root)
        return [*written, *skipped]

    @staticmethod
    def _repoint(source: Object, mesh: Mesh, level: int, path: DataPath) -> None:
        """Point ``source`` and every model sharing ``mesh`` at the new file of this level."""
        mesh.anno.data_path = path.text
        for obj in list(bpy.data.objects):
            if str(obj.anno.kind) not in _MODEL_KINDS:
                continue
            mesh_obj = mesh_object_of(obj)
            lods = _lod_holder(obj).anno.model.lods
            if mesh_obj != source and mesh_obj.data != mesh and all(i.mesh != mesh for i in lods):
                continue
            for item in lods:
                if int(item.lod) == level:
                    item.data_path = path.text
            if level != 0:
                continue
            field = obj.anno.element.fields.get("FileName")
            if field is not None:
                field.string_value = path.text
                field.text_override = ""
            else:
                set_scalar(obj.anno.element.fields, "FileName", FieldKind.STRING, path.text)
