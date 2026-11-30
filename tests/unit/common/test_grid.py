from __future__ import annotations

from decimal import Decimal

import pytest

from common.grid import deterministic_grid_axis


def test_decimal_fraction_axis_includes_exact_upper_bound() -> None:
    axis = deterministic_grid_axis(0.0, 0.3, 0.1)

    assert axis.count == 4
    assert axis.last == Decimal("0.3")
    assert axis.to_float64().tolist() == [0.0, 0.1, 0.2, 0.3]


def test_regular_exactly_divisible_axis() -> None:
    axis = deterministic_grid_axis(10.0, 20.0, 2.5)

    assert axis.count == 5
    assert axis.last == Decimal("20.0")
    assert axis.to_float64().tolist() == [10.0, 12.5, 15.0, 17.5, 20.0]


def test_non_divisible_axis_stops_below_upper_bound() -> None:
    axis = deterministic_grid_axis(0.0, 1.0, 0.3)

    assert axis.count == 4
    assert axis.last == Decimal("0.9")
    assert axis.last < axis.maximum
    assert axis.to_float64().tolist() == [0.0, 0.3, 0.6, 0.9]


def test_axis_with_negative_start_is_strictly_increasing() -> None:
    axis = deterministic_grid_axis(-0.3, 0.3, 0.1)
    values = axis.to_float64()

    assert axis.count == 7
    assert values.tolist() == [-0.3, -0.2, -0.1, 0.0, 0.1, 0.2, 0.3]
    assert all(left < right for left, right in zip(values, values[1:]))


@pytest.mark.parametrize(
    ("minimum", "maximum", "step"),
    [(0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (0.0, 1.0, 0.0)],
)
def test_invalid_axis_definition_is_rejected(
    minimum: float, maximum: float, step: float
) -> None:
    with pytest.raises(ValueError):
        deterministic_grid_axis(minimum, maximum, step)
