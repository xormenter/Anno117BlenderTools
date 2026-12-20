"""An asset with an ``IncidentEffectConfiguration`` (an incident or a standalone effect configuration)."""

from __future__ import annotations

from dataclasses import dataclass

from .effect_spawn import EffectSpawn


@dataclass(frozen=True, slots=True)
class IncidentEffect:
    """GUID, name, template and the spawn items of one effect configuration. ``source`` is "vanilla" or a mod."""

    guid: int
    name: str
    template: str
    items: tuple[EffectSpawn, ...]
    source: str = "vanilla"

    @property
    def label(self) -> str:
        """Display text: ``Infection Fire (23870)``."""
        return f"{self.name or self.template} ({self.guid})"
