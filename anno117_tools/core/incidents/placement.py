"""Emulation of the game's incident effect placement: which cfg goes on which dummy or fallback cell.

Guessed parts (see the research notes on incident effects), kept as constants so a game test can tune them:
``ScaleWithObjectSize`` interpolates the amount by footprint area up to ``REFERENCE_AREA`` tiles,
``ScaleWithDummySize`` scales by the dummy's largest half extent relative to ``REFERENCE_EXTENT``,
the fallback grid puts one spawn in the centre of every ``SpawnBlockSize`` square of the footprint, and a dummy is
used at most once per item.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence

from ..game_data.effect_spawn import (
    DIRECTION_GENERAL,
    DIRECTION_HORIZONTAL,
    SPAWN_DUMMY_AND_FALLBACK,
    SPAWN_FALLBACK_ONLY,
    EffectSpawn,
)
from ..game_data.incident_effect import IncidentEffect
from .dummy_info import DummyInfo
from .spawn import Spawn

REFERENCE_AREA = 36.0  # tiles (6x6) at which ScaleWithObjectSize reaches Amount/Max
REFERENCE_EXTENT = 0.25  # half extent of a dummy at which ScaleWithDummySize gives scale 1

Footprint = tuple[float, float, float, float]  # min_x, min_z, max_x, max_z in Anno space (1 unit = 1 tile)


def candidates(item: EffectSpawn, dummies: Sequence[DummyInfo]) -> tuple[DummyInfo, ...]:
    """The dummies an item may use: matching name prefix, direction filter and minimum height.

    ``Horizontal`` takes only level (window) dummies, ``General`` takes any, and no direction takes only upright ones
    (otherwise roof flames and ground rubble would also land in the windows).
    """
    if not item.dummy_name:
        return ()
    return tuple(
        d
        for d in dummies
        if d.prefix == item.dummy_name
        and _direction_ok(item.direction, d.horizontal)
        and (item.min_dummy_height is None or d.height >= item.min_dummy_height)
    )


def _direction_ok(direction: str, horizontal: bool) -> bool:
    if direction == DIRECTION_HORIZONTAL:
        return horizontal
    return direction == DIRECTION_GENERAL or not horizontal


def size_factor(footprint: Footprint | None) -> float:
    """0..1: how close the footprint area is to ``REFERENCE_AREA``. Without a footprint: 0.5."""
    if footprint is None:
        return 0.5
    area = max(0.0, footprint[2] - footprint[0]) * max(0.0, footprint[3] - footprint[1])
    return min(1.0, area / REFERENCE_AREA)


def amount(item: EffectSpawn, factor: float, rng: random.Random) -> int:
    """How many spawns the item makes: scaled by ``factor`` or random in ``Min..Max``."""
    if item.scale_with_object_size:
        return item.amount_min + round((item.amount_max - item.amount_min) * factor)
    return rng.randint(item.amount_min, item.amount_max)


def fallback_cells(footprint: Footprint | None, block: int) -> tuple[tuple[float, float], ...]:
    """Centres of the ``block`` x ``block`` cells covering the footprint (at least one cell)."""
    if footprint is None:
        return ((0.0, 0.0),)
    min_x, min_z, max_x, max_z = footprint
    size = float(max(1, block))
    nx = max(1, math.ceil((max_x - min_x) / size - 1e-6))
    nz = max(1, math.ceil((max_z - min_z) / size - 1e-6))
    step_x = (max_x - min_x) / nx
    step_z = (max_z - min_z) / nz
    return tuple((min_x + (i + 0.5) * step_x, min_z + (j + 0.5) * step_z) for i in range(nx) for j in range(nz))


def plan_spawns(
    effect: IncidentEffect,
    dummies: Sequence[DummyInfo],
    footprint: Footprint | None = None,
    seed: int = 1,
    factor: float | None = None,
    every_dummy: bool = False,
) -> tuple[Spawn, ...]:
    """Every spawn of ``effect`` on a model with these dummies. Same inputs and seed give the same result.

    ``factor`` overrides the footprint-based size factor (0..1). ``every_dummy`` puts the item on every matching
    dummy instead of a random Amount of them.
    """
    rng = random.Random(seed)
    scale_factor = size_factor(footprint) if factor is None else max(0.0, min(1.0, factor))
    spawns: list[Spawn] = []
    for index, item in enumerate(effect.items):
        if not item.cfgs:
            continue
        usable = candidates(item, dummies)
        use_dummies = item.spawn_behaviour != SPAWN_FALLBACK_ONLY
        use_fallback = item.spawn_behaviour in (SPAWN_FALLBACK_ONLY, SPAWN_DUMMY_AND_FALLBACK) or (
            not usable and item.fallback_block_size is not None
        )
        if use_dummies and usable:
            chosen = (
                list(usable)
                if every_dummy
                else rng.sample(list(usable), min(amount(item, scale_factor, rng), len(usable)))
            )
            for dummy in chosen:
                scale = max(dummy.extents) / REFERENCE_EXTENT if item.scale_with_dummy_size else 1.0
                for cfg in _cfgs(item, rng):
                    spawns.append(Spawn(index, cfg, dummy.name, dummy.position, scale))
        if use_fallback:
            for x, z in fallback_cells(footprint, item.fallback_block_size or 1):
                for cfg in _cfgs(item, rng):
                    spawns.append(Spawn(index, cfg, None, (x, 0.0, z), item.fallback_scale or 1.0))
    return tuple(spawns)


def _cfgs(item: EffectSpawn, rng: random.Random) -> tuple[str, ...]:
    return (rng.choice(item.cfgs),) if item.pick_random else item.cfgs
