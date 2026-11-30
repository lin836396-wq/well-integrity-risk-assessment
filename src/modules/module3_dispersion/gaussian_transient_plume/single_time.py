"""Single-time route-E finite-duration transient plume evaluation."""
from __future__ import annotations

import math
from collections import Counter
from typing import Any

import numpy as np

from common.grid import deterministic_grid_axis
from contracts.gaussian_transient_plume_input import (
    GaussianTransientPlumeInputSnapshot,
    NEAR_SOURCE_DISTANCE_M,
    near_source_warning_for_point,
    validate_input,
)
from modules.module3_dispersion.kernel import (
    gaussian_mixture_concentration,
    sigma_y_z,
    transform_to_wind_coordinates,
)

from .propagation import (
    classify_propagation_state,
    defensive_snapshot,
    propagation_envelope,
    strict_finite_number,
    validate_query_time,
    exact_downwind,
)
from .results import (
    FieldEvaluation,
    PointEvaluation,
    PointsEvaluation,
    PropagationState,
    ReceptorEvaluation,
    ValueStatus,
    readonly_array,
    summarize_states,
)


_ACTIVE_STATES = frozenset({
    PropagationState.ACTIVE_PLUME,
    PropagationState.RELEASE_STOPPED_BUT_PLUME_PRESENT,
})


def _native_numeric_array(value: Any, name: str) -> np.ndarray:
    if type(value) not in (list, tuple, np.ndarray):
        raise TypeError(f"{name} must be a list, tuple, or numpy.ndarray")
    source = np.asarray(value, dtype=object)
    flat: list[float] = []
    for item in source.flat:
        flat.append(strict_finite_number(item, name))
    return np.asarray(flat, dtype=np.float64).reshape(source.shape)


def _validated_warnings(data: GaussianTransientPlumeInputSnapshot) -> tuple[str, ...]:
    report = validate_input(data)
    if report.errors:
        joined = "; ".join(f"{item.code}:{item.field}" for item in report.errors)
        raise ValueError(f"snapshot validation failed: {joined}")
    return tuple(sorted(item.code for item in report.warnings))


