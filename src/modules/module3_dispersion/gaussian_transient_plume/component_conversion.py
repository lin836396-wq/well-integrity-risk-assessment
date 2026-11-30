"""Algebraic mixture-to-component conversion for transient plume results."""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from contracts.gaussian_transient_plume_input import (
    GAS_CONSTANT_J_MOL_K,
    GaussianTransientPlumeInputSnapshot,
)

from .dynamic_results import (
    ClosureMetric,
    ComponentConcentration,
    ConcentrationValues,
    ConvertedConcentrations,
    readonly_array,
    NumericalResultError,
)
from .propagation import defensive_snapshot
from .results import ValueStatus


def _validated_mixture(
    mixture_kg_m3: Any,
    value_status: Any,
) -> tuple[np.ndarray, np.ndarray]:
    raw_values = np.asarray(mixture_kg_m3, dtype=object)
    strict_values: list[float] = []
    for item in raw_values.flat:
        if type(item) in (bool, str) or not (
            type(item) in (int, float) or isinstance(item, (np.integer, np.floating))
        ):
            raise TypeError("mixture concentration values must be strict real numbers")
        strict_values.append(float(item))
    values = np.asarray(strict_values, dtype=np.float64).reshape(raw_values.shape)
    statuses = np.asarray(value_status, dtype=object)
    if values.shape != statuses.shape:
        raise ValueError("mixture_kg_m3 and value_status must have identical shapes")
    if any(type(item) is not ValueStatus for item in statuses.flat):
        raise TypeError("value_status values must be ValueStatus members")
    if np.any(np.isinf(values)) or np.any(values[np.isfinite(values)] < 0.0):
        raise ValueError("mixture concentration must be non-negative and not infinite")
    nan_mask = np.isnan(values)
    allowed_nan = np.fromiter(
        (
            item in (ValueStatus.NOT_COMPUTABLE, ValueStatus.CALCULATION_FAILED)
            for item in statuses.flat
        ),
        dtype=bool,
        count=statuses.size,
    ).reshape(statuses.shape)
    if np.any(nan_mask != allowed_nan):
        raise ValueError("NaN mask must exactly match non-computable/failed V32 status")
    return values, statuses


def _maximum_error_location(
    error: np.ndarray,
    finite: np.ndarray,
    global_x_m: np.ndarray | None,
    global_y_m: np.ndarray | None,
) -> tuple[float, float | None, float | None]:
    if not np.any(finite):
        return 0.0, None, None
    maximum = float(np.max(error[finite]))
    if global_x_m is None or global_y_m is None:
        return maximum, None, None
    if global_x_m.shape != error.shape or global_y_m.shape != error.shape:
        raise ValueError("coordinate arrays must match concentration shape")
    candidates = np.argwhere(finite & (error == maximum))
    index = min(
        (tuple(int(item) for item in row) for row in candidates),
        key=lambda idx: (float(global_x_m[idx]), float(global_y_m[idx])),
    )
    return maximum, float(global_x_m[index]), float(global_y_m[index])


def _closure_metric(
    name: str,
    actual: np.ndarray,
    expected: np.ndarray,
    *,
    value_status: np.ndarray,
    output_time_s: float | None,
    evaluation_height_m: float | None,
    global_x_m: np.ndarray | None,
    global_y_m: np.ndarray | None,
) -> ClosureMetric:
    permitted_nan = np.asarray([v is ValueStatus.NOT_COMPUTABLE for v in value_status.flat]).reshape(value_status.shape)
    if (np.any(np.isinf(actual)) or np.any(np.isinf(expected))
            or np.any(np.isnan(actual) != permitted_nan) or np.any(np.isnan(expected) != permitted_nan)):
        raise NumericalResultError(name, "闭合量非有限", time=output_time_s, height=evaluation_height_m)
    finite = np.isfinite(actual) & np.isfinite(expected)
    absolute = np.full(actual.shape, np.nan, dtype=np.float64)
    absolute[finite] = np.abs(actual[finite] - expected[finite])
    maximum, x, y = _maximum_error_location(
        np.nan_to_num(absolute, nan=0.0), finite, global_x_m, global_y_m
    )
    nonzero = finite & (expected != 0.0)
    if np.any(nonzero):
        relative = np.abs(actual[nonzero] - expected[nonzero]) / np.abs(expected[nonzero])
        maximum_relative = float(np.max(relative))
        if not math.isfinite(maximum_relative):
            raise NumericalResultError(name, "闭合误差非有限", time=output_time_s, height=evaluation_height_m)
    else:
        maximum_relative = 0.0
    exact_zero = sum(
        item is ValueStatus.EXACT_ZERO for item in value_status.flat
    )
    return ClosureMetric(
        name=name,
        max_absolute_error=maximum,
        max_relative_error=maximum_relative,
        valid_value_count=int(np.count_nonzero(finite)),
        nan_count=int(np.count_nonzero(np.isnan(actual))),
        deterministic_zero_count=exact_zero,
        max_error_time_s=output_time_s if x is not None else None,
        max_error_height_m=evaluation_height_m if x is not None else None,
        max_error_global_x_m=x,
        max_error_global_y_m=y,
    )


