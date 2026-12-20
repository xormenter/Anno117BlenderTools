"""Game catalogs for the panels, loaded in the background; nothing here blocks the UI.

:func:`catalogs` returns what is loaded now and starts the load when the game or cache folder changed. A timer takes
the finished loads on the main thread, records the status of each catalog and redraws. In background mode (no event
loop) the load is waited for.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import CancelledError, Executor, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import bpy

from ...bridge.catalog_status import CatalogPhase, CatalogStatus
from ...bridge.error_log import redraw, report_error, short_message
from ...bridge.services.project_service import ASSETS_XML, AUDIO_XML, ProjectService
from ...bridge.session_state import SessionState, get_session
from ...bridge.timer_registry import add_timer
from ...core.errors import MissingFileError
from ...core.game_data.asset_index import AssetIndex
from ...core.game_data.condition_catalog import ConditionCatalog
from ...core.game_data.incident_catalog import IncidentCatalog
from ...core.game_data.sequence_catalog import SequenceCatalog
from ...core.infra.cache_directory import CacheDirectory
from ...core.materials.shader_catalog import ShaderCatalog
from ...core.vfs.directory_source import DirectorySource
from .catalog_loader import CatalogLoader

if TYPE_CHECKING:
    from bpy.types import Context

log = logging.getLogger(__name__)

WORKER = "catalogs"
POLL_SECONDS = 0.1
DATASETS_XML = ("data", "base", "config", "game", "datasets.xml")
LABELS = {
    "assets": "asset index",
    "sequences": "sequence catalog",
    "conditions": "condition catalog",
    "shaders": "shader catalog",
    "audio": "sound catalog",
    "incidents": "incident effect catalog",
}
CACHE_SUBDIR = "catalog"


@dataclass(frozen=True, slots=True)
class Catalogs:
    """The catalogs the panels label ids with; ``None`` entries are loading or unavailable."""

    game_dir: str
    assets: AssetIndex | None
    sequences: SequenceCatalog | None
    conditions: ConditionCatalog
    shaders: ShaderCatalog | None = None
    audio: AssetIndex | None = None
    incidents: IncidentCatalog | None = None


def new_executor() -> Executor:
    """One worker: the catalogs load one after another."""
    return ThreadPoolExecutor(max_workers=1, thread_name_prefix="anno-catalog")


def synchronous() -> bool:
    """Without a window no timer runs, so loads are waited for."""
    return bool(bpy.app.background)


def _tasks(game: Path, cache_dir: Path) -> dict[str, Callable[[], Any]]:
    """The loader of each catalog; they get plain paths and never touch ``bpy``."""

    def cache(name: str) -> Path:
        return CacheDirectory(cache_dir).subdir(CACHE_SUBDIR) / name

    def assets() -> AssetIndex:
        xml = game.joinpath(*ASSETS_XML)
        if not xml.is_file():
            raise MissingFileError("assets.xml not found", path=str(xml))
        return AssetIndex.load_or_build(xml, cache("asset_index.json"))

    def audio() -> AssetIndex:
        xml = game.joinpath(*AUDIO_XML)
        if not xml.is_file():
            raise MissingFileError("audio_generated.xml not found", path=str(xml))
        return AssetIndex.load_or_build(xml, cache("audio_index.json"))

    def incidents() -> IncidentCatalog:
        return IncidentCatalog.load_or_build(game.joinpath(*ASSETS_XML), cache("incident_catalog.json"))

    def sequences() -> SequenceCatalog:
        return SequenceCatalog.load_or_build(game.joinpath(*DATASETS_XML), cache("sequence_catalog.json"))

    def conditions() -> ConditionCatalog:
        if not (game / "data").is_dir():
            raise MissingFileError("the game folder has no 'data' folder", path=str(game))
        return ConditionCatalog.build(game)

    def shaders() -> ShaderCatalog:
        folder = game / "data" / "shaders"
        if not folder.is_dir():
            raise MissingFileError("the game folder has no 'data/shaders' folder", path=str(game))
        stamp = f"{folder.stat().st_mtime_ns}"
        return ShaderCatalog.load_or_build(DirectorySource(game, "game"), cache("shader_catalog.json"), stamp)

    return {
        "conditions": conditions,
        "sequences": sequences,
        "shaders": shaders,
        "assets": assets,
        "audio": audio,
        "incidents": incidents,
    }


def catalogs(context: Context) -> Catalogs:
    """The catalogs of the configured game folder that are ready now. Never blocks (except in background mode)."""
    ensure_loading(context)
    session = get_session()
    values = session.catalog_values
    return Catalogs(
        session.catalog_key[0] if session.catalog_key else "",
        values.get("assets"),
        values.get("sequences"),
        values.get("conditions") or ConditionCatalog.fallback(),
        values.get("shaders"),
        values.get("audio"),
        values.get("incidents"),
    )


def catalog_status(name: str) -> CatalogStatus:
    """The loading state of the catalog ``name``."""
    return get_session().catalog_status.get(name, CatalogStatus())


def ensure_loading(context: Context) -> None:
    """Start loading when the folders differ from the loaded ones. Never raises."""
    try:
        project = ProjectService(context)
        key = (str(project.game_dir or ""), str(project.settings.cache_dir))
        session = get_session()
        if session.catalog_key == key:
            return
        _discard(session)
        session.catalog_key = key
        if project.game_dir is None:
            return
        tasks = _tasks(project.game_dir, project.settings.cache_dir)
        loader = session.workers.get(WORKER)
        if not isinstance(loader, CatalogLoader):
            loader = CatalogLoader(new_executor())
            session.workers[WORKER] = loader
        session.catalog_status = {name: CatalogStatus(CatalogPhase.LOADING) for name in tasks}
        loader.submit(tasks, session.catalog_generation)
        if synchronous():
            loader.wait()
            poll()
        elif not bpy.app.timers.is_registered(poll):
            add_timer(__name__, poll)
    except Exception:
        report_error("the game catalogs could not be loaded", once=True, logger=log)


def poll() -> float | None:
    """Timer: take the finished loads; stops (returns None) once nothing is pending."""
    session = get_session()
    loader = session.workers.get(WORKER)
    if not isinstance(loader, CatalogLoader):
        return None
    done = loader.take_done()
    for name, generation, future in done:
        if generation != session.catalog_generation:
            continue  # a reload or another folder replaced this load
        try:
            session.catalog_values[name] = future.result()
            session.catalog_status[name] = CatalogStatus(CatalogPhase.READY)
        except CancelledError:
            continue
        except Exception as exc:
            session.catalog_status[name] = CatalogStatus(CatalogPhase.FAILED, short_message(exc))
            game = session.catalog_key[0] if session.catalog_key else "?"
            report_error(f"{LABELS.get(name, name)} of {game} failed to load", exc, logger=log)
    if done:
        session.config_rows = None
        redraw()
    return POLL_SECONDS if loader.active else None


def _discard(session: SessionState) -> None:
    session.catalog_generation += 1
    loader = session.workers.get(WORKER)
    if isinstance(loader, CatalogLoader):
        loader.cancel_pending()
    session.catalog_key = None
    session.catalog_status = {}
    session.catalog_values = {}
    session.panel_services = None
    session.config_rows = None


def reset_catalogs() -> None:
    """Forget the loaded catalogs; the next :func:`catalogs` call loads them again."""
    _discard(get_session())
