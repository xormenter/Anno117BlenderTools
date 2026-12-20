"""One ``IncidentEffectConfiguration/EffectsToSpawn/Item`` of ``assets.xml``."""

from __future__ import annotations

from dataclasses import dataclass

SPAWN_DUMMY = ""  # SpawnBehaviour unset: dummies, grid fallback only when no dummy matches and FallbackData exists
SPAWN_FALLBACK_ONLY = "FALLBACK_ONLY"
SPAWN_DUMMY_AND_FALLBACK = "DUMMY_AND_FALLBACK"
DIRECTION_ANY = ""
DIRECTION_GENERAL = "General"
DIRECTION_HORIZONTAL = "Horizontal"


@dataclass(frozen=True, slots=True)
class EffectSpawn:
    """Which cfgs to spawn, how many, and on which dummies or fallback grid cells.

    ``cfgs`` keeps duplicates: they act as weights when ``pick_random`` is set.
    """

    cfgs: tuple[str, ...]
    pick_random: bool = False
    amount_min: int = 1
    amount_max: int = 1
    scale_with_object_size: bool = False
    dummy_name: str = ""
    direction: str = DIRECTION_ANY
    min_dummy_height: float | None = None
    scale_with_dummy_size: bool = False
    spawn_behaviour: str = SPAWN_DUMMY
    fallback_block_size: int | None = None
    fallback_scale: float | None = None

    @property
    def has_fallback(self) -> bool:
        """Whether the item has ``FallbackData`` (or always falls back)."""
        return self.fallback_block_size is not None or self.spawn_behaviour == SPAWN_FALLBACK_ONLY