def evaluate_transient_plume_points(
    snapshot: GaussianTransientPlumeInputSnapshot,
    *,
    query_time_s: Any,
    global_x_m: Any,
    global_y_m: Any,
    evaluation_height_m: Any,
) -> PointsEvaluation:
    """Evaluate arbitrary points with one shared route-E physical calculation."""
    data = defensive_snapshot(snapshot)
    query = validate_query_time(data, query_time_s)
    warnings = _validated_warnings(data)
    x_global = _native_numeric_array(global_x_m, "global_x_m")
    y_global = _native_numeric_array(global_y_m, "global_y_m")
    if x_global.shape != y_global.shape:
        raise ValueError("global_x_m and global_y_m must have the same shape")

    if type(evaluation_height_m) in (int, float):
        z_value = strict_finite_number(evaluation_height_m, "evaluation_height_m")
        if z_value < 0.0:
            raise ValueError("evaluation_height_m must be non-negative")
        z = np.full(x_global.shape, z_value, dtype=np.float64)
    else:
        z = _native_numeric_array(evaluation_height_m, "evaluation_height_m")
        if z.shape != x_global.shape:
            raise ValueError("evaluation_height_m must be scalar or match point shape")
        if np.any(z < 0.0):
            raise ValueError("evaluation_height_m must be non-negative")

    x_downwind, y_crosswind, wind_speed = transform_to_wind_coordinates(
        x_global,
        y_global,
        source_x_m=data.source_x_m,
        source_y_m=data.source_y_m,
        wind_x_m_s=data.wind_x_m_s,
        wind_y_m_s=data.wind_y_m_s,
    )
    envelope = propagation_envelope(data, query)
    concentration = np.empty(x_global.shape, dtype=np.float64)
    states = np.empty(x_global.shape, dtype=object)
    reasons = np.empty(x_global.shape, dtype=object)
    near_source = (x_downwind > 0.0) & (x_downwind < NEAR_SOURCE_DISTANCE_M)
    flags = np.empty(x_global.shape, dtype=object)
    value_status = np.empty(x_global.shape, dtype=object)
    sigma_y = np.full(x_global.shape, np.nan, dtype=np.float64)
    sigma_z = np.full(x_global.shape, np.nan, dtype=np.float64)

    active_indices: list[tuple[int, ...]] = []
    for index in np.ndindex(x_global.shape):
        state, reason = classify_propagation_state(
            downwind_x_m=float(x_downwind[index]), envelope=envelope,
            snapshot=data, global_x_m=float(x_global[index]), global_y_m=float(y_global[index]),
        )
        states[index] = state
        reasons[index] = reason
        flags[index] = ("near_source_warning",) if bool(near_source[index]) else ()
        if state in _ACTIVE_STATES:
            active_indices.append(index)
        elif reason == "source_plane":
            concentration[index] = math.nan
            value_status[index] = ValueStatus.NOT_COMPUTABLE
        else:
            concentration[index] = 0.0
            value_status[index] = ValueStatus.EXACT_ZERO

    if active_indices:
        selector = tuple(np.asarray([idx[axis] for idx in active_indices], dtype=int)
                         for axis in range(x_global.ndim))
        active_x = x_downwind[selector]
        sy, sz = sigma_y_z(active_x, data.surface_category, data.stability_class)
        values = gaussian_mixture_concentration(
            release_rate_kg_s=data.release_rate_kg_s,
            wind_speed_m_s=wind_speed,
            sigma_y_m=sy,
            sigma_z_m=sz,
            y_crosswind_m=y_crosswind[selector],
            eval_height_m=z[selector],
            effective_source_height_m=data.source_height_m,
        )
        for offset, index in enumerate(active_indices):
            current = float(values[offset])
            current_sy = float(sy[offset])
            current_sz = float(sz[offset])
            if (
                not math.isfinite(current)
                or current < 0.0
                or not math.isfinite(current_sy)
                or not math.isfinite(current_sz)
                or current_sy <= 0.0
                or current_sz <= 0.0
            ):
                concentration[index] = math.nan
                states[index] = PropagationState.NUMERICAL_ERROR
                reasons[index] = "non_finite_or_invalid_formula_result"
                value_status[index] = ValueStatus.CALCULATION_FAILED
                continue
            concentration[index] = current
            sigma_y[index] = current_sy
            sigma_z[index] = current_sz
            value_status[index] = (
                ValueStatus.NATURAL_UNDERFLOW if current == 0.0 else ValueStatus.COMPUTED
            )

    # Display diagnostics rounded once from the same binary rational semantics
    # as the classifier, not a cancellation-prone subtraction of rounded x/U.
    from fractions import Fraction
    diagnostic_x = np.empty(x_global.shape, dtype=np.float64)
    retarded = np.empty(x_global.shape, dtype=np.float64)
    for index in np.ndindex(x_global.shape):
        exact_x = exact_downwind(data, float(x_global[index]), float(y_global[index]))
        diagnostic_x[index] = float(exact_x)
        retarded[index] = float(Fraction(query)-exact_x/Fraction(math.hypot(data.wind_x_m_s,data.wind_y_m_s)))
        if not math.isfinite(diagnostic_x[index]) or not math.isfinite(retarded[index]):
            raise ArithmeticError("non-finite propagation diagnostic")
    return PointsEvaluation(
        envelope=envelope,
        evaluation_height_m=readonly_array(z, dtype=np.float64),
        global_x_m=readonly_array(x_global, dtype=np.float64),
        global_y_m=readonly_array(y_global, dtype=np.float64),
        downwind_x_m=readonly_array(diagnostic_x, dtype=np.float64),
        crosswind_y_m=readonly_array(y_crosswind, dtype=np.float64),
        retarded_release_time_s=readonly_array(retarded, dtype=np.float64),
        mixture_kg_m3=readonly_array(concentration, dtype=np.float64),
        propagation_state=readonly_array(states, dtype=object),
        status_reason=readonly_array(reasons, dtype=object),
        near_source_warning=readonly_array(near_source, dtype=bool),
        applicability_flags=readonly_array(flags, dtype=object),
        value_status=readonly_array(value_status, dtype=object),
        sigma_y_m=readonly_array(sigma_y, dtype=np.float64),
        sigma_z_m=readonly_array(sigma_z, dtype=np.float64),
        model_version=data.model_version,
        input_schema_version=data.input_schema_version,
        warning_codes=warnings,
        confirmed_warning_codes=data.confirmed_warning_codes,
    )


