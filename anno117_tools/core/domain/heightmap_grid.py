"""MeshHeightmap grid: placement plus per-point data, and resizing it to a bounding box.

Points sit at ``start + (col, row) * step`` (asset space X / Z), row-major, ``width * height`` of them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

EPS = 1e-4
FILL_MODES = ("ZERO", "EDGE")


@dataclass
class HeightGrid:
    """One heightmap: placement, size and per-point arrays (all of length ``width * height``)."""

    start: tuple[float, float]
    step: tuple[float, float]
    width: int
    height: int
    z: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    has_h: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool))
    has_t: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool))
    flags: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    pivot: np.ndarray = field(default_factory=lambda: np.zeros((0, 3), dtype=np.float32))

    @classmethod
    def empty(cls, start: tuple[float, float], step: tuple[float, float], width: int, height: int) -> HeightGrid:
        n = width * height
        return cls(
            start,
            step,
            width,
            height,
            np.zeros(n, dtype=np.float32),
            np.zeros(n, dtype=bool),
            np.zeros(n, dtype=bool),
            np.zeros(n, dtype=np.int32),
            np.zeros((n, 3), dtype=np.float32),
        )

    @property
    def count(self) -> int:
        return self.width * self.height

    def positions(self) -> tuple[np.ndarray, np.ndarray]:
        """X and Z of every point."""
        rows, cols = np.divmod(np.arange(self.count), max(self.width, 1))
        return self.start[0] + cols * self.step[0], self.start[1] + rows * self.step[1]

    def cleared(self) -> HeightGrid:
        """Same placement, all heights 0 (point transforms are kept)."""
        out = HeightGrid.empty(self.start, self.step, self.width, self.height)
        out.has_t, out.flags, out.pivot = self.has_t.copy(), self.flags.copy(), self.pivot.copy()
        return out


def _axis(lo: float, hi: float, step: float, anchor: float | None) -> tuple[float, int]:
    """(start, point count) covering [lo, hi]; start lies on the anchor's lattice when there is one."""
    start = lo if anchor is None else anchor + math.floor((lo - anchor) / step + EPS) * step
    count = max(2, math.ceil((hi - start) / step - EPS) + 1)
    return start, count


def fit_heightmap(
    old: HeightGrid,
    bounds: tuple[float, float, float, float],
    margin: float,
    step: tuple[float, float] | None = None,
    fill: str = "ZERO",
) -> HeightGrid:
    """``old`` resized to cover ``bounds`` (min_x, min_z, max_x, max_z) plus ``margin``, keeping its data.

    ``step`` defaults to the old step. With the same step the new grid is snapped to the old lattice and
    overlapping points are copied exactly (height and transform). With a new step heights are interpolated.
    Points outside the old grid get 0 (``fill="ZERO"``) or the nearest edge height (``fill="EDGE"``).
    """
    if fill not in FILL_MODES:
        raise ValueError(f"fill must be one of {FILL_MODES}")
    step = step or old.step
    if step[0] <= 0 or step[1] <= 0:
        raise ValueError("step must be positive")
    has_old = old.count > 0
    same = has_old and abs(step[0] - old.step[0]) < EPS and abs(step[1] - old.step[1]) < EPS
    x0, w = _axis(bounds[0] - margin, bounds[2] + margin, step[0], old.start[0] if same else None)
    z0, h = _axis(bounds[1] - margin, bounds[3] + margin, step[1], old.start[1] if same else None)
    new = HeightGrid.empty((x0, z0), step, w, h)
    if not has_old:
        return new
    xs, zs = new.positions()
    fc = (xs - old.start[0]) / old.step[0]
    fr = (zs - old.start[1]) / old.step[1]
    inside = (fc > -EPS) & (fc < old.width - 1 + EPS) & (fr > -EPS) & (fr < old.height - 1 + EPS)

    # exact hits keep everything
    ic, ir = np.rint(fc).astype(np.int64), np.rint(fr).astype(np.int64)
    exact = inside & (np.abs(fc - ic) < EPS) & (np.abs(fr - ir) < EPS)
    src = (ir * old.width + ic)[exact]
    new.z[exact] = old.z[src]
    new.has_h[exact] = old.has_h[src]
    new.has_t[exact] = old.has_t[src]
    new.flags[exact] = old.flags[src]
    new.pivot[exact] = old.pivot[src]

    # everything else is sampled (bilinear, clamped to the old grid = nearest edge outside)
    rest = ~exact if fill == "EDGE" else inside & ~exact
    if np.any(rest):
        grid = old.z.reshape(old.height, old.width)
        cc = np.clip(fc[rest], 0, old.width - 1)
        rr = np.clip(fr[rest], 0, old.height - 1)
        c0 = np.minimum(np.floor(cc).astype(np.int64), max(old.width - 2, 0))
        r0 = np.minimum(np.floor(rr).astype(np.int64), max(old.height - 2, 0))
        c1, r1 = np.minimum(c0 + 1, old.width - 1), np.minimum(r0 + 1, old.height - 1)
        tc, tr = cc - c0, rr - r0
        top = grid[r0, c0] * (1 - tc) + grid[r0, c1] * tc
        bottom = grid[r1, c0] * (1 - tc) + grid[r1, c1] * tc
        z = top * (1 - tr) + bottom * tr
        new.z[rest] = z
        new.has_h[rest] = np.abs(z) > 1e-5
    return new


def current_margin(grid: HeightGrid, bounds: tuple[float, float, float, float]) -> float:
    """How far the grid reaches past ``bounds`` (smallest side, never negative)."""
    if grid.count == 0:
        return 0.0
    gx1 = grid.start[0] + (grid.width - 1) * grid.step[0]
    gz1 = grid.start[1] + (grid.height - 1) * grid.step[1]
    return max(0.0, min(bounds[0] - grid.start[0], bounds[1] - grid.start[1], gx1 - bounds[2], gz1 - bounds[3]))
