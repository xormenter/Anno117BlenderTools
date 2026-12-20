"""SessionState: everything the add-on keeps for the running Blender session, as one typed object.

It is stored under the only key the add-on uses in ``bpy.app.driver_namespace`` (Blender's per-session dictionary),
so it survives a script reload. Blender empties that dictionary when a file is loaded; the handlers installed here
carry what must outlive the load (draw handlers, keymaps, subscribers, errors) into a new state and drop the caches.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, fields
from typing import Any

import bpy
from bpy.app.handlers import persistent

from .catalog_status import CatalogStatus
from .error_entry import ErrorEntry
from .jobs.worker import Worker

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 5  # before every module whose load_post handler uses the state
KEY = "anno117_tools.session"
MAX_ERRORS = 50
JOIN_TIMEOUT = 2.0
_MARK = "_anno_session_handler"
# fields that stay valid when another .blend is loaded
_CARRIED = ("draw_handles", "keymaps", "subscribers", "errors", "shown_once", "workers", "timings")


@dataclass(slots=True)
class SessionState:
    """The add-on's per-session state. Fields typed ``Any`` hold types of higher layers."""

    # ---- resources, removed by teardown()
    draw_handles: dict[str, tuple[Any, Any, str]] = field(default_factory=dict)  # name -> (space, handle, region)
    keymaps: dict[str, tuple[Any, Any]] = field(default_factory=dict)  # name -> (keymap, keymap item)
    timers: dict[str, list[Callable[[], float | None]]] = field(default_factory=dict)  # owner -> timer functions
    workers: dict[str, Worker] = field(default_factory=dict)
    subscribers: dict[str, tuple[tuple[type, ...], Callable[..., None]]] = field(default_factory=dict)
    # ---- errors
    errors: deque[ErrorEntry] = field(default_factory=lambda: deque(maxlen=MAX_ERRORS))
    shown_once: set[str] = field(default_factory=set)  # contexts already reported with once=True
    # ---- dispatcher timing: subscriber name -> (calls, seconds)
    timings: dict[str, tuple[int, float]] = field(default_factory=dict)
    # ---- catalogs
    catalog_key: tuple[str, str] | None = None  # (game folder, cache folder) the values belong to
    catalog_generation: int = 0
    catalog_status: dict[str, CatalogStatus] = field(default_factory=dict)
    catalog_values: dict[str, Any] = field(default_factory=dict)
    panel_services: Any = None
    library_index: tuple[str, Any] | None = None  # (path, LibraryIndex)
    # ---- UI item lists (Blender reads the strings later; a dropped list crashes it)
    sequence_items: list[tuple[str, str, str]] = field(default_factory=list)
    pick_items: dict[str, list[tuple[str, str, str]]] = field(default_factory=dict)
    pick_guid_source: tuple[Any, Any] | None = None  # (asset index, mod records) of pick_items['guid']
    config_rows: tuple[Any, Any] | None = None
    # ---- previews and caches
    condition_guard: int = 0
    preview_applying: bool = False
    sequence_plans: dict[tuple[str, str], Any] = field(default_factory=dict)  # (root uid, sequence uid) -> plan
    lod_meshes: dict[Any, Any] = field(default_factory=dict)
    rdp_sources: dict[tuple[str, str], Any] = field(default_factory=dict)  # (path key, folder) -> RdpFile
    unit_linker: Any = None
    feedback_states: dict[str, dict[str, Any]] = field(default_factory=dict)  # root uid -> actor driver state
    feedback_results: dict[str, Any] = field(default_factory=dict)  # root uid -> SimResult
    feedback_overlay: dict[str, Any] = field(default_factory=dict)
    dummy_markers: dict[str, Any] = field(default_factory=dict)  # dummy overlay: per-dummy lines and the batch
    incident_markers: dict[str, Any] = field(default_factory=dict)  # incident dummy overlay: batch and signature
    incident_pending: list[str] = field(default_factory=list)  # asset root names waiting for a preview rebuild
    incident_mod: tuple[Any, Any] | None = None  # (key of vanilla catalog + mod files, IncidentCatalog with mod)
    # (assets.xml, cache dir) -> ((size, mtime_ns) of assets.xml, AssetIndex): decoding the cache takes ~200 ms
    asset_indexes: dict[tuple[str, str], tuple[tuple[int, int], Any]] = field(default_factory=dict)
    feedback_unit_cfgs: dict[Any, Any] = field(default_factory=dict)
    feedback_clips: dict[Any, Any] = field(default_factory=dict)
    uid_names: dict[str, str] = field(default_factory=dict)  # anno_uid -> object name
    asset_roots: dict[int, tuple[int, list[str]]] = field(default_factory=dict)  # scene pointer -> (count, names)

    def set_draw_handler(
        self, name: str, space: Any, draw: Callable[[], None], draw_type: str, region: str = "WINDOW"
    ) -> None:
        """Add a draw handler under ``name``, replacing an earlier one."""
        self.remove_draw_handler(name)
        self.draw_handles[name] = (space, space.draw_handler_add(draw, (), region, draw_type), region)

    def remove_draw_handler(self, name: str) -> None:
        """Remove the draw handler ``name`` (safe when there is none)."""
        found = self.draw_handles.pop(name, None)
        if found is None:
            return
        space, handle, region = found
        try:
            space.draw_handler_remove(handle, region)
        except Exception:
            log.exception("removing the %s draw handler failed", name)

    def remove_keymap(self, name: str) -> None:
        """Remove the keymap item ``name`` (safe when there is none)."""
        found = self.keymaps.pop(name, None)
        if found is None:
            return
        keymap, item = found
        try:
            keymap.keymap_items.remove(item)
        except Exception:
            log.exception("removing the %s keymap item failed", name)

    def add_error(self, context: str, message: str) -> bool:
        """Append to the ring buffer of recent errors; a repeated error moves to the end. True when it is new."""
        repeated = [e for e in self.errors if (e.context, e.message) == (context, message)]
        for entry in repeated:
            self.errors.remove(entry)
        self.errors.append(ErrorEntry(time.time(), context, message))
        return not repeated

    def stop_workers(self, timeout: float = JOIN_TIMEOUT) -> None:
        """Cancel every worker, then wait for each (at most ``timeout`` seconds each)."""
        workers = list(self.workers.items())
        for name, worker in workers:
            try:
                worker.cancel()
            except Exception:
                log.exception("cancelling worker %s failed", name)
        for name, worker in workers:
            try:
                if not worker.join(timeout):
                    log.warning("worker %s did not stop within %.1f s", name, timeout)
            except Exception:
                log.exception("waiting for worker %s failed", name)
            self.workers.pop(name, None)

    def teardown(self) -> None:
        """Stop the workers and remove timers, draw handlers, keymaps and the library connection. Idempotent."""
        self.stop_workers()
        for owner in list(self.timers):
            for function in self.timers.pop(owner, []):
                try:
                    if bpy.app.timers.is_registered(function):
                        bpy.app.timers.unregister(function)
                except Exception:
                    log.exception("could not cancel a timer of %s", owner)
        for name in list(self.draw_handles):
            self.remove_draw_handler(name)
        for name in list(self.keymaps):
            self.remove_keymap(name)
        self.subscribers.clear()
        self.close_library_index()

    def close_library_index(self) -> None:
        """Close and forget the library connection."""
        found, self.library_index = self.library_index, None
        if found is None:
            return
        try:
            found[1].close()
        except Exception:
            log.exception("closing the library index failed")


