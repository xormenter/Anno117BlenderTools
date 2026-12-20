"""An ifo ``<Dummy>`` as the incident placement needs it."""

from __future__ import annotations

from dataclasses import dataclass

from ..domain.dummy_categories import dummy_prefix, is_horizontal


@dataclass(frozen=True, slots=True)
class DummyInfo:
    """Name, position, rotation quaternion ``(x, y, z, w)`` and half extents, all in Anno space (Y up)."""

    name: str
    position: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotation: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)
    extents: tuple[float, float, float] = (0.0, 0.0, 0.0)

    @property
    def prefix(self) -> str:
        """The name without its ``_<n>`` number."""
        return dummy_prefix(self.name)

    @property
    def horizontal(self) -> bool:
        """Whether the dummy passes ``Direction Horizontal``."""
        return is_horizontal(self.rotation)

    @property
    def height(self) -> float:
        """Height above the model origin (``MinDummyHeight`` is compared with this)."""
        return self.position[1]
