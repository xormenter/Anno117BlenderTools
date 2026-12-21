"""ImportService: cfg (+ ifo, fc, rdm) -> Blender objects as a cancellable job."""

from __future__ import annotations

import logging
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import bpy

from ...core.codecs.asset_reader import LARGE_FILE_BYTES, read_asset
from ...core.domain.asset_document import ModelAsset
from ...core.domain.data_path import DataPath
from ...core.domain.element import Element
from ...core.errors import AnnoError
from ...core.geometry.rdm_mesh_reader import read_rdm_meshes
from ...core.library.library_index import LibraryIndex
from ...core.schema.field_spec import FieldKind
from ...core.schema.schema_registry import SchemaRegistry
from ...core.validation.issue import Issue, Severity
from ...core.vfs.directory_source import DirectorySource
from ...core.vfs.layered_file_system import LayeredFileSystem
from ...core.vfs.path_resolver import lod_paths, model_path_candidates
from ..error_log import report_error
from ..jobs.job import CancelToken, Job, JobGenerator, PhaseTimings, Progress
from ..jobs.job_runner import run_blocking
from ..jobs.worker_pool import WorkerPool
from ..library.library_linker import LibraryLinker, open_library
from ..library.mod_sub_files import ModSubFiles
from ..mapping.asset_mapper import AssetMapper
from ..mapping.build_context import BuildContext
from .project_service import ProjectService

if TYPE_CHECKING:
    from bpy.types import Collection, Context, Object

log = logging.getLogger(__name__)

POLL_SECONDS = 0.02


@dataclass(slots=True)
class _ImportState:
    """Mutable state of one running import (shared by the generator and the cleanup)."""

    cfg_file: Path | DataPath
    collection: Collection | None
    source_root: Path | None = None  # mod folder inferred from the file's location
    ctx: BuildContext | None = None
    pool: WorkerPool | None = None
    token: CancelToken | None = None
    linker: LibraryLinker | ModSubFiles | None = None
    mod_files: ModSubFiles | None = None  # builds the sub-files that read from a mod
    library_index: LibraryIndex | None = None
    keep_index: bool = False  # a queued build job still needs the index after the import
    issues: list[Issue] = field(default_factory=list)
    reported: list[Issue] = field(default_factory=list)  # what the run stored in the scene


@dataclass(slots=True)
class BatchResult:
    """Outcome of a batch import."""

    roots: list[Object] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)  # file names


