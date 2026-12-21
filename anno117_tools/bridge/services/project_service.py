"""ProjectService: settings, layered file system, schema registry and game catalogs of one project."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from ...core.domain.data_path import DataPath
from ...core.errors import AnnoError
from ...core.game_data.asset_index import AssetIndex
from ...core.game_data.modops_overlay import ModOpsOverlay
from ...core.infra.cache_directory import CacheDirectory
from ...core.infra.settings import Settings
from ...core.materials.shader_catalog import ShaderCatalog
from ...core.schema.schema_registry import SchemaRegistry
from ...core.validation.issue import Issue, Severity
from ...core.vfs.directory_source import DirectorySource
from ...core.vfs.layered_file_system import LayeredFileSystem
from ...core.vfs.path_resolver import infer_mod_root, is_inside, relative_data_path
from ..error_log import report_error
from ..mapping.mapper_registry import MapperRegistry
from ..session_state import get_session
from .settings_provider import get_settings

if TYPE_CHECKING:
    from bpy.types import Context

log = logging.getLogger(__name__)

ASSETS_XML = ("data", "base", "config", "export", "assets.xml")
# same asset format; holds the Wwise events (template "Audio") that sound track elements refer to
AUDIO_XML = ("data", "base", "config", "export", "audio_generated.xml")


class ProjectService:
    """Everything the import / export services need that depends on the current settings and scene."""

    def __init__(self, context: Context) -> None:
        self.context = context
        self.settings: Settings = get_settings(context)
        self._registry: SchemaRegistry | None = None
        self._mappers: MapperRegistry | None = None
        self._catalog: ShaderCatalog | None = None
        self._asset_index: AssetIndex | None = None
        self._asset_index_loaded = False

    @property
    def mod_root(self) -> Path | None:
        """The mod folder of the scene, None when unset."""
        text = str(self.context.scene.anno_project.mod_root)
        return Path(bpy_abspath(text)) if text else None

    @property
    def mod_roots(self) -> list[Path]:
        """Existing mod folders to read from: the mod folder first, then those that imports came from."""
        remembered = str(self.context.scene.anno_project.source_roots).splitlines()
        roots = [r for r in (self.mod_root, *(Path(t) for t in remembered if t)) if r is not None and r.is_dir()]
        return list(dict.fromkeys(roots))

    def resolve_source(self, file: Path) -> tuple[DataPath, LayeredFileSystem, Path | None]:
        """The data path of ``file``, a file system that reads it and its mod, and that mod folder if inferred.

        A file outside the mod and game folders brings its own mod folder (see ``infer_mod_root``). Without one
        it keeps its name and is read from its own folder.
        """
        base = self.file_system()
        known = [*self.mod_roots, *([self.game_dir] if self.game_dir is not None else [])]
        root = infer_mod_root(file)
        # a known folder that merely contains the file wins, unless the file's mod says so with a modinfo.json
        if root is not None and not (root / "modinfo.json").is_file() and any(is_inside(root, k) for k in known):
            root = None
        if root is not None and root not in known:
            relative = relative_data_path(file, [root])
            if relative is not None:
                return relative, LayeredFileSystem([DirectorySource(root, "mod"), *base.sources]), root
        relative = relative_data_path(file, known)
        if relative is not None:
            return relative, base, None
        log.info("%s is outside the mod and game folders; reading it from its own folder", file)
        return DataPath.of(file.name), LayeredFileSystem([DirectorySource(file.parent, "file"), *base.sources]), None

    def remember_source(self, root: Path) -> None:
        """Keep reading from ``root``. It does not become the mod folder: the user is asked about that."""
        project = self.context.scene.anno_project
        if str(root) not in str(project.source_roots).splitlines():
            project.source_roots = "\n".join([*str(project.source_roots).splitlines(), str(root)])

    @property
    def game_dir(self) -> Path | None:
        """The configured game folder."""
        return self.settings.game_dir

    def file_system(self) -> LayeredFileSystem:
        """``[mod folders (see mod_roots), game folder (if set)]``."""
        sources: list[DirectorySource] = []
        sources.extend(DirectorySource(mod, "mod") for mod in self.mod_roots)
        if self.game_dir is not None:
            sources.append(DirectorySource(self.game_dir, "game"))
        return LayeredFileSystem(sources)

    def registry(self) -> SchemaRegistry:
        """The schema registry, loaded once per service."""
        if self._registry is None:
            self._registry = SchemaRegistry.load_default()
        return self._registry

    def mappers(self) -> MapperRegistry:
        """The discovered mappers, once per service."""
        if self._mappers is None:
            self._mappers = MapperRegistry.discover()
        return self._mappers

    def catalog(self) -> ShaderCatalog | None:
        """The shader catalog (cached in the cache dir), None without a game folder."""
        if self._catalog is None and self.game_dir is not None:
            cache = CacheDirectory(self.settings.cache_dir).subdir("catalog") / "shader_catalog.json"
            shaders = self.game_dir / "data" / "shaders"
            stamp = f"{shaders.stat().st_mtime_ns}" if shaders.is_dir() else "none"
            self._catalog = ShaderCatalog.load_or_build(DirectorySource(self.game_dir, "game"), cache, stamp)
        return self._catalog

    def asset_index(self) -> AssetIndex | None:
        """The GUID index of assets.xml (cached in the cache dir); None when the file is missing or unreadable."""
        if self._asset_index_loaded:
            return self._asset_index
        self._asset_index_loaded = True
        if self.game_dir is None:
            return None
        xml = self.game_dir.joinpath(*ASSETS_XML)
        if not xml.is_file():
            return None
        # One loaded index per session while assets.xml is unchanged: services are created per call (every panel
        # redraw, so every frame during playback), and loading the cached index took ~200 ms each time.
        memo = get_session().asset_indexes
        key = (str(xml), str(self.settings.cache_dir))
        try:
            stat = xml.stat()
            stamp: tuple[int, int] | None = (stat.st_size, stat.st_mtime_ns)
        except OSError:
            stamp = None
        found = memo.get(key)
        if stamp is not None and found is not None and found[0] == stamp:
            self._asset_index = found[1]
            return self._asset_index
        memo.pop(key, None)
        cache = CacheDirectory(self.settings.cache_dir).subdir("catalog") / "asset_index.json"
        try:
            self._asset_index = AssetIndex.load_or_build(xml, cache)
        except AnnoError:
            report_error(f"cannot load the asset index from {xml}", logger=log)
            return None
        if stamp is not None:
            memo[key] = (stamp, self._asset_index)
        return self._asset_index

    def known_guids(self) -> frozenset[int] | None:
        """GUIDs of the asset index plus those of the mod folder's ModOps patches; None without an index."""
        index = self.asset_index()
        if index is None:
            return None
        mod = self.mod_root
        if mod is None or not mod.is_dir():
            return index.guids()
        try:
            overlay = ModOpsOverlay.read(mod, index.resolve)
        except Exception:
            report_error(f"cannot read the ModOps overlay of {mod}", logger=log)
            return index.guids()
        return index.guids() | frozenset(overlay.records())

    def ensure_ready(self) -> list[Issue]:
        """Check the game folder (B5): ``data/`` is required, ``data/shaders/`` gives a warning."""
        game = self.game_dir
        if game is None:
            return [Issue(Severity.ERROR, "project.no_game_dir", "No game folder is set in the add-on preferences.")]
        if not (game / "data").is_dir():
            return [
                Issue(
                    Severity.ERROR,
                    "project.no_data_dir",
                    f"The game folder has no 'data' folder: {game}",
                    path=str(game),
                )
            ]
        if not (game / "data" / "shaders").is_dir():
            return [
                Issue(
                    Severity.WARNING,
                    "project.no_shaders",
                    "The game folder has no 'data/shaders' folder; materials fall back to generic ones.",
                    path=str(game),
                )
            ]
        return []

    def store_issues(self, issues: Iterable[Issue]) -> None:
        """Replace ``scene.anno_project.issues`` with ``issues``."""
        items = self.context.scene.anno_project.issues
        items.clear()
        for issue in issues:
            item = items.add()
            item.severity = issue.severity.name
            item.code = issue.code
            item.message = issue.message
            item.element_uid = issue.element_uid or ""
            item.fix_id = issue.fix_id or ""


def bpy_abspath(text: str) -> str:
    """Resolve a Blender path (``//`` is relative to the .blend file)."""
    import bpy

    return bpy.path.abspath(text)
