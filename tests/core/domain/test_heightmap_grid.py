"""Tests for the MeshHeightmap resize helpers."""

from __future__ import annotations

import numpy as np
import pytest

from anno117_tools.core.domain.heightmap_grid import HeightGrid, current_margin, fit_heightmap


def _grid(width: int, height: int, start=(0.0, 0.0), step=(1.0, 1.0)) -> HeightGrid:
    g = HeightGrid.empty(start, step, width, height)
    g.z[:] = np.arange(g.count, dtype=np.float32) + 1
    g.has_h[:] = True
    g.has_t[0], g.flags[0], g.pivot[0] = True, 7, (1, 2, 3)
    return g


def test_empty_grid_covers_bounds() -> None:
    new = fit_heightmap(HeightGrid.empty((0, 0), (0.5, 0.5), 0, 0), (-1.0, -2.0, 1.0, 2.0), 0.5)
    assert new.start == (-1.5, -2.5)
    assert (new.width, new.height) == (7, 11)
    assert not new.has_h.any()


def test_same_step_keeps_points_exactly() -> None:
    old = _grid(3, 3)
    new = fit_heightmap(old, (0.0, 0.0, 2.0, 2.0), 1.0)
    assert new.start == (-1.0, -1.0)
    assert (new.width, new.height) == (5, 5)
    grid = new.z.reshape(5, 5)
    assert np.array_equal(grid[1:4, 1:4], old.z.reshape(3, 3))
    assert grid[0, 0] == 0 and not new.has_h[0]
    k = 1 * 5 + 1
    assert new.has_t[k] and new.flags[k] == 7 and tuple(new.pivot[k]) == (1, 2, 3)


def test_same_step_snaps_to_old_lattice() -> None:
    new = fit_heightmap(_grid(3, 3, start=(0.25, 0.25)), (0.0, 0.0, 2.0, 2.0), 0.0)
    assert new.start == (-0.75, -0.75)


def test_edge_fill_and_shrink() -> None:
    old = _grid(3, 1 + 1)
    new = fit_heightmap(old, (0.0, 0.0, 3.0, 1.0), 0.0, fill="EDGE")
    assert new.width == 4
    assert new.z.reshape(2, 4)[0, 3] == old.z[2]
    small = fit_heightmap(_grid(5, 5), (1.0, 1.0, 2.0, 2.0), 0.0)
    assert (small.width, small.height) == (2, 2)
    assert small.z[0] == 7  # old row 1, col 1


def test_new_step_interpolates() -> None:
    old = HeightGrid.empty((0, 0), (1, 1), 2, 2)
    old.z[:] = (0, 2, 0, 2)
    new = fit_heightmap(old, (0.0, 0.0, 1.0, 1.0), 0.0, step=(0.5, 0.5))
    assert (new.width, new.height) == (3, 3)
    assert new.z.reshape(3, 3)[0].tolist() == pytest.approx([0, 1, 2])


def test_cleared_and_margin() -> None:
    old = _grid(3, 3, start=(-1, -1))
    cleared = old.cleared()
    assert not cleared.z.any() and not cleared.has_h.any() and cleared.has_t[0]
    assert current_margin(old, (-0.5, -0.5, 0.5, 0.5)) == pytest.approx(0.5)
