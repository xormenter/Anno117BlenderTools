"""ExportService: scene tree -> cfg / ifo / fc (and new animation) files in the mod folder, as a job."""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ...core.codecs.asset_reader import asset_files
from ...core.domain.asset_document import ModelAsset
from ...core.domain.data_path import DataPath
from ...core.domain.uid import new_uid
from ...core.errors import AnnoError, ExportBlockedError, WriteError
from ...core.geometry.rdm_mesh_writer import write_rdm_mesh
from ...core.geometry.rdm_meta import RdmMeta
from ...core.geometry.vertex_format import VertexFormat
from ...core.validation.issue import Issue, Severity
from ...core.validation.validation_target import ValidationTarget
from ...core.validation.validator import Validator
from ...core.vfs.path_resolver import is_inside
from .. import kinds
from ..error_log import report_error
from ..jobs.job import CancelToken, Job, JobGenerator, PhaseTimings, Progress
from ..jobs.job_runner import run_blocking
from ..mapping.asset_mapper import AssetMapper
from ..mapping.extract_context import ExtractContext, MeshExport
from ..mapping.lod_files import lod_gaps
from ..mesh.mesh_hash import mesh_content_hash
from ..textures.texture_export import image_hash
from ..validation.bridge_rules import run_bridge_rules
from .export_steps import PlannedFile, bounds_step
from .project_service import ProjectService

if TYPE_CHECKING:
    from bpy.types import Context, Object

log = logging.getLogger(__name__)

TEMP_PREFIX = ".anno_tmp_"


@dataclass(frozen=True, slots=True)
class ExportReport:
    """Outcome of one export: files written, files skipped because identical, and all issues found."""

    written: tuple[DataPath, ...]
    skipped: tuple[DataPath, ...]
    issues: tuple[Issue, ...]
    target_root: Path | None = None


