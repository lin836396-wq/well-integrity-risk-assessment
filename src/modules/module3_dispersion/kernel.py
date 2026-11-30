from __future__ import annotations

import math
from datetime import datetime
from uuid import uuid4

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pydantic import ValidationError

from common.grid import deterministic_grid_axis
from common.issues import SnapshotContractError, issues_from_pydantic
from contracts.m3_input import LOW_WIND_THRESHOLD_M_S, M3InputSnapshot
from .results import DispersionResult, WarningMessage


MODEL_VERSION = "gaussian_briggs_v1.1"
IDEAL_GAS_CONSTANT_J_MOL_K = 8.314462618
NEAR_SOURCE_DISTANCE_M = 100.0


def sigma_y_z(
    x_downwind_m: ArrayLike,
    surface_category: str,
    stability_class: str,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Return the exact V1.1 Briggs sigma-y and sigma-z formula values."""
    x = np.asarray(x_downwind_m, dtype=np.float64)
    if np.any(x <= 0.0):
        raise ValueError("sigma_y_z requires strictly positive downwind distance")

    if surface_category == "open_country":
        if stability_class == "A":
            sigma_y = 0.22 * x * np.power(1.0 + 0.0001 * x, -0.5)
            sigma_z = 0.20 * x
        elif stability_class == "B":
            sigma_y = 0.16 * x * np.power(1.0 + 0.0001 * x, -0.5)
            sigma_z = 0.12 * x
        elif stability_class == "C":
            sigma_y = 0.11 * x * np.power(1.0 + 0.0001 * x, -0.5)
            sigma_z = 0.08 * x * np.power(1.0 + 0.0002 * x, -0.5)
        elif stability_class == "D":
            sigma_y = 0.08 * x * np.power(1.0 + 0.0001 * x, -0.5)
            sigma_z = 0.06 * x * np.power(1.0 + 0.0015 * x, -0.5)
        elif stability_class == "E":
            sigma_y = 0.06 * x * np.power(1.0 + 0.0001 * x, -0.5)
            sigma_z = 0.03 * x * np.power(1.0 + 0.0003 * x, -1.0)
        elif stability_class == "F":
            sigma_y = 0.04 * x * np.power(1.0 + 0.0001 * x, -0.5)
            sigma_z = 0.016 * x * np.power(1.0 + 0.0003 * x, -1.0)
        else:
            raise ValueError(f"unsupported stability class: {stability_class}")
    elif surface_category == "urban":
        if stability_class in {"A", "B"}:
            sigma_y = 0.32 * x * np.power(1.0 + 0.0004 * x, -0.5)
            sigma_z = 0.24 * x * np.power(1.0 + 0.001 * x, 0.5)
        elif stability_class == "C":
            sigma_y = 0.22 * x * np.power(1.0 + 0.0004 * x, -0.5)
            sigma_z = 0.20 * x
        elif stability_class == "D":
            sigma_y = 0.16 * x * np.power(1.0 + 0.0004 * x, -0.5)
            sigma_z = 0.14 * x * np.power(1.0 + 0.0003 * x, -0.5)
        elif stability_class in {"E", "F"}:
            sigma_y = 0.11 * x * np.power(1.0 + 0.0004 * x, -0.5)
            sigma_z = 0.08 * x * np.power(1.0 + 0.0015 * x, -0.5)
        else:
            raise ValueError(f"unsupported stability class: {stability_class}")
    else:
        raise ValueError(f"unsupported surface category: {surface_category}")

    return np.asarray(sigma_y, dtype=np.float64), np.asarray(sigma_z, dtype=np.float64)


def transform_to_wind_coordinates(
    x_global_m: ArrayLike,
    y_global_m: ArrayLike,
    *,
    source_x_m: float,
    source_y_m: float,
    wind_x_m_s: float,
    wind_y_m_s: float,
) -> tuple[NDArray[np.float64], NDArray[np.float64], float]:
    x_global = np.asarray(x_global_m, dtype=np.float64)
    y_global = np.asarray(y_global_m, dtype=np.float64)
    wind_speed = math.hypot(wind_x_m_s, wind_y_m_s)
    if wind_speed == 0.0:
        raise ValueError("wind speed must be non-zero")
    delta_x = x_global - source_x_m
    delta_y = y_global - source_y_m
    x_downwind = (wind_x_m_s * delta_x + wind_y_m_s * delta_y) / wind_speed
    y_crosswind = (-wind_y_m_s * delta_x + wind_x_m_s * delta_y) / wind_speed
    return x_downwind, y_crosswind, wind_speed


def gaussian_mixture_concentration(
    *,
    release_rate_kg_s: float,
    wind_speed_m_s: float,
    sigma_y_m: ArrayLike,
    sigma_z_m: ArrayLike,
    y_crosswind_m: ArrayLike,
    eval_height_m: float,
    effective_source_height_m: float,
) -> NDArray[np.float64]:
    sigma_y = np.asarray(sigma_y_m, dtype=np.float64)
    sigma_z = np.asarray(sigma_z_m, dtype=np.float64)
    y_crosswind = np.asarray(y_crosswind_m, dtype=np.float64)
    crosswind_term = np.exp(-(y_crosswind**2) / (2.0 * sigma_y**2))
    reflected_vertical_term = np.exp(
        -((eval_height_m - effective_source_height_m) ** 2) / (2.0 * sigma_z**2)
    ) + np.exp(
        -((eval_height_m + effective_source_height_m) ** 2) / (2.0 * sigma_z**2)
    )
    return (
        release_rate_kg_s
        / (2.0 * math.pi * wind_speed_m_s * sigma_y * sigma_z)
        * crosswind_term
        * reflected_vertical_term
    )


def _defensive_snapshot_copy(snapshot: M3InputSnapshot) -> M3InputSnapshot:
    if not isinstance(snapshot, M3InputSnapshot):
        raise TypeError("run_dispersion accepts exactly one M3InputSnapshot")
    try:
        return M3InputSnapshot.model_validate(snapshot.model_dump(mode="json"))
    except ValidationError as exc:
        raise SnapshotContractError(issues_from_pydantic(exc)) from exc


def _emit_progress(progress_callback, completed: int, total: int, message: str) -> None:
    """Report completed real solver steps without allowing UI code to alter a run."""
    if progress_callback is None:
        return
    try:
        progress_callback({
            "completed": completed,
            "total": total,
            "unit": "计算步骤",
            "message": message,
        })
    except Exception:
        pass


def run_dispersion(snapshot: M3InputSnapshot, *, progress_callback=None) -> DispersionResult:
    """Run Module 3 using exactly one complete, defensively validated snapshot."""
    started_at = datetime.now().astimezone()
    data = _defensive_snapshot_copy(snapshot)
    _emit_progress(progress_callback, 1, 7, "已校验稳态计算输入")
    x_axis_spec = deterministic_grid_axis(
        data.domain_x_min_m, data.domain_x_max_m, data.grid_dx_m
    )
    y_axis_spec = deterministic_grid_axis(
        data.domain_y_min_m, data.domain_y_max_m, data.grid_dy_m
    )
    nx, ny = x_axis_spec.count, y_axis_spec.count
    x_axis = x_axis_spec.to_float64()
    y_axis = y_axis_spec.to_float64()
    x_global, y_global = np.meshgrid(x_axis, y_axis, indexing="xy")
    _emit_progress(progress_callback, 2, 7, f"已生成 {ny}×{nx} 计算网格")
    x_downwind, y_crosswind, wind_speed = transform_to_wind_coordinates(
        x_global,
        y_global,
        source_x_m=data.source_x_m,
        source_y_m=data.source_y_m,
        wind_x_m_s=data.wind_x_m_s,
        wind_y_m_s=data.wind_y_m_s,
    )
    _emit_progress(progress_callback, 3, 7, "已完成风向坐标转换")

    downwind_mask = x_downwind > 0.0
    mixture = np.zeros((ny, nx), dtype=np.float64)
    if np.any(downwind_mask):
        sigma_y, sigma_z = sigma_y_z(
            x_downwind[downwind_mask], data.surface_category, data.stability_class
        )
        if (
            np.any(~np.isfinite(sigma_y))
            or np.any(~np.isfinite(sigma_z))
            or np.any(sigma_y <= 0.0)
            or np.any(sigma_z <= 0.0)
        ):
            raise ArithmeticError("calculation_error: non-positive or non-finite dispersion parameter")
        mixture[downwind_mask] = gaussian_mixture_concentration(
            release_rate_kg_s=data.release_rate_kg_s,
            wind_speed_m_s=wind_speed,
            sigma_y_m=sigma_y,
            sigma_z_m=sigma_z,
            y_crosswind_m=y_crosswind[downwind_mask],
            eval_height_m=data.eval_height_m,
            effective_source_height_m=data.source_height_m,
        )
    _emit_progress(progress_callback, 4, 7, "已完成稳态浓度场计算")

    mole_fractions = np.asarray([item.mole_fraction for item in data.components], dtype=np.float64)
    molar_masses = np.asarray([item.molar_mass_kg_mol for item in data.components], dtype=np.float64)
    mixture_molar_mass = float(np.sum(mole_fractions * molar_masses))
    mass_fractions = mole_fractions * molar_masses / mixture_molar_mass
    component_kg_m3 = mass_fractions[:, np.newaxis, np.newaxis] * mixture[np.newaxis, :, :]
    component_mg_m3 = component_kg_m3 * 1.0e6
    ppmv_factors = (
        IDEAL_GAS_CONSTANT_J_MOL_K
        * data.ambient_temperature_k
        / data.ambient_pressure_pa
        * 1.0e6
        / molar_masses
    )
    component_ppmv = component_kg_m3 * ppmv_factors[:, np.newaxis, np.newaxis]
    _emit_progress(progress_callback, 5, 7, "已完成各组分浓度换算")

    applicability = np.full((ny, nx), "valid", dtype="<U24")
    applicability[~downwind_mask] = "no_downwind"
    near_source_mask = downwind_mask & (x_downwind < NEAR_SOURCE_DISTANCE_M)
    applicability[near_source_mask] = "near_source_warning"

    warnings: list[WarningMessage] = []
    if np.any(near_source_mask):
        warnings.append(
            WarningMessage(
                code="near_source_warning",
                message="One or more downwind points are within 100 m of the source.",
                scope="point",
            )
        )
    if wind_speed < LOW_WIND_THRESHOLD_M_S:
        low_wind_mask = downwind_mask & ~near_source_mask
        applicability[low_wind_mask] = "low_wind_warning"
        warnings.append(
            WarningMessage(
                code="low_wind_warning",
                message="Wind speed is below the V1.1 trial warning threshold of 0.5 m/s.",
                scope="run",
            )
        )

    total_volume_ratio = np.sum(component_ppmv, axis=0) / 1.0e6
    physical_limit_mask = downwind_mask & (total_volume_ratio > 1.0)
    if np.any(physical_limit_mask):
        applicability[physical_limit_mask] = "physical_limit_warning"
        warnings.append(
            WarningMessage(
                code="physical_limit_warning",
                message="Calculated total ideal-gas volume ratio exceeds one at one or more points.",
                scope="point",
            )
        )
    _emit_progress(progress_callback, 6, 7, "已完成适用性与警告检查")

    max_index = tuple(int(value) for value in np.unravel_index(np.argmax(mixture), mixture.shape))
    max_i, max_j = max_index
    component_maxima = {
        component.component_id: float(np.max(component_kg_m3[index]))
        for index, component in enumerate(data.components)
    }
    summary: dict[str, object] = {
        "nx": nx,
        "ny": ny,
        "matrix_shape": [ny, nx],
        "grid_points": nx * ny,
        "wind_speed_m_s": wind_speed,
        "mixture_molar_mass_kg_mol": mixture_molar_mass,
        "component_mass_fractions": {
            component.component_id: float(mass_fractions[index])
            for index, component in enumerate(data.components)
        },
        "maximum_mixture_concentration_kg_m3": float(mixture[max_i, max_j]),
        "maximum_location": {
            "grid_i": max_i,
            "grid_j": max_j,
            "x_global_m": float(x_global[max_i, max_j]),
            "y_global_m": float(y_global[max_i, max_j]),
        },
        "component_maximum_concentration_kg_m3": component_maxima,
        "warning_codes": [item.code for item in warnings],
    }
    _emit_progress(progress_callback, 7, 7, "已组装稳态计算结果")
    finished_at = datetime.now().astimezone()
    return DispersionResult(
        run_id=f"RUN-{uuid4().hex.upper()}",
        snapshot_id=data.snapshot_id,
        scenario_id=data.scenario_id,
        input_schema_version=data.input_schema_version,
        model_version=MODEL_VERSION,
        run_status="succeeded",
        started_at=started_at.isoformat(),
        finished_at=finished_at.isoformat(),
        component_ids=tuple(item.component_id for item in data.components),
        x_global_m=x_global,
        y_global_m=y_global,
        x_downwind_m=x_downwind,
        y_crosswind_m=y_crosswind,
        mixture_concentration_kg_m3=mixture,
        component_concentration_kg_m3=component_kg_m3,
        component_concentration_mg_m3=component_mg_m3,
        component_concentration_ppmv=component_ppmv,
        applicability_flag=applicability,
        warnings=tuple(warnings),
        result_summary=summary,
    )
