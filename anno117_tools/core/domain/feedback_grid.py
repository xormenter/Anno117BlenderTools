"""The ifo FeedbackArea layers as plain cell grids, and the helpers that derive or resize them (no bpy).

A layer is a ``cols`` x ``rows`` grid of ``CELL_SIZE`` cells whose lower corner is ``(min_x, min_z)`` in metres;
column = Anno x, row = Anno z. The XZ layer is the footprint in the normal orientation, AQ the same footprint for a
45° placement on a grid rotated by 45°: a point (x, z) lands at u = (x - z)·√½ (AQ column), v = (x + z)·√½ (AQ row).
The game's AQ is not an exact function of XZ (it seems made from the original outline), so ``derive_aq`` gives a
starting point to adjust, not the game's answer: compact footprints match well, thin or irregular ones less so.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

CELL_SIZE = 0.25
DERIVE_SAMPLES = 6  # sub-samples per axis and XZ cell for the coverage estimate
DERIVE_THRESHOLD = 0.3  # covered fraction of an AQ cell that makes it active
_HALF_SQRT2 = math.sqrt(0.5)

Cell = tuple[int, int]  # (row, col)


@dataclass(frozen=True, slots=True)
class FeedbackGrid:
    """One layer: grid placement and the set of active (row, col) cells."""

    min_x: float
    min_z: float
    cols: int
    rows: int
    cells: frozenset[Cell] = field(default_factory=frozenset)

    @classmethod
    def from_lines(cls, min_x: float, min_z: float, lines: list[bytes] | list[str]) -> FeedbackGrid:
        """Grid from ``Line`` rows of ``0``/``1`` characters (ragged rows take the longest width)."""
        texts = [line.decode("ascii") if isinstance(line, bytes) else line for line in lines]
        cells = frozenset((r, c) for r, text in enumerate(texts) for c, ch in enumerate(text) if ch == "1")
        return cls(min_x, min_z, max((len(t) for t in texts), default=0), len(texts), cells)

    def lines(self) -> list[str]:
        """The ``Line`` texts of the grid."""
        return ["".join("1" if (r, c) in self.cells else "0" for c in range(self.cols)) for r in range(self.rows)]

    def cell_at(self, x: float, z: float) -> Cell | None:
        """The cell containing the point, or None outside the grid."""
        col = math.floor((x - self.min_x) / CELL_SIZE + 1e-9)
        row = math.floor((z - self.min_z) / CELL_SIZE + 1e-9)
        if 0 <= row < self.rows and 0 <= col < self.cols:
            return (row, col)
        return None

    def bounds(self) -> tuple[float, float, float, float]:
        """(min_x, min_z, max_x, max_z) of the whole grid."""
        return (self.min_x, self.min_z, self.min_x + self.cols * CELL_SIZE, self.min_z + self.rows * CELL_SIZE)

    def active_bounds(self) -> tuple[float, float, float, float] | None:
        """(min_x, min_z, max_x, max_z) of the active cells, or None when there are none."""
        if not self.cells:
            return None
        rs = [r for r, _ in self.cells]
        cs = [c for _, c in self.cells]
        return (
            self.min_x + min(cs) * CELL_SIZE,
            self.min_z + min(rs) * CELL_SIZE,
            self.min_x + (max(cs) + 1) * CELL_SIZE,
            self.min_z + (max(rs) + 1) * CELL_SIZE,
        )


def derive_aq(
    xz: FeedbackGrid, threshold: float = DERIVE_THRESHOLD, padding: int = 1, scale: float = 1.0
) -> FeedbackGrid:
    """AQ layer estimated from ``xz``: rotate sub-samples of each active cell by 45° and keep AQ cells covered by
    at least ``threshold`` of their area; the grid is the active cells' bounds plus ``padding`` cells.

    ``scale`` grows the footprint about its centre first: the game snaps a rotated building's logical size to the
    finer 45° grid, which measured as a per-asset factor of about 1.0-1.2 (no exact rule was found).
    """
    n = DERIVE_SAMPLES
    box = xz.active_bounds()
    cx, cz = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2) if box else (0.0, 0.0)
    counts: dict[Cell, int] = {}
    offsets = [(i + 0.5) / n * CELL_SIZE for i in range(n)]
    for r, c in xz.cells:
        x0 = xz.min_x + c * CELL_SIZE
        z0 = xz.min_z + r * CELL_SIZE
        for dx in offsets:
            for dz in offsets:
                x = cx + (x0 + dx - cx) * scale
                z = cz + (z0 + dz - cz) * scale
                u = (x - z) * _HALF_SQRT2
                v = (x + z) * _HALF_SQRT2
                key = (math.floor(v / CELL_SIZE), math.floor(u / CELL_SIZE))
                counts[key] = counts.get(key, 0) + 1
    need = max(1, math.ceil(threshold * n * n * scale * scale - 1e-9))
    absolute = [cell for cell, count in counts.items() if count >= need]
    if not absolute:
        return FeedbackGrid(0.0, 0.0, 0, 0)
    r0 = min(r for r, _ in absolute) - padding
    c0 = min(c for _, c in absolute) - padding
    rows = max(r for r, _ in absolute) - r0 + 1 + padding
    cols = max(c for _, c in absolute) - c0 + 1 + padding
    cells = frozenset((r - r0, c - c0) for r, c in absolute)
    return FeedbackGrid(c0 * CELL_SIZE, r0 * CELL_SIZE, cols, rows, cells)


def _snap_down(value: float) -> float:
    return math.floor(value / CELL_SIZE + 1e-6) * CELL_SIZE


def _snap_up(value: float) -> float:
    return math.ceil(value / CELL_SIZE - 1e-6) * CELL_SIZE


def current_margin(grid: FeedbackGrid, blocker: tuple[float, float, float, float]) -> float:
    """How far the grid reaches past the blocker bounds (smallest side, never negative)."""
    gx0, gz0, gx1, gz1 = grid.bounds()
    bx0, bz0, bx1, bz1 = blocker
    return max(0.0, min(bx0 - gx0, bz0 - gz0, gx1 - bx1, gz1 - bz1))


def fit_to_bounds(
    grid: FeedbackGrid, bounds: tuple[float, float, float, float], margin: float, fill: bool
) -> FeedbackGrid:
    """The grid resized to ``bounds`` (min_x, min_z, max_x, max_z) plus ``margin`` on every side, snapped to cells.

    With ``fill`` every cell is active; otherwise active cells keep their position and those outside are dropped.
    """
    x0, z0 = _snap_down(bounds[0] - margin), _snap_down(bounds[1] - margin)
    x1, z1 = _snap_up(bounds[2] + margin), _snap_up(bounds[3] + margin)
    cols = max(1, round((x1 - x0) / CELL_SIZE))
    rows = max(1, round((z1 - z0) / CELL_SIZE))
    if fill:
        cells = frozenset((r, c) for r in range(rows) for c in range(cols))
    else:
        dc = round((grid.min_x - x0) / CELL_SIZE)
        dr = round((grid.min_z - z0) / CELL_SIZE)
        moved = ((r + dr, c + dc) for r, c in grid.cells)
        cells = frozenset((r, c) for r, c in moved if 0 <= r < rows and 0 <= c < cols)
    return FeedbackGrid(x0, z0, cols, rows, cells)
