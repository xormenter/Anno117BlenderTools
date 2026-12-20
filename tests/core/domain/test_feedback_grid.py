"""Tests for the FeedbackArea grid helpers."""

from __future__ import annotations

from anno117_tools.core.domain.feedback_grid import (
    FeedbackGrid,
    current_margin,
    derive_aq,
    fit_to_bounds,
)


def test_lines_roundtrip() -> None:
    grid = FeedbackGrid.from_lines(-0.5, -0.5, [b"0110", b"0010"])
    assert (grid.cols, grid.rows) == (4, 2)
    assert grid.cells == {(0, 1), (0, 2), (1, 2)}
    assert grid.lines() == ["0110", "0010"]
    assert grid.cell_at(-0.2, -0.4) == (0, 1)
    assert grid.cell_at(0.6, 0.0) is None


def test_derive_single_cell_and_square() -> None:
    one = derive_aq(FeedbackGrid.from_lines(0.0, 0.0, ["1"]), padding=0)
    assert len(one.cells) >= 1
    square = FeedbackGrid.from_lines(-1.0, -1.0, ["11111111"] * 8)  # 2 m x 2 m
    aq = derive_aq(square)
    # a rotated square has the same area: about 64 cells
    assert 50 <= len(aq.cells) <= 80
    lo_u, lo_v, hi_u, hi_v = aq.active_bounds()  # type: ignore[misc]
    assert abs((hi_u - lo_u) - 2.0 * 2**0.5) <= 0.5
    assert abs((hi_v - lo_v) - 2.0 * 2**0.5) <= 0.5


def test_derive_empty() -> None:
    assert derive_aq(FeedbackGrid(0.0, 0.0, 3, 3)).cells == frozenset()


def test_fit_keeps_cells_and_margin() -> None:
    grid = FeedbackGrid.from_lines(-1.0, -1.0, ["00000000", "00011000"] + ["00000000"] * 6)
    blocker = (-0.5, -0.5, 0.5, 0.5)
    assert current_margin(grid, blocker) == 0.5
    bigger = fit_to_bounds(grid, (-1.0, -1.0, 1.0, 1.0), 0.5, fill=False)
    assert (bigger.min_x, bigger.min_z, bigger.cols, bigger.rows) == (-1.5, -1.5, 12, 12)
    assert bigger.cells == {(3, 5), (3, 6)}
    filled = fit_to_bounds(grid, blocker, 0.0, fill=True)
    assert len(filled.cells) == filled.cols * filled.rows == 16


def test_derive_scale_grows() -> None:
    square = FeedbackGrid.from_lines(0.0, 0.0, ["1111"] * 4)
    assert len(derive_aq(square, scale=1.2).cells) > len(derive_aq(square).cells)
