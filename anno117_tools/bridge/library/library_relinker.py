"""load_post handler: re-point linked cache blends to this machine's cache dir."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import bpy

from ...core.domain.data_path import DataPath
from ..error_log import report_error
from ..mapping.instance_display import show_instance
from ..services.settings_provider import get_settings
from .library_linker import LibraryLinker, open_library, show_placeholder

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 60
_HANDLER_MARK = "_anno_library_relinker"
# ".../<12 hex fingerprint>/cfg/<data path>.blend" or ".../anno-cache/.../cfg/<data path>.blend"
_CACHE_PATH = re.compile(r"(?:^|/)(?:[0-9a-f]{12}|anno-cache(?:/[^/]+)*?)/cfg/(?P<rel>.+\.blend)$", re.IGNORECASE)


@dataclass(slots=True)
class RelinkReport:
    """Outcome of one relink pass."""

    relinked: list[str] = field(default_factory=list)
    missing: list[DataPath] = field(default_factory=list)


def cache_relative(filepath: str) -> str | None:
    """The part below ``cfg/`` of a cache blend path (``a/b/x.cfg.blend``), or None for foreign libraries."""
    normalized = filepath.replace("\\", "/")
    match = _CACHE_PATH.search(normalized)
    return None if match is None else match.group("rel")


def data_path_of(relative: str) -> DataPath:
    """``a/b/x.cfg.blend`` -> DataPath ``a/b/x.cfg``."""
    return DataPath.of(relative[: -len(".blend")])


def relink_libraries(cache_root: Path) -> RelinkReport:
    """Remap every Anno cache library to ``cache_root``; a missing blend turns its instances into placeholders.

    The existence check comes before ``reload()`` (J): ``Library.reload`` raises on a missing file.
    """
    report = RelinkReport()
    for library in list(bpy.data.libraries):
        relative = cache_relative(library.filepath)
        if relative is None:
            continue
        target = cache_root.joinpath("cfg", *relative.split("/"))
        data_path = data_path_of(relative)
        if not target.is_file():
            report.missing.append(data_path)
            for obj in bpy.data.objects:
                if obj.instance_type == "COLLECTION" and _uses(obj, library):
                    show_placeholder(obj)
            continue
        try:
            if Path(bpy.path.abspath(library.filepath)) != target:
                library.filepath = str(target)
                library.reload()
            report.relinked.append(data_path.text)
            _restore_instances(library)
        except Exception:
            report_error(f"cannot relink {library.filepath} to {target}", logger=log)
            report.missing.append(data_path)
    return report


def _uses(obj: bpy.types.Object, library: bpy.types.Library) -> bool:
    collection = obj.instance_collection
    return collection is not None and collection.library == library


def _restore_instances(library: bpy.types.Library) -> None:
    for obj in bpy.data.objects:
        if obj.anno.kind == "FILE" and _uses(obj, library):
            show_instance(obj, obj.instance_collection)  # also shrinks the axes of files saved by older versions


def _on_load_post(*_args: object) -> None:
    """Handler: relink after a file was opened. Never raises into Blender."""
    try:
        if not any(cache_relative(lib.filepath) is not None for lib in bpy.data.libraries):
            return
        settings = get_settings(bpy.context)
        index, service = open_library(settings)
        try:
            report = relink_libraries(service.cache_root)
            if report.missing and settings.game_dir is not None:
                linker = LibraryLinker(settings, index, service)
                for path in report.missing:
                    linker.instance_collection(path)  # queues the build when the entry is known
                linker.start_queued_builds(bpy.context)
                log.info("%d library blend(s) missing after load, build queued", len(report.missing))
        finally:
            index.close()
    except Exception:
        report_error("library relink after load failed", logger=log)


def register_extra() -> None:
    """Install the load_post handler."""
    unregister_extra()
    setattr(_on_load_post, _HANDLER_MARK, True)
    bpy.app.handlers.load_post.append(_on_load_post)


def unregister_extra() -> None:
    """Remove the load_post handler."""
    for handler in [h for h in bpy.app.handlers.load_post if getattr(h, _HANDLER_MARK, False)]:
        bpy.app.handlers.load_post.remove(handler)
