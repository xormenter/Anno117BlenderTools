from __future__ import annotations

import math

from anno117_tools.core.game_data.effect_spawn import EffectSpawn
from anno117_tools.core.game_data.incident_effect import IncidentEffect
from anno117_tools.core.incidents.dummy_info import DummyInfo
from anno117_tools.core.incidents.placement import candidates, fallback_cells, plan_spawns

S = math.sqrt(0.5)
UP = (0.0, 0.0, S, S)
SIDE = (0.0, 0.0, 0.0, 1.0)

DUMMIES = (
    DummyInfo("FireDummy_1", (0.0, 2.0, 0.0), UP, (0.25, 0.25, 0.25)),
    DummyInfo("FireDummy_2", (1.0, 1.0, 0.0), UP, (0.5, 0.5, 0.5)),
    DummyInfo("FireDummy_3", (1.0, 1.0, 1.0), SIDE, (0.25, 0.25, 0.25)),
    DummyInfo("RiotDummy_1", (0.0, 0.2, 0.0), SIDE),
    DummyInfo("RiotDummy_2", (0.0, 1.5, 0.0), SIDE),
    DummyInfo("RiotDummy_3", (0.0, 1.5, 0.0), UP),
)


def _effect(*items: EffectSpawn) -> IncidentEffect:
    return IncidentEffect(1, "Test", "IncidentInfection", items)


def test_candidates_filter_by_name_direction_and_height() -> None:
    any_fire = EffectSpawn(("a.cfg",), dummy_name="FireDummy")
    window_fire = EffectSpawn(("a.cfg",), dummy_name="FireDummy", direction="Horizontal")
    riot_window = EffectSpawn(("a.cfg",), dummy_name="RiotDummy", direction="Horizontal", min_dummy_height=0.6)
    general = EffectSpawn(("a.cfg",), dummy_name="RiotDummy", direction="General")
    assert [d.name for d in candidates(any_fire, DUMMIES)] == ["FireDummy_1", "FireDummy_2"]
    assert [d.name for d in candidates(window_fire, DUMMIES)] == ["FireDummy_3"]
    assert [d.name for d in candidates(riot_window, DUMMIES)] == ["RiotDummy_2"]
    assert len(candidates(general, DUMMIES)) == 3


def test_amount_is_capped_by_candidates_and_each_dummy_used_once() -> None:
    item = EffectSpawn(("a.cfg",), amount_min=10, amount_max=15, dummy_name="FireDummy", direction="General")
    spawns = plan_spawns(_effect(item), DUMMIES)
    assert sorted(s.dummy or "" for s in spawns) == ["FireDummy_1", "FireDummy_2", "FireDummy_3"]


def test_same_seed_same_result_and_pick_random_uses_one_cfg() -> None:
    item = EffectSpawn(("a.cfg", "b.cfg"), pick_random=True, amount_min=1, amount_max=3, dummy_name="FireDummy")
    first = plan_spawns(_effect(item), DUMMIES, seed=7)
    assert first == plan_spawns(_effect(item), DUMMIES, seed=7)
    assert all(s.cfg in ("a.cfg", "b.cfg") for s in first)
    assert len({s.dummy for s in first}) == len(first)


def test_without_pick_random_all_cfgs_spawn() -> None:
    item = EffectSpawn(("a.cfg", "b.cfg"), amount_min=1, amount_max=1, dummy_name="FireDummy", direction="Horizontal")
    assert [s.cfg for s in plan_spawns(_effect(item), DUMMIES)] == ["a.cfg", "b.cfg"]


def test_scale_with_object_size_and_dummy_size() -> None:
    item = EffectSpawn(
        ("a.cfg",),
        amount_min=1,
        amount_max=3,
        scale_with_object_size=True,
        dummy_name="FireDummy",
        direction="General",
        scale_with_dummy_size=True,
    )
    small = plan_spawns(_effect(item), DUMMIES, footprint=(0.0, 0.0, 1.0, 1.0))
    big = plan_spawns(_effect(item), DUMMIES, footprint=(0.0, 0.0, 6.0, 6.0))
    assert len(small) == 1 and len(big) == 3
    assert {s.scale for s in big} == {1.0, 2.0}


def test_fallback_only_ignores_dummies() -> None:
    item = EffectSpawn(("crowd.cfg",), dummy_name="RiotDummy", spawn_behaviour="FALLBACK_ONLY", fallback_block_size=3)
    spawns = plan_spawns(_effect(item), DUMMIES, footprint=(0.0, 0.0, 6.0, 3.0))
    assert [s.dummy for s in spawns] == [None, None]
    assert [s.position for s in spawns] == [(1.5, 0.0, 1.5), (4.5, 0.0, 1.5)]


def test_fallback_when_no_dummy_matches_and_fallback_data_exists() -> None:
    item = EffectSpawn(("c.cfg",), dummy_name="ChimneyDummy", fallback_block_size=2, fallback_scale=0.3)
    spawns = plan_spawns(_effect(item), DUMMIES, footprint=(0.0, 0.0, 2.0, 2.0))
    assert [(s.dummy, s.scale) for s in spawns] == [(None, 0.3)]
    no_fallback = EffectSpawn(("c.cfg",), dummy_name="ChimneyDummy")
    assert plan_spawns(_effect(no_fallback), DUMMIES) == ()


def test_dummy_and_fallback_does_both() -> None:
    item = EffectSpawn(
        ("c.cfg",),
        dummy_name="FireDummy",
        direction="Horizontal",
        spawn_behaviour="DUMMY_AND_FALLBACK",
        fallback_block_size=2,
    )
    spawns = plan_spawns(_effect(item), DUMMIES, footprint=(0.0, 0.0, 2.0, 2.0))
    assert [s.dummy for s in spawns] == ["FireDummy_3", None]


def test_fallback_cells_without_footprint() -> None:
    assert fallback_cells(None, 3) == ((0.0, 0.0),)


def test_every_dummy_ignores_amount() -> None:
    item = EffectSpawn(cfgs=("a.cfg",), amount_min=1, amount_max=1, dummy_name="FireDummy")
    spawns = plan_spawns(_effect(item), DUMMIES, every_dummy=True)
    assert sorted(s.dummy for s in spawns) == ["FireDummy_1", "FireDummy_2"]
