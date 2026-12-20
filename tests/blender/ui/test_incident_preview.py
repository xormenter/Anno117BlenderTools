from __future__ import annotations

import bpy
import pytest
from service_fixtures import Env

from anno117_tools.bridge import kinds
from anno117_tools.bridge.incidents import incident_preview
from anno117_tools.bridge.incidents.incident_driver import apply
from anno117_tools.bridge.incidents.incident_dummies import dummy_name, ifo_dummies, is_ifo_dummy
from anno117_tools.bridge.session_state import get_session
from anno117_tools.core.game_data.effect_spawn import EffectSpawn
from anno117_tools.core.game_data.incident_catalog import IncidentCatalog
from anno117_tools.core.game_data.incident_effect import IncidentEffect
from anno117_tools.ui.operators.context_helpers import select_only
from anno117_tools.ui.panels.incidents_panel import item_summary

FIRE = IncidentEffect(
    23870,
    "Infection Fire",
    "IncidentInfection",
    (
        EffectSpawn(("data/fx/fire_roof.cfg",), amount_min=5, amount_max=5, dummy_name="FireDummy"),
        EffectSpawn(
            ("data/fx/fire_window.cfg",), amount_min=3, amount_max=3, dummy_name="FireDummy", direction="Horizontal"
        ),
        EffectSpawn(("data/fx/crowd.cfg",), spawn_behaviour="FALLBACK_ONLY", fallback_block_size=3),
    ),
)


@pytest.fixture
def root(env: Env) -> bpy.types.Object:
    assert bpy.ops.anno.import_asset(filepath=str(env.cfg_file)) == {"FINISHED"}
    asset = next(o for o in bpy.data.objects if o.anno.kind == kinds.ASSET)
    select_only(bpy.context, asset)
    get_session().catalog_values["incidents"] = IncidentCatalog({FIRE.guid: FIRE})
    yield asset
    incident_preview.clear(asset)
    get_session().catalog_values.pop("incidents", None)


def _add(variant: str) -> bpy.types.Object:
    assert bpy.ops.anno.add_incident_dummy(variant=variant) == {"FINISHED"}
    return bpy.context.active_object


def test_added_dummies_are_numbered_and_classified(root: bpy.types.Object) -> None:
    _add("FIRE")
    _add("FIRE_WINDOW")
    _add("RIOT_WINDOW")
    infos = {info.name: info for _obj, info in ifo_dummies(root)}
    assert {"FireDummy_0", "FireDummy_1", "RiotDummy_0"} <= set(infos)
    assert not infos["FireDummy_0"].horizontal
    assert infos["FireDummy_1"].horizontal and infos["RiotDummy_0"].horizontal
    assert all(is_ifo_dummy(o) for o in root.children_recursive if dummy_name(o).startswith("FireDummy"))


def test_preview_places_spawns_on_matching_dummies(root: bpy.types.Object) -> None:
    roof = _add("FIRE")
    window = _add("FIRE_WINDOW")
    settings = root.anno_incident_preview
    settings.effect_guid = FIRE.guid
    settings.show = True
    spawns = apply(bpy.context, root)
    by_item = [[s for s in spawns if s.item == i] for i in range(3)]
    assert [s.dummy for s in by_item[0]] == [dummy_name(roof)]  # no Direction: upright dummies only
    assert [s.dummy for s in by_item[1]] == [dummy_name(window)]
    assert by_item[2] and all(s.dummy is None for s in by_item[2])
    collection = incident_preview.collection_of(root)
    assert collection is not None and len(collection.objects) == len(spawns)
    targets = {o.constraints[0].target for o in collection.objects}
    assert targets == {roof, window, root}
    assert all(o.parent is None and o.anno.kind == kinds.NONE for o in collection.objects)

    settings.show = False
    assert apply(bpy.context, root) == ()
    assert incident_preview.collection_of(root) is None


def test_summary_flags_missing_window_dummies(root: bpy.types.Object) -> None:
    _add("FIRE")
    infos = [info for _obj, info in ifo_dummies(root)]
    text, empty = item_summary(FIRE.items[1], infos)
    assert empty and "0 of 1 FireDummy (window)" in text
    assert item_summary(FIRE.items[0], infos) == ("5 → 1 of 1 FireDummy", False)