class ImportService:
    """Builds the import job. Orchestration only: parsing, mapping and validation live in core and the mappers."""

    def __init__(self, context: Context, project: ProjectService | None = None, *, ensure_library: bool = True) -> None:
        self.context = context
        self.ensure_library = ensure_library  # False in library workers: they link sub-files themselves
        self.project = project or ProjectService(context)

    def needs_confirmation(self, cfg_file: Path | DataPath) -> bool:
        """True when the cfg or its ifo / fc is larger than 20 MB (B8): the operator asks before starting."""
        for suffix in (".cfg", ".ifo", ".fc"):
            try:
                if isinstance(cfg_file, DataPath):
                    size = self.project.file_system().stat(cfg_file.with_suffix(suffix)).size
                else:
                    size = cfg_file.with_suffix(suffix).stat().st_size
            except (OSError, AnnoError):
                continue
            if size > LARGE_FILE_BYTES:
                return True
        return False

    def import_now(self, cfg_file: Path | DataPath, *, collection: Collection | None = None) -> Object:
        """Blocking import. Returns the ASSET root; raises on failure."""
        root: Object = run_blocking(self.import_job(cfg_file, collection=collection))
        return root

    def import_job(self, cfg_file: Path | DataPath, *, collection: Collection | None = None) -> Job:
        """The import as a job. Its result is the ASSET root object."""
        return self._job(_ImportState(cfg_file, collection))

    def batch_job(self, cfg_files: list[Path]) -> Job:
        """Import several cfgs one after another. A failing one does not stop the rest; cancel removes all of them.

        Its result is a ``BatchResult``.
        """
        states: list[_ImportState] = []
        return Job(
            f"Import {len(cfg_files)} assets",
            lambda token: self._run_batch(token, cfg_files, states),
            lambda: self._cleanup_batch(states),
        )

    def _run_batch(self, token: CancelToken, cfg_files: list[Path], states: list[_ImportState]) -> JobGenerator:
        result = BatchResult()
        issues: list[Issue] = []
        total = len(cfg_files)
        for number, cfg_file in enumerate(cfg_files):
            state = _ImportState(cfg_file, None)
            states.append(state)
            job = self._job(state)
            try:
                while not job.done:
                    if token.cancelled:
                        job.cancel()
                        break
                    progress = job.step()
                    if progress is not None:
                        yield Progress(
                            progress.phase,
                            (number + progress.fraction) / total,
                            f"{number + 1}/{total} {cfg_file.name}",
                        )
            finally:
                if not job.done:  # the batch was closed while this file was running
                    job.cancel()
            issues.extend(state.reported)
            if job.error is None and not job.cancelled:
                result.roots.append(job.result)
            else:
                result.failed.append(cfg_file.name)
        self.project.store_issues(issues)
        view_layer = self.context.view_layer
        assert view_layer is not None
        for root in result.roots:
            root.select_set(True)
        if result.roots:
            view_layer.objects.active = result.roots[-1]
        return result

    def _job(self, state: _ImportState) -> Job:
        return Job(
            f"Import {state.cfg_file.name}",
            lambda token: self._run(token, state),
            lambda: self._cleanup(state),
        )

    def _cleanup_batch(self, states: list[_ImportState]) -> None:
        for state in reversed(states):
            self._cleanup(state)
            state.ctx = None

    # ------------------------------------------------------------------ phases

    def _run(self, token: CancelToken, st: _ImportState) -> JobGenerator:
        timings = PhaseTimings()
        st.token = token
        try:
            root = yield from self._phases(st, timings)
        except Exception as exc:
            report_error(f"import of {st.cfg_file} failed", logger=log)
            failure = Issue(Severity.ERROR, "import.failed", str(exc), path=str(st.cfg_file))
            st.reported = [*st.issues, failure]
            self.project.store_issues(st.reported)
            raise
        finally:
            if st.pool is not None:
                st.pool.shutdown()
            if st.library_index is not None and not st.keep_index:
                st.library_index.close()
        timings.mark(None)
        log.info("%s", timings.table(f"import {st.cfg_file}"))
        return root

    def _phases(self, st: _ImportState, timings: PhaseTimings) -> Any:
        yield Progress("resolve", 0.0, str(st.cfg_file))
        timings.mark("resolve")
        data_path, fs = self._resolve(st)
        registry = self.project.registry()
        st.pool = WorkerPool(self.project.settings.worker_count)

        yield Progress("parse", 0.05, data_path.name)
        timings.mark("parse")
        future = st.pool.submit(read_asset, fs, data_path, registry, st.issues)
        asset: ModelAsset = yield from self._wait(future, "parse", 0.05)

        yield Progress("gather", 0.2)
        timings.mark("gather")
        rdm_paths = self._gather_rdms(asset, registry, fs)

        yield Progress("ensure-lib", 0.22)
        timings.mark("ensure-lib")
        yield from self._ensure_lib(st, asset, fs)

        yield Progress("prefetch", 0.25, f"{len(rdm_paths)} models")
        timings.mark("prefetch")
        prefetched = yield from self._prefetch(st, rdm_paths, fs)

        yield Progress("build", 0.6)
        timings.mark("build")
        collection = st.collection or self._new_collection(data_path)
        ctx = BuildContext(
            registry=registry,
            mappers=self.project.mappers(),
            fs=fs,
            settings=self.project.settings,
            collection=collection,
            prefetched=prefetched,
            sub_files=st.linker,
        )
        st.ctx = ctx
        if st.collection is None:
            ctx.track(collection)
        root = AssetMapper().build_asset(asset, ctx)

        yield Progress("resolve-refs", 0.85)
        timings.mark("resolve-refs")
        ctx.resolve_refs()

        yield Progress("finalize", 0.95)
        timings.mark("finalize")
        assert self.context.view_layer is not None
        self.context.view_layer.update()
        self._select(root)
        if st.source_root is not None:
            self.project.remember_source(st.source_root)
        if st.linker is not None:
            st.keep_index = st.linker.start_queued_builds(self.context)
        st.reported = [*st.issues, *ctx.issues]
        self.project.store_issues(st.reported)
        yield Progress("done", 1.0)
        return root

    def _resolve(self, st: _ImportState) -> tuple[DataPath, LayeredFileSystem]:
        """B2: the data path and file system of the file (see ``ProjectService.resolve_source``)."""
        if isinstance(st.cfg_file, DataPath):
            return st.cfg_file, self.project.file_system()
        data_path, fs, st.source_root = self.project.resolve_source(st.cfg_file)
        return data_path, fs

    @staticmethod
    def _wait(future: Future[Any], phase: str, fraction: float) -> Any:
        """Yield progress until ``future`` is done; return (or raise) its outcome."""
        while True:
            try:
                return future.result(timeout=POLL_SECONDS)
            except FutureTimeout:
                yield Progress(phase, fraction)

    @staticmethod
    def _gather_rdms(asset: ModelAsset, registry: SchemaRegistry, fs: LayeredFileSystem) -> list[DataPath]:
        """Existing rdm files (with their LODs) referenced by PATH fields of role ``rdm`` in the cfg."""
        texts: dict[str, None] = {}
        _collect_paths(asset.graphics.root, registry, texts)
        found: dict[DataPath, None] = {}
        for text in texts:
            for candidate in model_path_candidates(text):
                if fs.exists(candidate):
                    for lod in lod_paths(candidate, fs):
                        found.setdefault(lod)
                    break
        return list(found)

    def _ensure_lib(self, st: _ImportState, asset: ModelAsset, fs: LayeredFileSystem) -> Any:
        """Phase ensure-lib: build the sub-files (FILE cfgs) the library does not have yet.

        Waits for the build job inside this job. Any failure only leaves the FILE objects as placeholders.
        """
        settings = self.project.settings
        paths = _collect_file_paths(asset.graphics.root)
        if not self.ensure_library or not paths:
            return
        try:
            paths = self._add_mod_sub_files(st, fs, paths)
            if settings.game_dir is None or not paths:
                return
            index, service = open_library(settings)
            st.library_index = index
            linker = LibraryLinker(settings, index, service)
            if st.mod_files is None:
                st.linker = linker
            else:
                st.mod_files.library = linker
            index.index_closure(LayeredFileSystem([DirectorySource(settings.game_dir, "game")]), paths)
            known = [p for p in paths if index.get(p) is not None]
            if not known:
                return
            job = service.ensure_built(known)
            while not job.done:
                if st.token is not None and st.token.cancelled:
                    job.cancel()
                    return
                progress = job.step()
                if progress is not None:
                    yield Progress("ensure-lib", 0.22, progress.message)
            if job.error is not None:
                raise job.error
        except Exception as exc:
            report_error(f"library build for the sub-files of {st.cfg_file} failed", logger=log)
            st.issues.append(Issue(Severity.WARNING, "library.build_failed", str(exc), path=str(st.cfg_file)))

    def _add_mod_sub_files(self, st: _ImportState, fs: LayeredFileSystem, paths: list[DataPath]) -> list[DataPath]:
        """With mod folders, put ``ModSubFiles`` in front of the library; returns what the library has to build."""
        mods = [source for source in fs.sources if source.name != "game"]
        if not mods:
            return paths
        files = ModSubFiles(
            fs,
            LayeredFileSystem(mods),
            self.project.settings,
            self.project.registry(),
            self.project.mappers(),
            st.issues,
        )
        st.mod_files = st.linker = files
        return files.scan(paths)

    def _prefetch(self, st: _ImportState, paths: list[DataPath], fs: LayeredFileSystem) -> Any:
        """Read and decode every rdm on the pool. A failing one becomes an issue; the mapper shows a placeholder."""
        assert st.pool is not None
        prefetched: dict[DataPath, object] = {}
        futures = st.pool.map(lambda p: read_rdm_meshes(fs.read(p)), paths)
        for index, (path, future) in enumerate(zip(paths, futures, strict=True)):
            fraction = 0.25 + 0.35 * (index / max(1, len(paths)))
            try:
                prefetched[path] = yield from self._wait(future, "prefetch", fraction)
            except Exception as exc:
                report_error(f"cannot read model {path}", logger=log)
                st.issues.append(Issue(Severity.ERROR, "import.model_unreadable", f"{path}: {exc}", path=path.text))
        return prefetched

    def _new_collection(self, data_path: DataPath) -> Collection:
        collection = bpy.data.collections.new(data_path.stem)
        assert self.context.scene is not None
        self.context.scene.collection.children.link(collection)
        return collection

    def _select(self, root: Object) -> None:
        view_layer = self.context.view_layer
        assert view_layer is not None
        for obj in view_layer.objects:
            obj.select_set(False)
        root.select_set(True)
        view_layer.objects.active = root

    @staticmethod
    def _cleanup(st: _ImportState) -> None:
        """Cancel or failure: remove everything this import created."""
        if st.pool is not None:
            st.pool.shutdown()
        if st.ctx is not None:
            st.ctx.remove_created()
            st.ctx = None
        if st.mod_files is not None:
            st.mod_files.remove_created()


def _collect_file_paths(element: Element) -> list[DataPath]:
    """``FileName`` of every FILE element below ``element`` (each cfg once)."""
    found: dict[DataPath, None] = {}
    if element.spec == "FILE":
        name = element.value("FileName")
        if isinstance(name, str) and name:
            found.setdefault(DataPath.of(name))
    for child_list in element.lists:
        for child in child_list.items:
            for path in _collect_file_paths(child):
                found.setdefault(path)
    return list(found)


def _collect_paths(element: Element, registry: SchemaRegistry, out: dict[str, None]) -> None:
    """PATH values of role ``rdm`` in ``element`` and everything below it."""
    if registry.has_spec(element.spec):
        spec = registry.spec(element.spec)
        for value in element.fields:
            field_spec = spec.field(value.key)
            if (
                field_spec is not None
                and field_spec.kind == FieldKind.PATH
                and field_spec.path_role == "rdm"
                and isinstance(value.value, str)
                and value.value
            ):
                out.setdefault(value.value)
    for child_list in element.lists:
        for child in child_list.items:
            _collect_paths(child, registry, out)
