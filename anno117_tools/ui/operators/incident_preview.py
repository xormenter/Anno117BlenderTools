"""Operators of the incident effect preview and for adding incident dummies."""

from __future__ import annotations

import logging
import math
import random
from typing import Any

import bpy
from bpy.props import EnumProperty

from ...bridge import kinds
from ...bridge.incidents.incident_catalog_access import incident_catalog
from ...bridge.incidents.incident_driver import schedule_rebuild
from ...bridge.incidents.incident_dummies import DUMMY_SPEC, ifo_dummies, next_dummy_name
from ...bridge.mapping.new_elements import new_part
from ...bridge.services.project_service import ProjectService
from ...bridge.session_state import get_session
from ...core.domain.dummy_categories import DISEASE, FIRE, INCIDENT_PREFIXES, RIOT
from ...core.domain.element import FieldValue
from ...core.game_data.effect_spawn import DIRECTION_HORIZONTAL
from ..menus.menu_item import MenuItem
from .context_helpers import build_part, ensure_group, schema_registry, target_asset

log = logging.getLogger(__name__)

NO_ASSET_MESSAGE = "Select an Anno asset or create one first"
NEW_DUMMY_EXTENT = 0.25
_UP = (0.0, 0.0, math.sqrt(0.5), math.sqrt(0.5))  # 90 deg about Anno Z: local X (the emit axis) points up
_LEVEL = (0.0, 0.0, 0.0, 1.0)  # local X (the emit axis) lies level, local Y up
# variant -> (prefix, Anno rotation, label, description)
VARIANTS = {
    "FIRE": (FIRE, _UP, "Fire (roof)", "FireDummy pointing up: flames and smoke"),
    "FIRE_WINDOW": (FIRE, _LEVEL, "Fire (window)", "FireDummy lying level: flames and smoke, plus window fire"),
    "RIOT": (RIOT, _UP, "Riot (ground)", "RiotDummy pointing up: rubble, disease planks"),
    "RIOT_WINDOW": (RIOT, _LEVEL, "Riot (window)", "RiotDummy lying level: window cloths (place it above 0.6)"),
    "DISEASE": (DISEASE, _UP, "Disease", "DiseaseDummy: flies and miasma"),
}


def _effect_items(_self: Any, context: Any) -> list[tuple[str, str, str]]:
    session = get_session()
    try:
        catalog = incident_catalog(ProjectService(context).mod_root)
        items = [
            (str(e.guid), e.label, f"{e.template} · {len(e.items)} spawn items · {e.source}")
            for e in (catalog.effects() if catalog is not None else ())
        ]
    except Exception:
        log.exception("incident effect list failed")
        items = []
    session.pick_items["incidents"] = items or [("0", "Catalog loading…", "")]  # kept alive for Blender
    return session.pick_items["incidents"]


class _RootOperator(bpy.types.Operator):
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    @classmethod
    def poll(cls, context: Any) -> bool:
        if target_asset(context) is None:
            cls.poll_message_set(NO_ASSET_MESSAGE)
            return False
        return True


class ANNO_OT_incident_choose(_RootOperator):
    bl_idname = "anno.incident_choose"
    bl_label = "Choose Incident Effect"
    bl_description = "Pick the incident or effect configuration to preview (vanilla and mod)"
    bl_property = "effect"

    effect: EnumProperty(name="Effect", items=_effect_items)  # type: ignore[valid-type]

    def invoke(self, context: Any, _event: Any) -> set[str]:
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context: Any) -> set[str]:
        root = target_asset(context)
        guid = int(self.effect or 0)
        if root is None or guid == 0:
            return {"CANCELLED"}
        settings = root.anno_incident_preview
        settings.effect_guid = guid
        settings.show = True
        return {"FINISHED"}


