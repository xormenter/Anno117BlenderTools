"""anno.remove_asset: the asset, its collection and its orphaned data are gone."""

from __future__ import annotations

import bpy
from service_fixtures import Env

from anno117_tools.bridge import kinds
from anno117_tools.bridge.incidents import incident_preview
from anno117_tools.bridge.incidents.incident_driver import apply
from anno117_tools.bridge.session_state import get_session
from anno117_tools.core.game_data.effect_spawn import EffectSpawn
from anno117_tools.core.game_data.incident_catalog import IncidentCatalog
from anno117_tools.core.game_data.incident_effect import IncidentEffect
from anno117_tools.ui.operators.context_helpers import select_only


def test_remove_asset_deletes_everything(env: Env) -> None:
    before = {o.name for o in bpy.data.objects}
    assert bpy.ops.anno.import_asset(filepath=str(env.cfg_file)) == {"FINISHED"}
    root = next(o for o in bpy.data.objects if o.anno.kind == kinds.ASSET)
    child = next(iter(root.children_recursive))
    select_only(bpy.context, child)
    assert bpy.ops.anno.remove_asset() == {"FINISHED"}
    assert not any(o.anno.kind == kinds.ASSET for o in bpy.data.objects)
    assert {o.name for o in bpy.data.objects} == before
    assert not [m for m in bpy.data.meshes if m.users == 0]


def test_remove_asset_deletes_incident_preview(env: Env) -> None:
    before_objects = {o.name for o in bpy.data.objects}
    assert bpy.ops.anno.import_asset(filepath=str(env.cfg_file)) == {"FINISHED"}
    root = next(o for o in bpy.data.objects if o.anno.kind == kinds.ASSET)
    select_only(bpy.context, root)
    effect = IncidentEffect(
        1, "Fire", "IncidentInfection", (EffectSpawn(("data/fx/fire.cfg",), dummy_name="FireDummy"),)
    )
    get_session().catalog_values["incidents"] = IncidentCatalog({effect.guid: effect})
    try:
        assert bpy.ops.anno.add_incident_dummy(variant="FIRE") == {"FINISHED"}
        root.anno_incident_preview.effect_guid = effect.guid
        root.anno_incident_preview.show = True
        assert apply(bpy.context, root)
        assert incident_preview.collection_of(root) is not None
        select_only(bpy.context, root)
        assert bpy.ops.anno.remove_asset() == {"FINISHED"}
    finally:
        get_session().catalog_values.pop("incidents", None)
    assert {o.name for o in bpy.data.objects} == before_objects
    assert not [c for c in bpy.data.collections if c.name.startswith(incident_preview.COLLECTION)]