def get_session() -> SessionState:
    """The session's state, created on first use. An object left by a reloaded module is converted."""
    namespace = bpy.app.driver_namespace
    state = namespace.get(KEY)
    if type(state) is SessionState:
        return state
    fresh = SessionState()
    if state is not None:  # the same dataclass from before a script reload
        for item in fields(SessionState):
            if hasattr(state, item.name):
                setattr(fresh, item.name, getattr(state, item.name))
    namespace[KEY] = fresh
    return fresh


def peek_session() -> SessionState | None:
    """The state when one exists; never creates it."""
    return None if bpy.app.driver_namespace.get(KEY) is None else get_session()


def end_session() -> None:
    """Add-on unregister: tear the state down and forget it."""
    state = peek_session()
    if state is None:
        return
    try:
        state.teardown()
    finally:
        bpy.app.driver_namespace.pop(KEY, None)


def _make_load_handlers() -> tuple[Callable[..., None], Callable[..., None]]:
    held: list[SessionState] = []

    @persistent  # type: ignore[untyped-decorator]
    def anno_session_load_pre(*_args: Any) -> None:
        try:
            held.clear()
            state = peek_session()
            if state is None:
                return
            # modal jobs and timer-polled loads do not survive a file load
            for name, worker in list(state.workers.items()):
                if not getattr(worker, "survives_load", False):
                    worker.cancel()
                    state.workers.pop(name, None)
            state.close_library_index()
            held.append(state)
        except Exception:
            log.exception("cannot keep the session state over the file load")

    @persistent  # type: ignore[untyped-decorator]
    def anno_session_load_post(*_args: Any) -> None:
        try:
            if not held:
                return
            old = held.pop()
            fresh = SessionState()
            for name in _CARRIED:
                setattr(fresh, name, getattr(old, name))
            bpy.app.driver_namespace[KEY] = fresh
        except Exception:
            log.exception("cannot restore the session state after the file load")

    setattr(anno_session_load_pre, _MARK, True)
    setattr(anno_session_load_post, _MARK, True)
    return anno_session_load_pre, anno_session_load_post


def register_extra() -> None:
    """Install the handlers that carry the state over a file load."""
    unregister_extra()
    pre, post = _make_load_handlers()
    bpy.app.handlers.load_pre.append(pre)
    bpy.app.handlers.load_post.append(post)


def unregister_extra() -> None:
    """Remove the handlers of :func:`register_extra`."""
    for handlers in (bpy.app.handlers.load_pre, bpy.app.handlers.load_post):
        for handler in [h for h in handlers if getattr(h, _MARK, False)]:
            handlers.remove(handler)
