"""Exact route-E propagation boundaries and state classification."""
from __future__ import annotations

import math
from fractions import Fraction
from typing import Any

from pydantic import ValidationError

from contracts.gaussian_transient_plume_input import (
    GaussianTransientPlumeInputSnapshot,
)

from .results import PropagationEnvelope, PropagationState


def strict_finite_number(value: Any, field: str) -> float:
    if type(value) not in (int, float):
        raise TypeError(f"{field} must be a Python native finite real number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{field} must be finite")
    return result


def defensive_snapshot(
    snapshot: GaussianTransientPlumeInputSnapshot,
) -> GaussianTransientPlumeInputSnapshot:
    """Revalidate every public call, including warning confirmations."""
    if not isinstance(snapshot, GaussianTransientPlumeInputSnapshot):
        raise TypeError(
            "single-time transient plume evaluation requires exactly one "
            "GaussianTransientPlumeInputSnapshot"
        )
    try:
        return GaussianTransientPlumeInputSnapshot.model_validate(snapshot)
    except ValidationError:
        raise


def validate_query_time(snapshot: GaussianTransientPlumeInputSnapshot, value: Any) -> float:
    query_time = strict_finite_number(value, "query_time_s")
    if query_time < 0.0 or query_time > snapshot.calculation_end_time_s:
        raise ValueError(
            "query_time_s must be within [0, calculation_end_time_s]"
        )
    return query_time


def exact_downwind(snapshot, global_x_m, global_y_m):
    """Exact real expression on received binary coordinates and canonical U."""
    speed = Fraction(math.hypot(snapshot.wind_x_m_s, snapshot.wind_y_m_s))
    dx = Fraction(strict_finite_number(global_x_m, "global_x_m")) - Fraction(snapshot.source_x_m)
    dy = Fraction(strict_finite_number(global_y_m, "global_y_m")) - Fraction(snapshot.source_y_m)
    return (Fraction(snapshot.wind_x_m_s)*dx + Fraction(snapshot.wind_y_m_s)*dy)/speed


def propagation_envelope(
    snapshot: GaussianTransientPlumeInputSnapshot,
    query_time_s: Any,
) -> PropagationEnvelope:
    data = defensive_snapshot(snapshot)
    query = validate_query_time(data, query_time_s)
    speed = math.hypot(data.wind_x_m_s, data.wind_y_m_s)
    if not math.isfinite(speed) or speed <= 0.0:
        raise ArithmeticError("validated wind speed is not finite and positive")

    # Canonical IEEE input semantics: exact rational arithmetic on stored binary
    # values; only round displayed edge positions, never the comparison operands.
    exact_leading = Fraction(speed) * (Fraction(query) - Fraction(data.release_start_time_s))
    exact_trailing = Fraction(speed) * (Fraction(query) - Fraction(data.release_end_time_s))
    leading = float(exact_leading)
    trailing = float(exact_trailing)
    if not math.isfinite(leading) or not math.isfinite(trailing):
        raise ArithmeticError("propagation edge position is not finite")

    started = query >= data.release_start_time_s
    stopped = query >= data.release_end_time_s
    # This flag describes the continuous mathematical region, NOT the sampled
    # grid. Display rounding may collapse two distinct edges to the same float.
    exact_lower = max(Fraction(0), exact_trailing)
    active_empty = not started or exact_leading <= exact_lower
    lower = None if active_empty else float(exact_lower)
    upper = None if active_empty else leading
    released_duration = min(
        max(query - data.release_start_time_s, 0.0),
        data.release_end_time_s - data.release_start_time_s,
    )
    released_mass = data.release_rate_kg_s * released_duration
    if not math.isfinite(released_mass) or released_mass < 0.0:
        raise ArithmeticError("released mass is not finite and non-negative")
    return PropagationEnvelope(
        query_time_s=query,
        release_started=started,
        release_stopped=stopped,
        leading_edge_downwind_m=leading,
        trailing_edge_downwind_m=trailing,
        active_region_empty=active_empty,
        active_lower_downwind_m=None if active_empty else lower,
        active_upper_downwind_m=None if active_empty else upper,
        active_lower_inclusive=False,
        active_upper_inclusive=True,
        released_mass_kg=released_mass,
    )


def classify_propagation_state(
    *,
    downwind_x_m: float,
    envelope: PropagationEnvelope,
    snapshot: GaussianTransientPlumeInputSnapshot | None = None,
    global_x_m: float | None = None,
    global_y_m: float | None = None,
) -> tuple[PropagationState, str]:
    """Apply V0.3 priority; comparisons are exact float comparisons, no epsilon."""
    x = strict_finite_number(downwind_x_m, "downwind_x_m")
    query = envelope.query_time_s
    if snapshot is None or global_x_m is None or global_y_m is None:
        raise ValueError("exact classification requires snapshot and original global coordinates; display edges are not comparison inputs")
    speed = Fraction(math.hypot(snapshot.wind_x_m_s, snapshot.wind_y_m_s))
    x = exact_downwind(snapshot, global_x_m, global_y_m)
    leading = speed*(Fraction(query)-Fraction(snapshot.release_start_time_s))
    trailing = speed*(Fraction(query)-Fraction(snapshot.release_end_time_s))

    # The source plane is not computable at every query time and has priority
    # over the before-release exact-zero state.
    if x == 0.0:
        return PropagationState.UPWIND_OR_SOURCE_ZONE, "source_plane"
    if not envelope.release_started:
        reason = "no_released_mass;upwind" if x < 0.0 else "no_released_mass"
        return PropagationState.BEFORE_RELEASE, reason
    if x < 0.0:
        return PropagationState.UPWIND_OR_SOURCE_ZONE, "upwind"
    if x > leading:
        return PropagationState.FRONT_NOT_ARRIVED, "front_not_arrived"
    # Lower edge is open: equality means that the trailing edge has arrived.
    if envelope.release_stopped and x <= trailing:
        return PropagationState.PLUME_PASSED, "rear_passed"
    if envelope.release_stopped:
        return (
            PropagationState.RELEASE_STOPPED_BUT_PLUME_PRESENT,
            "finite_duration_plume_present",
        )
    return PropagationState.ACTIVE_PLUME, "within_active_propagation_region"


__all__ = [
    "classify_propagation_state",
    "defensive_snapshot",
    "propagation_envelope",
    "strict_finite_number",
    "validate_query_time",
]
