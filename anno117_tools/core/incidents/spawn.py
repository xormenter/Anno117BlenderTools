"""One effect the placement simulation puts on a model."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Spawn:
    """``item`` indexes ``IncidentEffect.items``. ``dummy`` is ``None`` for a fallback grid cell."""

    item: int
    cfg: str
    dummy: str | None
    position: tuple[float, float, float]
    scale: float = 1.0
