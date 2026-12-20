"""Converts one cfg (graphics only) into a small cache .blend holding one asset-marked collection."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import bpy
import numpy as np
from mathutils import Vector

from ...core.domain.data_path import DataPath
from ...core.infra.settings import Settings
from ...core.infra.text_escape import unescape_text
from ...core.library.catalogs import catalog_id_for, catalog_path_for
from ...core.validation.issue import Issue, Severity
from ...core.vfs.file_source import FileSource, FileStat
from ...core.vfs.layered_file_system import LayeredFileSystem
from .. import kinds
from ..mapping.build_context import SubFileProvider
from ..mapping.instance_display import show_instance
from ..services.import_service import ImportService
from ..services.project_service import ProjectService
from .library_linker import cache_blend_path
from .shared_textures import share_images

if TYPE_CHECKING:
    from bpy.types import Collection, Context, Object, Scene

log = logging.getLogger(__name__)

PREVIEW_SIZE = 128
_SIBLING_SUFFIXES = (".ifo", ".fc", ".cf7")
_ID_TYPES = (
    "objects",
    "meshes",
    "materials",
    "images",
    "collections",
    "node_groups",
    "armatures",
    "lights",
    "cameras",
    "curves",
    "actions",
)

_KEEP_PREFIXES = ("AnnoPreview_",)  # shared node groups survive between entries of one worker

__all__ = ["CacheResult", "cache_blend_path", "make_project", "tags_for", "write_cache_blend"]


@dataclass(frozen=True, slots=True)
class CacheResult:
    """Outcome of one ``write_cache_blend``."""

    data_path: DataPath
    blend_path: Path
    preview_path: Path | None
    seconds: float
    tags: tuple[str, ...]
    issues: tuple[Issue, ...] = ()


class _GraphicsOnlySource:
    """FileSource wrapper that hides the ifo / fc siblings (a library entry is graphics only)."""

    def __init__(self, inner: FileSource) -> None:
        self.inner = inner
        self.name = inner.name

    def exists(self, path: DataPath) -> bool:
        return not path.text.lower().endswith(_SIBLING_SUFFIXES) and self.inner.exists(path)

    def read(self, path: DataPath) -> bytes:
        return self.inner.read(path)

    def stat(self, path: DataPath) -> FileStat:
        return self.inner.stat(path)

    def iter_files(self, prefix: DataPath | None = None, suffix: str = "") -> Iterator[DataPath]:
        return self.inner.iter_files(prefix, suffix)

    def iter_files_with_stat(
        self, prefix: DataPath | None = None, suffix: str = ""
    ) -> Iterator[tuple[DataPath, FileStat]]:
        return self.inner.iter_files_with_stat(prefix, suffix)

    def real_path(self, path: DataPath) -> Path | None:
        return self.inner.real_path(path)


class _GraphicsOnlyProject(ProjectService):
    """ProjectService over a given file system (graphics only) and explicit settings."""

    def __init__(self, context: Context, settings: Settings, fs: LayeredFileSystem) -> None:
        super().__init__(context)
        self.settings = settings
        self._fs = LayeredFileSystem([_GraphicsOnlySource(s) for s in fs.sources])

    def file_system(self) -> LayeredFileSystem:
        return self._fs


def tags_for(data_path: DataPath) -> tuple[str, ...]:
    """Asset tags of a cfg: the folder names below ``graphics`` (all folders when there is none)."""
    parts = data_path.key.split("/")[:-1]
    if "graphics" in parts:
        return tuple(parts[parts.index("graphics") + 1 :])
    return tuple(parts)


def make_project(settings: Settings, fs: LayeredFileSystem) -> ProjectService:
    """A graphics-only project; a worker builds one and passes it to every ``write_cache_blend`` (registry, mappers,
    catalog are then loaded once)."""
    return _GraphicsOnlyProject(bpy.context, settings, fs)


def write_cache_blend(
    data_path: DataPath,
    fs: LayeredFileSystem,
    out_path: Path,
    settings: Settings,
    *,
    previews: bool = True,
    sub_files: SubFileProvider | None = None,
    tags: Sequence[str] | None = None,
    project: ProjectService | None = None,
    textures: Path | None = None,
) -> CacheResult:
    """Import ``data_path`` (graphics only) and save it as ``out_path``; raises on failure.

    The .blend holds one collection ``ANNO_<stem>`` marked as asset (catalog, tags, 128 px preview). FILE parts
    become instances of ``sub_files`` collections (None: placeholders). Everything created is removed from the
    running session again, so a worker can call this for many entries. Never writes into the game folder.
    ``textures``: folder of the shared texture blends (``shared_textures``); None keeps every image in the entry.
    """
    started = time.perf_counter()
    context = bpy.context
    scene = context.scene
    assert scene is not None
    before = _snapshot()
    collection = bpy.data.collections.new(f"ANNO_{data_path.stem}")
    scene.collection.children.link(collection)
    issues: list[Issue] = []
    preview: Path | None = None
    tag_tuple = tuple(tags) if tags is not None else tags_for(data_path)
    try:
        project = project or make_project(settings, fs)
        ImportService(context, project, ensure_library=False).import_now(data_path, collection=collection)
        issues.extend(_scene_issues(scene))
        issues.extend(_link_sub_files(collection, sub_files, data_path))
        _strip_preview_state(collection)
        _hide_helper_empties(collection)
        _mark_asset(collection, data_path, tag_tuple)
        if textures is not None:
            share_images((i for i in bpy.data.images if i.as_pointer() not in before["images"]), textures)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if previews:
            preview = out_path.with_suffix(".png")
            if not _render_preview(scene, collection, preview, settings.preview_engine):
                preview = None
                msg = "Preview render failed"
                issues.append(Issue(Severity.WARNING, "library.no_preview", msg, path=data_path.text))
        temp = out_path.with_suffix(".tmp.blend")
        bpy.data.libraries.write(str(temp), {collection}, fake_user=True, path_remap="RELATIVE_ALL")
        temp.replace(out_path)
    finally:
        scene.anno_project.issues.clear()
        _remove_new(before)
    return CacheResult(data_path, out_path, preview, time.perf_counter() - started, tag_tuple, tuple(issues))


def _strip_preview_state(collection: Collection) -> None:
    """A cache blend holds no Actions, NLA preview tracks or sequence state: the preview is session-only."""
    for obj in collection.all_objects:
        if obj.animation_data is not None:
            obj.animation_data_clear()
        if str(obj.anno.kind) == kinds.ASSET:
            obj.anno.asset.active_sequence_uid = ""
            obj.anno.asset.sequence_conditions = 0
        obj.delta_rotation_euler = (0.0, 0.0, 0.0)
        obj.delta_location = (0.0, 0.0, 0.0)


def _hide_helper_empties(collection: Collection) -> None:
    """Instances draw the Empties of their collection: hide all but nested instances and missing-file cubes."""
    for obj in collection.all_objects:
        if obj.type == "EMPTY" and obj.instance_type != "COLLECTION" and obj.anno.kind != kinds.FILE:
            obj.hide_viewport = True


def _snapshot() -> dict[str, set[int]]:
    return {name: {i.as_pointer() for i in getattr(bpy.data, name)} for name in _ID_TYPES}


def _remove_new(before: dict[str, set[int]]) -> None:
    """Remove every datablock that did not exist in ``before``."""
    fresh = [
        i
        for name in _ID_TYPES
        for i in getattr(bpy.data, name)
        if i.as_pointer() not in before[name]
        and not i.name.startswith(_KEEP_PREFIXES)
        and not (name == "images" and i.library is not None)  # shared textures: linked once per worker
    ]
    try:
        bpy.data.batch_remove(fresh)
    except Exception:
        log.exception("could not remove the datablocks of a cache build")


def _scene_issues(scene: Scene) -> list[Issue]:
    return [
        Issue(Severity[str(i.severity)], str(i.code), str(i.message), str(i.element_uid) or None)
        for i in scene.anno_project.issues
    ]


def _file_name_of(obj: Object) -> str:
    for item in obj.anno.element.fields:
        if item.name == "FileName":
            return unescape_text(str(item.string_value))
    return ""


def _link_sub_files(collection: Collection, sub_files: SubFileProvider | None, owner: DataPath) -> list[Issue]:
    """Turn the FILE placeholders of ``collection`` into instances of their cache collections."""
    issues: list[Issue] = []
    if sub_files is None:
        return issues
    for obj in list(collection.all_objects):
        if obj.anno.kind != kinds.FILE:
            continue
        text = _file_name_of(obj)
        if not text:
            continue
        try:
            linked = sub_files.instance_collection(DataPath.of(text))
        except Exception as exc:
            log.exception("sub-file %s of %s failed", text, owner)
            linked = None
            issues.append(Issue(Severity.WARNING, "library.subfile_failed", f"{text}: {exc}", path=owner.text))
        if linked is None:
            msg = f"{text} is not available"
            issues.append(Issue(Severity.WARNING, "library.subfile_missing", msg, path=owner.text))
            continue
        show_instance(obj, linked)
    return issues


def _mark_asset(collection: Collection, data_path: DataPath, tags: tuple[str, ...]) -> None:
    collection.asset_mark()
    data = collection.asset_data
    assert data is not None
    data.description = data_path.text
    for tag in tags:
        data.tags.new(tag[:63], skip_if_exists=True)
    catalog = catalog_path_for(data_path)
    if catalog:
        data.catalog_id = catalog_id_for(catalog)
    collection.anno.data_path = data_path.text


def _engines(name: str) -> tuple[str, ...]:
    """Render engines to try for the preview, in order (EEVEE falls back to Workbench)."""
    if name.upper() == "WORKBENCH":
        return ("BLENDER_WORKBENCH",)
    return ("BLENDER_EEVEE", "BLENDER_WORKBENCH")


def _render_preview(scene: Scene, collection: Collection, png: Path, engine_name: str = "EEVEE") -> bool:
    """Render the collection to ``png`` (128 px, EEVEE, Workbench fallback) and set it as the asset preview."""
    names = {o.name for o in collection.all_objects}
    foreign = [o for o in scene.objects if o.name not in names]
    saved = [(o, o.hide_render, o.hide_viewport) for o in foreign]
    camera_data = bpy.data.cameras.new("ANNO_PREVIEW_CAM")
    camera = bpy.data.objects.new("ANNO_PREVIEW_CAM", camera_data)
    light_data = bpy.data.lights.new("ANNO_PREVIEW_SUN", "SUN")
    light = bpy.data.objects.new("ANNO_PREVIEW_SUN", light_data)
    render = scene.render
    old = (scene.camera, render.engine, render.resolution_x, render.resolution_y, render.filepath)
    old_transparent = render.film_transparent
    old_format = render.image_settings.file_format
    old_color = scene.display.shading.color_type
    try:
        for o in foreign:
            o.hide_render = True
            o.hide_viewport = True
        scene.collection.objects.link(camera)
        scene.collection.objects.link(light)
        assert bpy.context.view_layer is not None
        bpy.context.view_layer.update()
        _frame(camera, camera_data, light, bpy.context.evaluated_depsgraph_get())
        scene.camera = camera
        render.resolution_x = render.resolution_y = PREVIEW_SIZE
        render.resolution_percentage = 100
        render.film_transparent = True
        render.image_settings.file_format = "PNG"
        render.filepath = str(png)
        scene.display.shading.color_type = "TEXTURE"  # Workbench only; harmless for EEVEE
        rendered = False
        for engine in _engines(engine_name):
            try:
                render.engine = engine
                bpy.ops.render.render(write_still=True)
                rendered = png.is_file()
            except Exception:
                log.exception("preview render with %s failed", engine)
            if rendered:
                break
        return rendered and _apply_preview(collection, png)
    except Exception:
        log.exception("preview of %s failed", collection.name)
        return False
    finally:
        scene.camera, render.engine, render.resolution_x, render.resolution_y, render.filepath = old
        render.film_transparent = old_transparent
        render.image_settings.file_format = old_format
        scene.display.shading.color_type = old_color
        for o, hide_render, hide_viewport in saved:
            o.hide_render, o.hide_viewport = hide_render, hide_viewport
        for obj in (camera, light):
            bpy.data.objects.remove(obj)
        bpy.data.cameras.remove(camera_data)
        bpy.data.lights.remove(light_data)


def _frame(camera: Object, camera_data: bpy.types.Camera, light: Object, depsgraph: bpy.types.Depsgraph) -> None:
    """Orthographic isometric camera around the evaluated scene bounds, plus a sun."""
    low = Vector((1e9, 1e9, 1e9))
    high = Vector((-1e9, -1e9, -1e9))
    found = False
    for inst in depsgraph.object_instances:
        obj = inst.object
        if obj.type != "MESH" or obj.name.startswith("ANNO_PREVIEW"):
            continue
        for corner in obj.bound_box:
            point = inst.matrix_world @ Vector(corner)
            low = Vector([min(low[i], point[i]) for i in range(3)])
            high = Vector([max(high[i], point[i]) for i in range(3)])
            found = True
    center = (low + high) / 2 if found else Vector((0.0, 0.0, 0.0))
    radius = max((high - low).length / 2, 0.5) if found else 1.0
    direction = Vector((1.0, -1.0, 0.8)).normalized()
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = radius * 2.2
    camera_data.clip_start = 0.01
    camera_data.clip_end = radius * 10
    camera.location = center + direction * radius * 4
    camera.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
    light.rotation_euler = Vector((0.6, -0.4, -1.0)).to_track_quat("-Z", "Y").to_euler()
    light.data.energy = 3.0


def _apply_preview(collection: Collection, png: Path) -> bool:
    image = bpy.data.images.load(str(png))
    try:
        width, height = image.size
        pixels = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(pixels)
    finally:
        bpy.data.images.remove(image)
    preview = collection.preview_ensure()
    if preview is None:
        return False
    preview.image_size = (width, height)
    preview.image_pixels_float.foreach_set(pixels)
    return True
