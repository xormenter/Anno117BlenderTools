"""anno.export_mesh and anno.export_texture: write rdm / dds files to a data path the user chooses."""

import logging

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty

from ...bridge import kinds
from ...bridge.error_log import report_error
from ...bridge.services.manual_export_service import ManualExportService, model_data_path, shown_level
from ...bridge.services.project_service import ProjectService
from ...core.errors import AnnoError
from ..menus.menu_item import MenuItem

log = logging.getLogger(__name__)

_MODEL_KINDS = (kinds.MODEL, kinds.CLOTH)


def model_of(obj: bpy.types.Object | None) -> bpy.types.Object | None:
    """The MODEL/CLOTH object of a selection: the model itself, or the model owning a selected mesh child."""
    if obj is None:
        return None
    if obj.anno.kind in _MODEL_KINDS:
        return obj
    parent = obj.parent
    if obj.type == "MESH" and obj.anno.kind == kinds.NONE and parent is not None and parent.anno.kind in _MODEL_KINDS:
        return parent
    return None


def _lod_items(_self: object, context: bpy.types.Context) -> list[tuple[str, str, str]]:
    model = model_of(context.active_object)
    levels = sorted({int(i.lod) for i in model.anno.model.lods}) if model is not None else []
    _lod_items.cache = [(str(n), f"LOD {n}", f"Write the mesh of LOD {n}") for n in levels or [0]]  # type: ignore[attr-defined]
    return _lod_items.cache  # type: ignore[attr-defined]  # Blender needs the strings kept alive


def _on_lod(self: "ANNO_OT_export_mesh", context: bpy.types.Context) -> None:
    model = model_of(context.active_object)
    if model is not None:
        self.data_path = model_data_path(model, int(self.lod))


class ANNO_OT_export_mesh(bpy.types.Operator):
    bl_idname = "anno.export_mesh"
    bl_label = "Export Mesh..."
    bl_description = (
        "Write one LOD mesh of the selected model as rdm to a chosen data path (other LODs are not written)"
    )
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    lod: EnumProperty(name="LOD", items=_lod_items, update=_on_lod, options={"SKIP_SAVE"})
    data_path: StringProperty(name="Data Path", options={"SKIP_SAVE"})
    override_game: BoolProperty(name="Override Game File", default=False, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        if model_of(context.active_object) is None:
            cls.poll_message_set("Select the mesh of an Anno model")
            return False
        if ProjectService(context).mod_root is None:
            cls.poll_message_set("Set a mod folder first")
            return False
        return True

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event) -> set[str]:
        model = model_of(context.active_object)
        self.lod = str(shown_level(model))
        if not self.data_path:
            self.data_path = model_data_path(model, int(self.lod))
        return context.window_manager.invoke_props_dialog(self, width=600)

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            model = model_of(context.active_object)
            service = ManualExportService(context)
            written = service.export_mesh(model, self.data_path, level=int(self.lod), override_game=self.override_game)
            gaps = service.lod_gaps(model)
        except AnnoError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        except Exception:
            report_error("mesh export failed", logger=log)
            self.report({"ERROR"}, "Mesh export failed (see log)")
            return {"CANCELLED"}
        text = f"Wrote {written[0].name}; export the asset to update the cfg"
        if gaps:
            self.report({"WARNING"}, f"{text}. {', '.join(gaps)}")
        else:
            self.report({"INFO"}, text)
        return {"FINISHED"}


class ANNO_OT_export_texture(bpy.types.Operator):
    bl_idname = "anno.export_texture"
    bl_label = "Export Texture..."
    bl_description = "Write this texture as dds to a chosen path in the mod folder"
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    image_name: StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    data_path: StringProperty(name="Data Path (.psd)", options={"SKIP_SAVE"})
    override_game: BoolProperty(name="Override Game File", default=False, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        if ProjectService(context).mod_root is None:
            cls.poll_message_set("Set a mod folder first")
            return False
        return True

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event) -> set[str]:
        image = bpy.data.images.get(self.image_name)
        if image is not None and not self.data_path:
            self.data_path = str(image.anno.data_path)
        return context.window_manager.invoke_props_dialog(self, width=600)

    def execute(self, context: bpy.types.Context) -> set[str]:
        image = bpy.data.images.get(self.image_name)
        if image is None:
            self.report({"ERROR"}, "Image not found")
            return {"CANCELLED"}
        try:
            ManualExportService(context).export_texture(image, self.data_path, override_game=self.override_game)
        except AnnoError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        except Exception:
            report_error("texture export failed", logger=log)
            self.report({"ERROR"}, "Texture export failed (see log)")
            return {"CANCELLED"}
        self.report({"INFO"}, "Texture written; export the asset to update the cfg")
        return {"FINISHED"}


MENU_ITEMS = (
    MenuItem("EXPORT", "anno.export_mesh", "Anno Mesh (.rdm)...", "MESH_DATA", 40),
    MenuItem("OBJECT_CONTEXT", "anno.export_mesh", "Export Mesh...", "MESH_DATA", 12, _MODEL_KINDS),
    MenuItem("OBJECT_CONTEXT", "anno.export_mesh", "Export Mesh...", "MESH_DATA", 12, (kinds.NONE,), True),
)
BPY_CLASSES = (ANNO_OT_export_mesh, ANNO_OT_export_texture)
REGISTER_PRIORITY = 30
