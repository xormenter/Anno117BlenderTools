"""ModSubFiles: sub-files that read from a mod are built into the .blend, never into the library cache."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

import bpy

from ...core.codecs.asset_reader import read_asset
from ...core.domain.data_path import DataPath
from ...core.infra.settings import Settings
from ...core.library.library_index import LibraryIndex
from ...core.schema.schema_registry import SchemaRegistry
from ...core.validation.issue import Issue
from ...core.vfs.layered_file_system import LayeredFileSystem
from ...core.vfs.path_resolver import model_path_candidates, texture_candidates
from ..mapping.asset_mapper import AssetMapper
from ..mapping.build_context import BuildContext
from ..mapping.instance_display import hide_helper_empties
from ..mapping.mapper_registry import MapperRegistry

if TYPE_CHECKING:
    from bpy.types import Collection, Context

    from .library_linker import LibraryLinker

log = logging.getLogger(__name__)


class ModSubFiles:
    """The SubFileProvider of an import with mod folders.

    A sub-file that needs any file of a mod (cfg, model or texture, its own or a nested one's) becomes a local
    collection, built anew by every import. All others come from ``library``, the cache of the game's files.
    """

    def __init__(
        self,
        fs: LayeredFileSystem,
        mods: LayeredFileSystem,
        settings: Settings,
        registry: SchemaRegistry,
        mappers: MapperRegistry,
        issues: list[Issue],
    ) -> None:
        self.fs = fs
        self.mods = mods
        self.settings = settings
        self.registry = registry
        self.mappers = mappers
        self.issues = issues
        self.library: LibraryLinker | None = None
        self._index = LibraryIndex(":memory:")  # only for the dependencies of the cfgs
        self._touches: dict[str, bool] = {}
        self._built: dict[str, Collection | None] = {}
        self._contexts: list[BuildContext] = []

    def scan(self, paths: list[DataPath]) -> list[DataPath]:
        """Read the dependencies of ``paths``; returns the sub-files (nested too) that need no mod file."""
        self._index.index_closure(self.fs, paths)
        for path in paths:
            self._needs_mod(path)
        return [DataPath(key) for key, needs in self._touches.items() if not needs]

    def _needs_mod(self, path: DataPath) -> bool:
        if path.key in self._touches:
            return self._touches[path.key]
        self._touches[path.key] = False  # a cfg that includes itself must not recurse
        candidates = [path]
        for dep in self._index.dependencies(path, "rdm"):
            candidates += model_path_candidates(dep)
        for dep in self._index.dependencies(path, "texture"):
            candidates += texture_candidates(dep, self.settings.texture_quality)
        nested = [self._needs_mod(DataPath(dep)) for dep in self._index.dependencies(path, "cfg")]
        needs = any(nested) or any(self.mods.exists(c) for c in candidates)
        self._touches[path.key] = needs
        return needs

    def instance_collection(self, data_path: DataPath) -> Collection | None:
        """The collection of ``data_path``: built here when it needs a mod file, else the library's."""
        if not self._needs_mod(data_path):
            return None if self.library is None else self.library.instance_collection(data_path)
        if data_path.key not in self._built:
            self._built[data_path.key] = None  # guards against a cycle while building
            if self.fs.exists(data_path):
                self._built[data_path.key] = self._build(data_path)
        return self._built[data_path.key]

    def _build(self, data_path: DataPath) -> Collection:
        scene = bpy.context.scene
        assert scene is not None
        collection = bpy.data.collections.new(f"ANNO_{data_path.stem}")
        ctx = BuildContext(
            registry=self.registry,
            mappers=self.mappers,
            fs=self.fs,
            settings=self.settings,
            collection=collection,
            sub_files=self,
        )
        self._contexts.append(ctx)
        ctx.track(collection)
        scene.collection.children.link(collection)
        try:
            AssetMapper().build_asset(read_asset(self.fs, data_path, self.registry, self.issues), ctx)
            ctx.resolve_refs()
            hide_helper_empties(collection)
        finally:
            scene.collection.children.unlink(collection)  # only its instances show it
            self.issues.extend(ctx.issues)
        return collection

    def start_queued_builds(self, context: Context, then: Callable[[], None] | None = None) -> bool:
        """Run the library builds still missing; True if a job started."""
        return False if self.library is None else self.library.start_queued_builds(context, then)

    def remove_created(self) -> None:
        """Cancel: delete everything built here."""
        for ctx in reversed(self._contexts):
            ctx.remove_created()
        self._contexts.clear()
        self._built.clear()