def convert_mixture_concentrations(
    snapshot: GaussianTransientPlumeInputSnapshot,
    *,
    mixture_kg_m3: Any,
    value_status: Any,
    output_time_s: float | None = None,
    evaluation_height_m: float | None = None,
    global_x_m: Any | None = None,
    global_y_m: Any | None = None,
) -> ConvertedConcentrations:
    """Convert one V32 concentration array without changing its status semantics."""
    data = defensive_snapshot(snapshot)
    raw = np.asarray(mixture_kg_m3, dtype=object)
    def failure(field, message, species="mixture", index=0):
        def coord(a):
            return None if a is None else float(np.asarray(a).flat[index])
        return NumericalResultError(field, message, time=output_time_s,
            height=evaluation_height_m, species=species,
            x=coord(global_x_m), y=coord(global_y_m))
    statuses_raw = np.asarray(value_status, dtype=object)
    for index, status in enumerate(statuses_raw.flat):
        if status is ValueStatus.CALCULATION_FAILED:
            raise failure("mixture_kg_m3", "浓度内核报告数值失败", index=index)
    try:
        mixture, statuses = _validated_mixture(mixture_kg_m3, value_status)
    except ValueError as exc:
        raise failure("mixture_kg_m3", str(exc)) from exc
    x_coordinates = None if global_x_m is None else np.asarray(global_x_m, dtype=np.float64)
    y_coordinates = None if global_y_m is None else np.asarray(global_y_m, dtype=np.float64)
    if (x_coordinates is None) != (y_coordinates is None):
        raise ValueError("global_x_m and global_y_m must be supplied together")
    if np.any(np.isnan(mixture)):
        if x_coordinates is None:
            raise failure("mixture_kg_m3", "NaN必须具有可复核的源平面坐标")
        for index in np.flatnonzero(np.isnan(mixture)):
            from fractions import Fraction as F
            dot = (F(data.wind_x_m_s)*(F(float(x_coordinates.flat[index]))-F(data.source_x_m))
                   + F(data.wind_y_m_s)*(F(float(y_coordinates.flat[index]))-F(data.source_y_m)))
            if dot != 0:
                raise failure("mixture_kg_m3", "源平面外NaN", index=int(index))

    def calculate(field, operation, species="mixture"):
        try:
            with np.errstate(over="raise", divide="raise", invalid="raise", under="ignore"):
                result = operation()
        except (FloatingPointError, OverflowError) as exc:
            # Recover the offending position only for error localization; never
            # return this diagnostic recomputation as a valid result.
            with np.errstate(all="ignore"):
                invalid = (~np.isfinite(operation())) & np.isfinite(mixture)
            index = int(np.flatnonzero(invalid)[0]) if np.any(invalid) else 0
            raise failure(field, str(exc), species, index) from exc
        bad = (np.isinf(result) | (np.isnan(result) & np.isfinite(mixture))
               | (np.isfinite(result) & (result < 0)))
        if np.any(bad):
            raise failure(field, "换算派生值非法", species, int(np.flatnonzero(bad)[0]))
        return result

    components = tuple(sorted(data.components, key=lambda item: item.component_id))
    mixture_molar_mass = math.fsum(
        item.mole_fraction * item.molar_mass_kg_mol for item in components
    )
    if not math.isfinite(mixture_molar_mass) or mixture_molar_mass <= 0.0:
        raise ValueError("mixture molar mass must be finite and positive")

    mixture_mg = calculate("mg_m3", lambda: mixture * 1.0e6)
    mixture_ppmv = calculate("ppmv", lambda: (
        mixture
        / mixture_molar_mass
        * GAS_CONSTANT_J_MOL_K
        * data.ambient_temperature_k
        / data.ambient_pressure_pa
        * 1.0e6
    ))
    converted_components: list[ComponentConcentration] = []
    component_kg_arrays: list[np.ndarray] = []
    component_ppmv_mass_arrays: list[np.ndarray] = []
    component_ppmv_direct_arrays: list[np.ndarray] = []
    for component in components:
        mass_fraction = (
            component.mole_fraction * component.molar_mass_kg_mol / mixture_molar_mass
        )
        kg = calculate("kg_m3", lambda: mixture * mass_fraction, component.component_id)
        mg = calculate("mg_m3", lambda: kg * 1.0e6, component.component_id)
        ppmv_mass = calculate("ppmv", lambda: (
            kg
            / component.molar_mass_kg_mol
            * GAS_CONSTANT_J_MOL_K
            * data.ambient_temperature_k
            / data.ambient_pressure_pa
            * 1.0e6
        ), component.component_id)
        ppmv_direct = calculate("ppmv_direct", lambda: mixture_ppmv * component.mole_fraction, component.component_id)
        converted_components.append(ComponentConcentration(
            component_id=component.component_id,
            component_name=component.component_name,
            mole_fraction=component.mole_fraction,
            mass_fraction=mass_fraction,
            molar_mass_kg_mol=component.molar_mass_kg_mol,
            concentration=ConcentrationValues(
                kg_m3=readonly_array(kg, dtype=np.float64),
                mg_m3=readonly_array(mg, dtype=np.float64),
                ppmv=readonly_array(ppmv_mass, dtype=np.float64),
            ),
        ))
        component_kg_arrays.append(kg)
        component_ppmv_mass_arrays.append(ppmv_mass)
        component_ppmv_direct_arrays.append(ppmv_direct)

    mass_sum = np.sum(np.stack(component_kg_arrays, axis=0), axis=0)
    ppmv_mass_stack = np.stack(component_ppmv_mass_arrays, axis=0)
    ppmv_direct_stack = np.stack(component_ppmv_direct_arrays, axis=0)
    ppmv_mass_sum = np.sum(ppmv_mass_stack, axis=0)
    ppmv_direct_sum = np.sum(ppmv_direct_stack, axis=0)
    mass_closure = _closure_metric(
        "component_mass_sum_vs_mixture",
        mass_sum,
        mixture,
        value_status=statuses,
        output_time_s=output_time_s,
        evaluation_height_m=evaluation_height_m,
        global_x_m=x_coordinates,
        global_y_m=y_coordinates,
    )
    path_closure = _closure_metric(
        "component_ppmv_mass_path_vs_direct_path",
        ppmv_mass_stack,
        ppmv_direct_stack,
        value_status=np.broadcast_to(statuses, ppmv_mass_stack.shape),
        output_time_s=output_time_s,
        evaluation_height_m=evaluation_height_m,
        global_x_m=(None if x_coordinates is None else np.broadcast_to(
            x_coordinates, ppmv_mass_stack.shape
        )),
        global_y_m=(None if y_coordinates is None else np.broadcast_to(
            y_coordinates, ppmv_mass_stack.shape
        )),
    )
    ppmv_sum_closure = _closure_metric(
        "component_ppmv_sum_vs_mixture_ppmv",
        ppmv_mass_sum,
        mixture_ppmv,
        value_status=statuses,
        output_time_s=output_time_s,
        evaluation_height_m=evaluation_height_m,
        global_x_m=x_coordinates,
        global_y_m=y_coordinates,
    )
    return ConvertedConcentrations(
        mixture_molar_mass_kg_mol=mixture_molar_mass,
        mixture=ConcentrationValues(
            kg_m3=readonly_array(mixture, dtype=np.float64),
            mg_m3=readonly_array(mixture_mg, dtype=np.float64),
            ppmv=readonly_array(mixture_ppmv, dtype=np.float64),
        ),
        components=tuple(converted_components),
        mass_closure=mass_closure,
        ppmv_path_closure=path_closure,
        ppmv_component_sum_closure=ppmv_sum_closure,
    )


__all__ = ["convert_mixture_concentrations"]