class ExportService:
    """Builds the export job. Any failure to extract or encode blocks this asset only (docs/architecture.md)."""

    def __init__(self, context: Context, project: ProjectService | None = None) -> None:
        self.context = context
        self.project = project or ProjectService(context)

    def export_now(
        self,
        root: Object,
        *,
        target_root: Path | None = None,
        cfg_file: Path | None = None,
        force_warnings: bool = False,
        block_on_warnings: bool = False,
    ) -> ExportReport:
        """Blocking export. Raises ``ExportBlockedError`` when nothing may be written."""
        job = self.export_job(
            root,
            target_root=target_root,
            cfg_file=cfg_file,
            force_warnings=force_warnings,
            block_on_warnings=block_on_warnings,
        )
        report: ExportReport = run_blocking(job)
        return report

    def export_job(
        self,
        root: Object,
        *,
        target_root: Path | None = None,
        cfg_file: Path | None = None,
        force_warnings: bool = False,
        block_on_warnings: bool = False,
    ) -> Job:
        """The export as a job whose result is an ``ExportReport``.

        Errors always block. Warnings block only when the caller asks (``block_on_warnings``, the operator option)
        and ``force_warnings`` is False.

        ``cfg_file`` writes the cfg exactly to that file and the ifo / fc next to it with the same stem, instead of
        under the asset's data path; animation clips still go to their data path in the mod folder.
        """
        return Job(
            f"Export {root.name}",
            lambda token: self._run(token, root, target_root, cfg_file, force_warnings, block_on_warnings),
        )

    # ------------------------------------------------------------------ phases

    def _run(
        self,
        token: CancelToken,
        root: Object,
        target: Path | None,
        cfg_file: Path | None,
        force_warnings: bool,
        block_on_warnings: bool,
    ) -> JobGenerator:
        timings = PhaseTimings()
        yield Progress("extract", 0.0, root.name)
        timings.mark("extract")
        if cfg_file is not None:
            self._check_writable(cfg_file)
            target_root = target if target is not None else (self.project.mod_root or cfg_file.parent)
        else:
            target_root = self.target_root(target)
        ctx = ExtractContext(
            registry=self.project.registry(),
            mappers=self.project.mappers(),
            settings=self.project.settings,
            depsgraph=self.context.evaluated_depsgraph_get(),
        )
        try:
            asset = AssetMapper().extract_asset(root, ctx)
        except Exception as exc:
            raise self._blocked(ctx, exc, f"cannot extract {root.name}") from exc

        yield Progress("compute", 0.3)
        timings.mark("compute")
        asset = bounds_step.compute_bounds(asset, ctx, str(root.anno.asset.source_hash))

        self._report_unwritten(asset, ctx)
        self._report_lod_gaps(root, ctx, target_root)

        yield Progress("validate", 0.4)
        timings.mark("validate")
        issues = [*self._validate(asset, ctx, target_root), *run_bridge_rules(root, self.project)]
        self.project.store_issues(issues)
        blocking = [i for i in issues if i.severity == Severity.ERROR]
        if block_on_warnings and not force_warnings:
            blocking += [i for i in issues if i.severity == Severity.WARNING]
        if blocking:
            raise ExportBlockedError(f"{len(blocking)} issue(s) block the export: {blocking[0].message}")

        yield Progress("plan", 0.55)
        timings.mark("plan")
        try:
            planned = self._plan(root, asset, ctx)
        except Exception as exc:
            raise self._blocked(ctx, exc, f"cannot encode {root.name}") from exc

        yield Progress("write", 0.7, f"{len(planned)} files")
        timings.mark("write")
        if cfg_file is not None:
            written, skipped = self._write_at_cfg(planned, asset.data_path, cfg_file)
        else:
            written, skipped = self.write_files(planned, target_root)
        timings.mark(None)
        log.info("%s", timings.table(f"export {asset.data_path}"))
        yield Progress("done", 1.0)
        return ExportReport(tuple(written), tuple(skipped), tuple(issues), target_root)

    def target_root(self, target: Path | None) -> Path:
        chosen = target if target is not None else self.project.mod_root
        if chosen is None:
            raise ExportBlockedError("Set a mod folder first")
        self._check_writable(chosen)
        return chosen

    def _check_writable(self, path: Path) -> None:
        game = self.project.game_dir
        if game is not None and is_inside(path, game):
            raise ExportBlockedError("The game folder is read-only; choose a mod folder outside of it", path=str(path))

    def _write_at_cfg(
        self, planned: list[PlannedFile], asset_path: DataPath, cfg_file: Path
    ) -> tuple[list[DataPath], list[DataPath]]:
        """Write the asset parts at the chosen cfg file; clips go to the mod folder (skipped when none is set)."""
        own = {asset_path.text: cfg_file}
        for suffix in (".ifo", ".fc"):
            own[asset_path.with_suffix(suffix).text] = cfg_file.with_suffix(suffix)
        pairs: list[tuple[PlannedFile, Path]] = []
        mod = self.project.mod_root
        for item in planned:
            if item.data_path.text in own:
                pairs.append((item, own[item.data_path.text]))
            elif mod is not None:
                pairs.append((item, destination_of(mod, item.data_path)))
            else:
                log.warning("no mod folder; %s not written", item.data_path.text)
        return self._write_pairs(pairs, cfg_file.parent)

    def _report_unwritten(self, asset: ModelAsset, ctx: ExtractContext) -> None:
        """Warn about edited meshes and textures: the asset export never writes them."""
        for mesh in ctx.mesh_exports:
            current = str(mesh.mesh.anno.export_hash) == mesh_content_hash(mesh.arrays)
            if not current or str(mesh.mesh.anno.data_path) != mesh.data_path.text:
                ctx.add_issue(
                    Severity.WARNING,
                    "export.mesh_not_written",
                    f"{mesh.mesh.name} is edited and not exported; use Export Mesh ({mesh.data_path.text})",
                    path=mesh.data_path.text,
                )
        for image in ctx.image_exports:
            try:
                current = str(image.image.anno.source_hash) == image_hash(image.image)
            except Exception:
                log.exception("cannot read image %s", image.image.name)
                current = False
            if not current:
                ctx.add_issue(
                    Severity.WARNING,
                    "export.texture_not_written",
                    f"{image.image.name} is new or edited and not exported; use Export Texture",
                    path=image.data_path.text,
                )
        game = self.project.game_dir
        for clip in list(ctx.animation_exports):
            if game is not None and destination_of(game, clip.data_path).is_file():
                ctx.animation_exports.remove(clip)
                ctx.add_issue(
                    Severity.WARNING,
                    "export.animation_game_file",
                    f"{clip.data_path.text} is a game file and is not overwritten; give the animation a new FileName",
                    path=clip.data_path.text,
                )

    def _report_lod_gaps(self, root: Object, ctx: ExtractContext, target_root: Path) -> None:
        """Warn when a lower LOD of the game stays in place under the LOD 0 the mod brings."""
        for obj in root.children_recursive:
            if str(obj.anno.kind) not in (kinds.MODEL, kinds.CLOTH):
                continue
            for gap in lod_gaps(obj, target_root, self.project.game_dir):
                ctx.add_issue(Severity.WARNING, "export.lod_gap", f"{obj.name}: {gap}", uid=ctx.uid_of(obj))

    def _blocked(self, ctx: ExtractContext, exc: Exception, message: str) -> ExportBlockedError:
        """Log, store an ERROR issue and build the blocking error for an extract or encode failure."""
        log.exception(message)
        uid = exc.uid if isinstance(exc, AnnoError) else None
        issue = Issue(Severity.ERROR, "export.failed", f"{message}: {exc}", element_uid=uid)
        self.project.store_issues([*ctx.issues, issue])
        return ExportBlockedError(f"{message}: {exc}", uid=uid)

    def _validate(self, asset: ModelAsset, ctx: ExtractContext, target_root: Path) -> list[Issue]:
        target = ValidationTarget(
            asset=asset,
            registry=self.project.registry(),
            mod_root=target_root,
            game_dir=self.project.game_dir,
            known_guids=self.project.known_guids(),
        )
        return [*ctx.issues, *Validator.discover().run(target)]

    @staticmethod
    def _plan(root: Object, asset: ModelAsset, ctx: ExtractContext) -> list[PlannedFile]:
        """Bytes of every file to write: cfg / ifo / fc (per B9 flags) and animation clips."""
        props = root.anno.asset
        flags = {".cfg": bool(props.export_cfg), ".ifo": bool(props.export_ifo), ".fc": bool(props.export_fc)}
        planned = [
            PlannedFile(path, data)
            for path, data in asset_files(asset, ctx.registry).items()
            if flags.get(path.suffix, True)
        ]
        planned += [PlannedFile(a.data_path, a.data) for a in ctx.animation_exports]
        return planned

    @staticmethod
    def write_files(planned: list[PlannedFile], target_root: Path) -> tuple[list[DataPath], list[DataPath]]:
        """Write changed files through a temp folder in the target root, then ``os.replace`` each into place."""
        pairs = [(item, destination_of(target_root, item.data_path)) for item in planned]
        return ExportService._write_pairs(pairs, target_root)

    @staticmethod
    def _write_pairs(pairs: list[tuple[PlannedFile, Path]], target_root: Path) -> tuple[list[DataPath], list[DataPath]]:
        """Write each item to its destination, staging through a temp folder in ``target_root``."""
        written: list[DataPath] = []
        skipped: list[DataPath] = []
        changed: list[tuple[PlannedFile, Path]] = []
        for item, destination in pairs:
            if destination.is_file() and destination.read_bytes() == item.data:
                skipped.append(item.data_path)
                _notify(item)
            else:
                changed.append((item, destination))
        if not changed:
            return written, skipped
        target_root.mkdir(parents=True, exist_ok=True)
        temp = target_root / f"{TEMP_PREFIX}{new_uid()}"
        temp.mkdir()
        try:
            staged: list[tuple[PlannedFile, Path, Path]] = []
            for index, (item, destination) in enumerate(changed):
                part = temp / f"{index}.tmp"
                part.write_bytes(item.data)
                staged.append((item, destination, part))
            moved: list[tuple[Path, Path | None]] = []  # (destination, backup of the file it replaced)
            try:
                for index, (_item, destination, part) in enumerate(staged):
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    backup: Path | None = None
                    if destination.is_file():
                        backup = temp / f"{index}.bak"
                        shutil.copy2(destination, backup)
                    part.replace(destination)
                    moved.append((destination, backup))
            except OSError:
                for destination, backup in reversed(moved):  # roll back: no half-written export
                    try:
                        if backup is not None:
                            backup.replace(destination)
                        else:
                            destination.unlink(missing_ok=True)
                    except OSError:
                        log.exception("cannot roll back %s", destination)
                raise
            for item, _destination, _part in staged:
                written.append(item.data_path)
                _notify(item)
        except OSError as exc:
            raise WriteError(f"cannot write export files: {exc}", path=str(target_root)) from exc
        finally:
            shutil.rmtree(temp, ignore_errors=True)
        return written, skipped


def destination_of(target_root: Path, data_path: DataPath) -> Path:
    parts = [part for part in data_path.text.split("/") if part]
    if not parts or any(part in ("..", ".") or ":" in part for part in parts):
        raise ExportBlockedError(f"invalid export path: {data_path.text!r}", path=data_path.text)
    return target_root.joinpath(*parts)


def plan_mesh(export: MeshExport) -> PlannedFile:
    """Encode one mesh export as an rdm file; on success the mesh remembers its hash and path."""
    meta = RdmMeta.from_json(export.source_rdm_meta) if export.source_rdm_meta else None
    material_count = max(1, len(export.mesh.materials))
    data = write_rdm_mesh(export.arrays, VertexFormat.parse(export.vertex_format), material_count, meta)
    digest = mesh_content_hash(export.arrays)

    def written() -> None:
        export.mesh.anno.data_path = export.data_path.text
        export.mesh.anno.source_hash = digest
        export.mesh.anno.export_hash = digest

    return PlannedFile(export.data_path, data, written)


def _notify(item: PlannedFile) -> None:
    if item.on_written is None:
        return
    try:
        item.on_written()
    except Exception:
        report_error(f"post-write update of {item.data_path} failed", logger=log)
