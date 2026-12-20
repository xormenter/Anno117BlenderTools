from __future__ import annotations

import math

from anno117_tools.core.domain.dummy_categories import (
    dummy_prefix,
    incident_category,
    is_horizontal,
    tilt_deg,
)

IDENTITY = (0.0, 0.0, 0.0, 1.0)
S = math.sqrt(0.5)


def test_prefix_strips_number() -> None:
    assert dummy_prefix("FireDummy_104") == "FireDummy"
    assert dummy_prefix("FireDummy") == "FireDummy"
    assert dummy_prefix("Some_Name_2") == "Some_Name"


def test_incident_category() -> None:
    assert incident_category("RiotDummy_3") == "RiotDummy"
    assert incident_category("DiseaseDummy_0") == "DiseaseDummy"
    assert incident_category("PathPlannerDummy_1") is None


def test_identity_points_up_and_is_not_horizontal() -> None:
    assert math.isclose(tilt_deg(IDENTITY), 90.0)
    assert not is_horizontal(IDENTITY)


def test_turn_around_vertical_axis_stays_up() -> None:
    assert not is_horizontal((0.0, -0.7099044, 0.0, 0.7042981))  # FireDummy_104 of institution_01


def test_tipped_over_is_horizontal() -> None:
    assert is_horizontal((0.0, 0.0, S, S))  # 90 deg around Z
    assert is_horizontal((S, 0.0, 0.0, S))  # 90 deg around X
    assert is_horizontal((0.0067318813, -0.009115032, 0.7199494, 0.6939341))  # a real tipped FireDummy
