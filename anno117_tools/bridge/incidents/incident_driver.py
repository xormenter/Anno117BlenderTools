"""Deferred rebuilds of the incident preview: property callbacks and build completions only schedule work."""

from __future__ import annotations

import logging
from typing import Any

import bpy

from ...core.incidents.spawn import Spawn
from ..error_log import report_error
from ..session_state import get_session
from ..timer_registry import add_timer

log = logging.getLogger(__name__)


def apply(context: Any, root: Any) -> tuple[Spawn, ...]:
    """Build or clear the preview of ``root`` from its ``anno_incident_preview`` settings."""
    from ..services.project_service import ProjectService
    from .incident_catalog_access import incident_catalog
    from .incident_preview import build, clear

    settings = root.anno_incident_preview
    if not settings.show:
        clear(root)
        return ()
    catalog = incident_catalog(ProjectService(context).mod_root)
    effect = catalog.get(settings.effect_guid) if catalog is not None else None
    if effect is None:
        clear(root)
        return ()
    factor = None if settings.auto_size else settings.size_factor
    return build(context, root, effect, settings.seed, factor, settings.every_dummy)


def schedule_rebuild(root_name: str) -> None:
    """Rebuild the preview of the object ``root_name`` on the next timer tick."""
    pending = get_session().incident_pending
    if root_name not in pending:
        pending.append(root_name)
    if bpy.app.background:
        _run()
    elif not bpy.app.timers.is_registered(_run):
        add_timer(__name__, _run, first_interval=0.05)


def _run() -> None:
    pending = get_session().incident_pending
    names = list(pending)
    pending.clear()
    for name in names:
        root = bpy.data.objects.get(name)
        if root is None:
            continue
        try:
            apply(bpy.context, root)
        except Exception:
            report_error(f"incident preview of {name} failed", logger=log)
    return None
