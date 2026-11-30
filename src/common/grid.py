from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import numpy as np
from numpy.typing import NDArray


def _decimal_from_number(value: Any, field: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a finite decimal number")
    try:
        result = Decimal(str(value))
    except Exception as exc:
        raise ValueError(f"{field} must be a finite decimal number") from exc
    if not result.is_finite():
        raise ValueError(f"{field} must be a finite decimal number")
    return result


def _scaled_integer(value: Decimal, common_exponent: int) -> int:
    parts = value.as_tuple()
    coefficient = 0
    for digit in parts.digits:
        coefficient = coefficient * 10 + digit
    if parts.sign:
        coefficient = -coefficient
    return coefficient * 10 ** (parts.exponent - common_exponent)


@dataclass(frozen=True, slots=True)
class DeterministicGridAxis:
    """Exact decimal grid-axis specification shared by Modules 2 and 3."""

    minimum: Decimal
    maximum: Decimal
    step: Decimal
    count: int
    _minimum_scaled: int
    _step_scaled: int
    _common_exponent: int

    @property
    def last(self) -> Decimal:
        scaled = self._minimum_scaled + (self.count - 1) * self._step_scaled
        return Decimal(f"{scaled}e{self._common_exponent}")

    def to_float64(self) -> NDArray[np.float64]:
        values = np.fromiter(
            (
                float(
                    f"{self._minimum_scaled + index * self._step_scaled}"
                    f"e{self._common_exponent}"
                )
                for index in range(self.count)
            ),
            dtype=np.float64,
            count=self.count,
        )
        if values[0] != float(self.minimum):
            raise ArithmeticError("grid axis does not start at the requested minimum")
        if values[-1] > float(self.maximum):
            raise ArithmeticError("grid axis exceeds the requested maximum")
        if values.size > 1 and np.any(np.diff(values) <= 0.0):
            raise ArithmeticError("grid axis cannot be represented as strictly increasing float64 values")
        return values


def deterministic_grid_axis(
    minimum: int | float | Decimal,
    maximum: int | float | Decimal,
    step: int | float | Decimal,
) -> DeterministicGridAxis:
    """Build an axis using the decimal semantics of the supplied JSON numbers."""

    minimum_decimal = _decimal_from_number(minimum, "minimum")
    maximum_decimal = _decimal_from_number(maximum, "maximum")
    step_decimal = _decimal_from_number(step, "step")
    if minimum_decimal >= maximum_decimal:
        raise ValueError("grid axis minimum must be less than maximum")
    if step_decimal <= 0:
        raise ValueError("grid axis step must be greater than zero")

    common_exponent = min(
        minimum_decimal.as_tuple().exponent,
        maximum_decimal.as_tuple().exponent,
        step_decimal.as_tuple().exponent,
    )
    minimum_scaled = _scaled_integer(minimum_decimal, common_exponent)
    maximum_scaled = _scaled_integer(maximum_decimal, common_exponent)
    step_scaled = _scaled_integer(step_decimal, common_exponent)
    interval_count = (maximum_scaled - minimum_scaled) // step_scaled
    count = interval_count + 1

    return DeterministicGridAxis(
        minimum=minimum_decimal,
        maximum=maximum_decimal,
        step=step_decimal,
        count=count,
        _minimum_scaled=minimum_scaled,
        _step_scaled=step_scaled,
        _common_exponent=common_exponent,
    )
