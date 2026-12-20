"""LibraryLinker: the SubFileProvider that links sub-files from the cache blends."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import bpy

from ...core.domain.data_path import DataPath
from ...core.infra.settings import Settings
from ...core.infra.text_escape import unescape_text
from ...core.library.library_index import EntryStatus, LibraryIndex
from .. import kinds
from ..error_log import report_error
from ..jobs.job import Job
from ..jobs.job_runner import start_job
from ..mapping.instance_display import show_instance

if TYPE_CHECKING:
    from bpy.types import Collection, Context, Object

    from .library_build_service import LibraryBuildService

log = logging.getLogger(__name__)


def cache_blend_path(cache_root: Path, data_path: DataPath) -> Path:
    """Where the cache blend of a cfg lives: ``<cache_root>/cfg/<data_path>.blend``."""
    return cache_root.joinpath("cfg", *data_path.text.split("/")).with_name(data_path.name + ".blend")


def file_data_path(obj: Object) -> DataPath | None:
    """The ``FileName`` of a FILE object's element as a DataPath, or None when empty or not a FILE."""
    if obj.anno.kind != kinds.FILE:
        return None
    for item in obj.anno.element.fields:
        if item.name == "FileName":
            text = unescape_text(str(item.string_value))
            return DataPath.of(text) if text else None
    return None


def show_placeholder(obj: Object) -> None:
    """Turn a FILE object into the bounds placeholder (cube Empty without instance)."""
    obj.instance_type = "NONE"
    obj.empty_display_type = "CUBE"
    obj.empty_display_size = 0.5


class LibraryLinker:
    """Returns the linked asset collection of a sub-file (read-only, one library per cfg, cached per session).

    Built entry: the cache blend is linked. Entry known but not built (or stale): ``None`` and the build is queued;
    ``start_queued_builds`` runs it and, when it finished, re-points the placeholder FILE objects.
    Unknown cfg or a failing link: ``None`` (placeholder + issue ``library.subfile_missing`` from the mapper).
    """

    def __init__(
        self,
        settings: Settings | None,
        index: LibraryIndex | None,
        build_service: LibraryBuildService | None,
        *,
        cache_root: Path | None = None,
    ) -> None:
        self.settings = settings
        self.index = index
        self.build_service = build_service
        if cache_root is None and build_service is not None:
            cache_root = build_service.cache_root
        if cache_root is None:
            raise ValueError("LibraryLinker needs a cache_root or a build service")
        self.cache_root = cache_root
        self._linked: dict[str, Collection] = {}
        self._queued: dict[str, DataPath] = {}

    @property
    def queued(self) -> tuple[DataPath, ...]:
        """Sub-files waiting for ``start_queued_builds``."""
        return tuple(self._queued.values())

    def instance_collection(self, data_path: DataPath) -> Collection | None:
        """The linked collection of ``data_path``'s cache blend; None while it is not built (build gets queued)."""
        cached = self._linked.get(data_path.key)
        if cached is not None:
            try:
                _ = cached.name
            except ReferenceError:
                del self._linked[data_path.key]
            else:
                return cached
        blend = cache_blend_path(self.cache_root, data_path)
        if not self._is_current(data_path, blend):
            self._queue_build(data_path)
            return None
        collection = self._link(data_path, blend)
        if collection is not None:
            self._linked[data_path.key] = collection
        return collection

    def start_queued_builds(self, context: Context, then: Callable[[], None] | None = None) -> bool:
        """Run one job for everything queued; its completion re-points the placeholders and then calls ``then``.
        True if a job started."""
        if self.build_service is None or not self._queued:
            return False
        paths = list(self._queued.values())
        self._queued.clear()
        start_job(context, self.build_service.ensure_built(paths), lambda job: self.after_build(job, paths, then))
        return True

    def after_build(self, job: Job, paths: list[DataPath], then: Callable[[], None] | None = None) -> None:
        """Completion callback of a build job: link the built entries, re-point their placeholders, call ``then``."""
        if job.error is not None or job.cancelled:
            log.warning("library build of %d sub-file(s) did not finish", len(paths))
            return
        for path in paths:
            self.repoint_placeholders(path)
        if then is not None:
            then()

    def repoint_placeholders(self, data_path: DataPath) -> int:
        """Give every FILE placeholder of ``data_path`` its instance now that the blend exists; returns the count."""
        targets = [
            o
            for o in bpy.data.objects
            if o.anno.kind == kinds.FILE and o.instance_type != "COLLECTION" and file_data_path(o) == data_path
        ]
        if not targets:
            return 0
        collection = self.instance_collection(data_path)
        if collection is None:
            return 0
        for obj in targets:
            show_instance(obj, collection)
        return len(targets)

    # ------------------------------------------------------------------ internals
    def _is_current(self, data_path: DataPath, blend: Path) -> bool:
        if not blend.is_file():
            return False
        if self.index is None:
            return True
        entry = self.index.get(data_path)
        return entry is None or entry.status is EntryStatus.BUILT

    def _queue_build(self, data_path: DataPath) -> None:
        if self.index is None or self.build_service is None or self.index.get(data_path) is None:
            log.warning("sub-file %s is not built and not in the library index", data_path)
            return
        self._queued.setdefault(data_path.key, data_path)

    @staticmethod
    def _link(data_path: DataPath, blend: Path) -> Collection | None:
        try:
            with bpy.data.libraries.load(str(blend), link=True, assets_only=True) as (src, dst):
                dst.collections = list(src.collections)[:1]
        except Exception:
            report_error(f"cannot link sub-file {data_path} from {blend}", logger=log)
            return None
        linked = [c for c in dst.collections if c is not None]
        return linked[0] if linked else None


def open_library(settings: Settings) -> tuple[LibraryIndex, LibraryBuildService]:
    """Open the library index of the cache dir (``library_index.sqlite``) and a build service on it."""
    from .library_build_service import LibraryBuildService  # local: the service imports this module

    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    index = LibraryIndex(settings.cache_dir / "library_index.sqlite")
    return index, LibraryBuildService(settings, index)