class ANNO_OT_incident_reroll(_RootOperator):
    bl_idname = "anno.incident_reroll"
    bl_label = "New Random Seed"
    bl_description = "Pick other dummies and cfgs"

    def execute(self, context: Any) -> set[str]:
        root = target_asset(context)
        assert root is not None
        root.anno_incident_preview.seed = random.randint(1, 99999)
        return {"FINISHED"}


class ANNO_OT_incident_refresh(_RootOperator):
    bl_idname = "anno.incident_refresh"
    bl_label = "Refresh Preview"
    bl_description = "Place the effects again (after adding, removing or renaming dummies)"

    def execute(self, context: Any) -> set[str]:
        root = target_asset(context)
        assert root is not None
        schedule_rebuild(root.name)
        return {"FINISHED"}


class ANNO_OT_add_incident_dummy(_RootOperator):
    bl_idname = "anno.add_incident_dummy"
    bl_label = "Add Incident Dummy"
    bl_description = (
        "Add a FireDummy, RiotDummy or DiseaseDummy to the Info group at the 3D cursor (pick the type in the "
        "Adjust Last Operation panel)"
    )

    variant: EnumProperty(  # type: ignore[valid-type]
        name="Type", items=[(key, v[2], v[3]) for key, v in VARIANTS.items()], default="FIRE"
    )

    def invoke(self, context: Any, _event: Any) -> set[str]:
        """Preselect the type the previewed incident needs: the first spawn item whose dummies the model lacks."""
        try:
            root = target_asset(context)
            assert root is not None
            catalog = incident_catalog(ProjectService(context).mod_root)
            effect = catalog.get(root.anno_incident_preview.effect_guid) if catalog is not None else None
            if effect is not None:
                infos = [info for _obj, info in ifo_dummies(root)]
                wanted = [i for i in effect.items if i.dummy_name in INCIDENT_PREFIXES]
                missing = [
                    i
                    for i in wanted
                    if not any(
                        d.prefix == i.dummy_name and (d.horizontal or i.direction != DIRECTION_HORIZONTAL)
                        for d in infos
                    )
                ]
                item = (missing or wanted or [None])[0]
                if item is not None:
                    window = item.direction == DIRECTION_HORIZONTAL
                    same_prefix = [(k, v) for k, v in VARIANTS.items() if v[0] == item.dummy_name]
                    exact = [k for k, v in same_prefix if (v[1] is _LEVEL) == window]
                    self.variant = (exact or [k for k, _v in same_prefix])[0]
        except Exception:
            log.exception("matching the incident dummy to the effect failed")
        return self.execute(context)

    def execute(self, context: Any) -> set[str]:
        try:
            root = target_asset(context)
            assert root is not None
            prefix, rotation, _label, _desc = VARIANTS[self.variant]
            registry = schema_registry()
            element = new_part(
                registry,
                DUMMY_SPEC,
                next_dummy_name(root, prefix),
                (
                    FieldValue("Position", (0.0, 0.0, 0.0)),
                    FieldValue("Rotation", rotation),
                    FieldValue("Extents", (NEW_DUMMY_EXTENT,) * 3),
                ),
                with_transformer=False,
            )
            group = ensure_group(context, root, kinds.INFO_GROUP)
            obj = build_part(context, element, group, group, registry.spec(DUMMY_SPEC).tag)
            if root.anno_incident_preview.show:
                schedule_rebuild(root.name)
            self.report({"INFO"}, f"Added {obj.name}")
            return {"FINISHED"}
        except Exception:
            log.exception("adding an incident dummy failed")
            self.report({"ERROR"}, "Could not add the incident dummy (see log)")
            return {"CANCELLED"}


MENU_ITEMS = (MenuItem("ADD", "anno.add_incident_dummy", "Incident Dummy", "OUTLINER_OB_FORCE_FIELD", 85),)
BPY_CLASSES = (
    ANNO_OT_incident_choose,
    ANNO_OT_incident_reroll,
    ANNO_OT_incident_refresh,
    ANNO_OT_add_incident_dummy,
)
REGISTER_PRIORITY = 30
