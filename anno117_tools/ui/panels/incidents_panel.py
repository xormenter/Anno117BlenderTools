"""ANNO_PT_incidents: incident dummies of the asset and the incident effect preview; a sub-panel of Asset."""

from __future__ import annotations

import logging
from collections import Counter
from pathlib import PurePosixPath
from typing import Any, ClassVar

import bpy

from ...bridge.error_log import report_error
from ...bridge.incidents.incident_catalog_access import incident_catalog
from ...bridge.incidents.incident_dummies import ifo_dummies
from ...bridge.services.project_service import ProjectService
from ...core.domain.dummy_categories import INCIDENT_PREFIXES
from ...core.game_data.effect_spawn import SPAWN_FALLBACK_ONLY, EffectSpawn
from ...core.incidents.dummy_info import DummyInfo
from ...core.incidents.placement import candidates
from .catalog_widgets import draw_catalogs
from .panel_helpers import active_element_object, draw_operator, find_asset_root

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 51  # after its parent ANNO_PT_asset


def item_label(item: EffectSpawn) -> str:
    """Short text of a spawn item: first cfg name (+ how many more)."""
    if not item.cfgs:
        return "(no cfg)"
    names = sorted({PurePosixPath(c).stem for c in item.cfgs})
    return names[0] + (f" +{len(names) - 1}" if len(names) > 1 else "")


def item_summary(item: EffectSpawn, dummies: list[DummyInfo]) -> tuple[str, bool]:
    """What the item uses on this model, and whether it will spawn nothing."""
    amount = f"{item.amount_min}-{item.amount_max}" if item.amount_min != item.amount_max else f"{item.amount_min}"
    if item.spawn_behaviour == SPAWN_FALLBACK_ONLY:
        return f"{amount} x grid {item.fallback_block_size or 1}", False
    usable = len(candidates(item, dummies))
    total = sum(1 for d in dummies if d.prefix == item.dummy_name)
    filters = [f for f, on in (("window", item.direction == "Horizontal"),) if on]
    if item.min_dummy_height is not None:
        filters.append(f"≥{item.min_dummy_height:g}")
    detail = f" ({', '.join(filters)})" if filters else ""
    text = f"{amount} → {usable} of {total} {item.dummy_name}{detail}"
    if usable == 0 and item.has_fallback:
        return text + " → grid", False
    return text, usable == 0


class ANNO_PT_incidents(bpy.types.Panel):
    bl_idname = "ANNO_PT_incidents"
    bl_label = "Incidents"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Anno"
    bl_parent_id = "ANNO_PT_asset"
    bl_order = 40
    bl_options: ClassVar[set[str]] = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context: Any) -> bool:
        """Shown when the active object belongs to an asset."""
        return find_asset_root(active_element_object(context)) is not None

    def draw_header(self, context: Any) -> None:
        root = find_asset_root(active_element_object(context))
        if root is not None:
            self.layout.prop(root.anno_incident_preview, "show", text="")

    def draw(self, context: Any) -> None:
        """Dummy counts, effect choice, seed and size, and what each spawn item finds on this model."""
        layout = self.layout
        try:
            root = find_asset_root(active_element_object(context))
            if root is None:
                return
            settings = root.anno_incident_preview
            infos = [info for _obj, info in ifo_dummies(root)]
            counts = Counter(i.prefix for i in infos)
            windows = Counter(i.prefix for i in infos if i.horizontal)
            parts = [
                f"{p.removesuffix('Dummy')} {counts.get(p, 0)} ({windows.get(p, 0)} window)" for p in INCIDENT_PREFIXES
            ]
            layout.label(text="  ".join(parts), icon="EMPTY_AXIS")
            draw_operator(layout, "anno.add_incident_dummy", text="Add Incident Dummy", icon="ADD")
            catalog = incident_catalog(ProjectService(context).mod_root)
            if catalog is None:
                draw_catalogs(layout, context, "incidents")
                return
            effect = catalog.get(settings.effect_guid)
            row = layout.row(align=True)
            draw_operator(
                row,
                "anno.incident_choose",
                text=effect.label if effect else f"Unknown effect {settings.effect_guid}",
                icon="VIEWZOOM",
            )
            layout.prop(settings, "every_dummy")
            row = layout.row(align=True)
            row.prop(settings, "seed")
            draw_operator(row, "anno.incident_reroll", text="", icon="FILE_REFRESH")
            draw_operator(row, "anno.incident_refresh", text="", icon="RECOVER_LAST")
            row = layout.row(align=True)
            row.enabled = not settings.every_dummy
            row.prop(settings, "auto_size", toggle=True)
            sub = row.row(align=True)
            sub.enabled = not settings.auto_size
            sub.prop(settings, "size_factor", slider=True)
            if effect is not None:
                box = layout.box()
                for item in effect.items:
                    text, empty = item_summary(item, infos)
                    line = box.row()
                    line.alert = empty
                    line.label(text=f"{item_label(item)}: {text}", icon="ERROR" if empty else "DOT")
            if catalog.skipped:
                layout.label(text=f"{len(catalog.skipped)} mod ModOps not understood (see log)", icon="ERROR")
            draw_operator(layout, "anno.rebuild_catalog_caches", text="Rebuild Catalog Caches", icon="TRASH")
        except Exception:
            report_error("incidents panel failed to draw", once=True, logger=log)
            layout.label(text="Incidents panel failed, see the log", icon="ERROR")


BPY_CLASSES = (ANNO_PT_incidents,)
