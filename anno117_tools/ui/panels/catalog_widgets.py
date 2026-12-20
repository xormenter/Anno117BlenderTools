"""What panels show about the catalog loading: "Loading…" and the Reload Catalogs button."""

from __future__ import annotations

from typing import Any

from ...bridge.catalog_status import CatalogPhase
from .catalog_access import LABELS, catalog_status, ensure_loading
from .panel_helpers import draw_operator


def draw_reload_catalogs(layout: Any, names: tuple[str, ...] = tuple(LABELS)) -> None:
    """The Reload Catalogs button; red with an error icon when one of ``names`` failed to load."""
    failed = any(catalog_status(name).phase is CatalogPhase.FAILED for name in names)
    row = layout.row(align=True)
    row.alert = failed
    draw_operator(row, "anno.reload_catalogs", text="Reload Catalogs", icon="ERROR" if failed else "FILE_REFRESH")
    draw_operator(row, "anno.rebuild_catalog_caches", text="", icon="TRASH")


def draw_catalogs(layout: Any, context: Any, *names: str) -> None:
    """Start loading if needed, say what is still loading and offer the reload."""
    ensure_loading(context)
    loading = [LABELS[name] for name in names if catalog_status(name).phase is CatalogPhase.LOADING]
    if loading:
        layout.label(text=f"Loading… ({', '.join(loading)})", icon="SORTTIME")
    draw_reload_catalogs(layout, names)