def evaluate_transient_plume_point(
    snapshot: GaussianTransientPlumeInputSnapshot,
    *,
    query_time_s: Any,
    global_x_m: Any,
    global_y_m: Any,
    evaluation_height_m: Any,
) -> PointEvaluation:
    x = strict_finite_number(global_x_m, "global_x_m")
    y = strict_finite_number(global_y_m, "global_y_m")
    z = strict_finite_number(evaluation_height_m, "evaluation_height_m")
    result = evaluate_transient_plume_points(
        snapshot,
        query_time_s=query_time_s,
        global_x_m=[x],
        global_y_m=[y],
        evaluation_height_m=z,
    )
    warning = near_source_warning_for_point(snapshot, x, y)
    return PointEvaluation(
        query_time_s=result.envelope.query_time_s,
        global_x_m=x,
        global_y_m=y,
        evaluation_height_m=z,
        downwind_x_m=float(result.downwind_x_m[0]),
        crosswind_y_m=float(result.crosswind_y_m[0]),
        retarded_release_time_s=float(result.retarded_release_time_s[0]),
        mixture_kg_m3=float(result.mixture_kg_m3[0]),
        propagation_state=result.propagation_state[0],
        status_reason=result.status_reason[0],
        near_source_warning=bool(result.near_source_warning[0]),
        applicability_flags=result.applicability_flags[0],
        value_status=result.value_status[0],
        sigma_y_m=(None if math.isnan(result.sigma_y_m[0]) else float(result.sigma_y_m[0])),
        sigma_z_m=(None if math.isnan(result.sigma_z_m[0]) else float(result.sigma_z_m[0])),
        model_version=result.model_version,
        input_schema_version=result.input_schema_version,
        warning_codes=result.warning_codes + (() if warning is None else (warning.code,)),
        confirmed_warning_codes=result.confirmed_warning_codes,
    )


def evaluate_transient_plume_field(
    snapshot: GaussianTransientPlumeInputSnapshot,
    *,
    query_time_s: Any,
    evaluation_height_m: Any,
) -> FieldEvaluation:
    data = defensive_snapshot(snapshot)
    z = strict_finite_number(evaluation_height_m, "evaluation_height_m")
    if z < 0.0:
        raise ValueError("evaluation_height_m must be non-negative")
    x_axis = deterministic_grid_axis(
        data.domain_x_min_m, data.domain_x_max_m, data.grid_dx_m
    ).to_float64()
    y_axis = deterministic_grid_axis(
        data.domain_y_min_m, data.domain_y_max_m, data.grid_dy_m
    ).to_float64()
    x_global, y_global = np.meshgrid(x_axis, y_axis, indexing="xy")
    points = evaluate_transient_plume_points(
        data,
        query_time_s=query_time_s,
        global_x_m=x_global,
        global_y_m=y_global,
        evaluation_height_m=z,
    )
    state_counts = summarize_states(points.propagation_state, envelope=points.envelope)["state_counts"]
    exact_zero_count = sum(
        item is ValueStatus.EXACT_ZERO for item in points.value_status.flat
    )
    natural_underflow_count = sum(
        item is ValueStatus.NATURAL_UNDERFLOW for item in points.value_status.flat
    )
    return FieldEvaluation(
        envelope=points.envelope,
        evaluation_height_m=z,
        global_x_m=points.global_x_m,
        global_y_m=points.global_y_m,
        downwind_x_m=points.downwind_x_m,
        crosswind_y_m=points.crosswind_y_m,
        mixture_kg_m3=points.mixture_kg_m3,
        propagation_state=points.propagation_state,
        status_reason=points.status_reason,
        near_source_warning=points.near_source_warning,
        value_status=points.value_status,
        state_counts=state_counts,
        finite_value_count=int(np.count_nonzero(np.isfinite(points.mixture_kg_m3))),
        deterministic_zero_count=exact_zero_count,
        nan_count=int(np.count_nonzero(np.isnan(points.mixture_kg_m3))),
        natural_underflow_count=natural_underflow_count,
        model_version=points.model_version,
        input_schema_version=points.input_schema_version,
        warning_codes=points.warning_codes,
        confirmed_warning_codes=points.confirmed_warning_codes,
    )


def evaluate_transient_receptors_at_time(
    snapshot: GaussianTransientPlumeInputSnapshot,
    *,
    query_time_s: Any,
) -> tuple[ReceptorEvaluation, ...]:
    data = defensive_snapshot(snapshot)
    query = validate_query_time(data, query_time_s)
    return tuple(
        ReceptorEvaluation(
            receptor_id=receptor.receptor_id,
            receptor_name=receptor.receptor_name,
            result=evaluate_transient_plume_point(
                data,
                query_time_s=query,
                global_x_m=receptor.global_x_m,
                global_y_m=receptor.global_y_m,
                evaluation_height_m=receptor.evaluation_height_m,
            ),
        )
        for receptor in data.fixed_receptors
    )


__all__ = [
    "evaluate_transient_plume_field",
    "evaluate_transient_plume_point",
    "evaluate_transient_plume_points",
    "evaluate_transient_receptors_at_time",
]
