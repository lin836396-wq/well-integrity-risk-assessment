"""Optional steady-Gaussian to Module-4 VCE linkage.

Responsibilities are deliberately separated:
* Module 3 evaluates steady dispersion concentration.
* This adapter identifies flammable volume on inherited M3 XY cells.
* Module 4 receives the resulting Vs through its existing direct-input VCE path.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pydantic import ValidationError

from common.grid import deterministic_grid_axis
from contracts.m3_input import M3InputSnapshot
from modules.module3_dispersion.kernel import (
    MODEL_VERSION as STEADY_GAUSSIAN_MODEL_VERSION,
    gaussian_mixture_concentration,
    run_dispersion,
    sigma_y_z,
    transform_to_wind_coordinates,
)
from modules.module3_dispersion.results import DispersionResult
from modules.module4_fire_explosion.contracts import OverpressureDamageThresholds, VceInputSnapshot
from modules.module4_fire_explosion.router import Module4RunResult, route_module4
from modules.module4_fire_explosion.vce import mass_concentration_to_volume_percent

from .flammable_volume import (
    M3VceLinkError,
    MixtureFlammabilityLimits,
    VerticalInterval,
    VerticalSearchConfig,
    calculate_ch4_h2s_mixture_limits,
    solve_vertical_flammable_intervals,
)


LINK_MODE = "module3_steady_gaussian"
LINK_VERSION = "m3_steady_gaussian_to_m4_vce_v1.0"
BOUNDARY_WARNING_CODE = "module3_domain_may_truncate_flammable_cloud"
SAMPLED_BOUNDARIES_CLEAR_SEMANTICS = (
    "No Cvol >= LFL_mix was found at the sampled inherited Module-3 XY boundary nodes "
    "or boundary-segment midpoints. This status does not establish a complete "
    "flammable-cloud envelope in infinite space."
)
POSSIBLY_TRUNCATED_BOUNDARY_SEMANTICS = (
    "Cvol >= LFL_mix was found at one or more inherited Module-3 XY boundary "
    "samples, so the sampled calculation domain may truncate the flammable cloud."
)


def _strict_finite(value: object, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise M3VceLinkError("input_type_error", field_name, "A finite number is required.")
    result = float(value)
    if not math.isfinite(result):
        raise M3VceLinkError("non_finite_input", field_name, "A finite number is required.")
    return result


@dataclass(frozen=True, slots=True)
class M3VceLinkOptions:
    explosion_source_id: str
    explosion_source_x_m: float
    explosion_source_y_m: float
    explosion_source_z_m: float
    r0: int
    overpressure_thresholds: OverpressureDamageThresholds = field(
        default_factory=OverpressureDamageThresholds
    )
    vertical_search: VerticalSearchConfig = field(default_factory=VerticalSearchConfig)
    include_cell_details: bool = False

    def __post_init__(self) -> None:
        if type(self.explosion_source_id) is not str or not self.explosion_source_id.strip():
            raise M3VceLinkError("input_type_error", "explosion_source_id", "A non-empty string is required.")
        for name in ("explosion_source_x_m", "explosion_source_y_m", "explosion_source_z_m"):
            value = _strict_finite(getattr(self, name), name)
            if name == "explosion_source_z_m" and value < 0.0:
                raise M3VceLinkError("range_error", name, "Explosion source height cannot be negative.")
        if isinstance(self.r0, bool) or not isinstance(self.r0, int) or not 1 <= self.r0 <= 10:
            raise M3VceLinkError("r0_invalid", "r0", "R0 must be an integer from 1 to 10.")
        if type(self.overpressure_thresholds) is not OverpressureDamageThresholds:
            raise M3VceLinkError("input_contract_error", "overpressure_thresholds", "OverpressureDamageThresholds is required.")
        if type(self.vertical_search) is not VerticalSearchConfig:
            raise M3VceLinkError("input_contract_error", "vertical_search", "VerticalSearchConfig is required.")
        if type(self.include_cell_details) is not bool:
            raise M3VceLinkError("input_type_error", "include_cell_details", "A strict boolean is required.")


@dataclass(frozen=True, slots=True)
class LinkWarning:
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class FlammableCellDetail:
    cell_i: int
    cell_j: int
    center_x_m: float
    center_y_m: float
    area_m2: float
    intervals: tuple[VerticalInterval, ...]
    total_flammable_thickness_m: float
    flammable_volume_m3: float
    searched_upper_m: float


@dataclass(frozen=True, slots=True)
class BoundaryHit:
    role: Literal["downstream", "left", "right"]
    global_edge: Literal["x_min", "x_max", "y_min", "y_max"]
    x_global_m: float
    y_global_m: float
    x_downwind_m: float
    y_crosswind_m: float
    intervals: tuple[VerticalInterval, ...]


@dataclass(frozen=True, slots=True)
class M3VceLinkSummary:
    link_mode: Literal["module3_steady_gaussian"]
    link_version: str
    source_module: Literal["module3"]
    source_model: Literal["gaussian_briggs_v1.1"]
    source_run_id: str
    source_snapshot_id: str
    source_scenario_id: str
    source_input_schema_version: str
    source_model_version: str
    x_domain_m: tuple[float, float]
    y_domain_m: tuple[float, float]
    x_cell_count: int
    y_cell_count: int
    total_cell_count: int
    integrated_x_bounds_m: tuple[float, float]
    integrated_y_bounds_m: tuple[float, float]
    lfl_vol_percent: float
    ufl_vol_percent: float
    flammability_dataset_version: str
    flammability_method: str
    flammability_status: str
    flammability_limit_source: str
    total_flammable_volume_m3: float
    boundary_completeness_status: Literal["complete_at_sampled_boundaries", "possibly_truncated"]
    boundary_status_semantics: str
    boundary_hit_count: int
    spatial_connectivity_assessment: Literal["not_performed_total_volume_only"]


@dataclass(frozen=True, slots=True)
class M3VceLinkResult:
    summary: M3VceLinkSummary
    warnings: tuple[LinkWarning, ...]
    boundary_hits: tuple[BoundaryHit, ...]
    cell_details: tuple[FlammableCellDetail, ...]
    downstream_vce_result: Module4RunResult


def _validated_snapshot(snapshot: M3InputSnapshot) -> M3InputSnapshot:
    if type(snapshot) is not M3InputSnapshot:
        raise M3VceLinkError(
            "input_contract_mismatch",
            "module3_snapshot",
            "The linkage accepts exactly M3InputSnapshot (steady Gaussian) input.",
        )
    try:
        return M3InputSnapshot.model_validate(snapshot.model_dump(mode="python"))
    except ValidationError as exc:
        raise M3VceLinkError("input_contract_error", "module3_snapshot", str(exc)) from exc


def _validated_module3_result(
    result: DispersionResult | None,
    snapshot: M3InputSnapshot,
) -> DispersionResult:
    if result is None:
        return run_dispersion(snapshot)
    if type(result) is not DispersionResult:
        raise M3VceLinkError("input_contract_mismatch", "module3_result", "DispersionResult is required.")
    expected = (
        result.snapshot_id == snapshot.snapshot_id
        and result.scenario_id == snapshot.scenario_id
        and result.input_schema_version == snapshot.input_schema_version
        and result.model_version == STEADY_GAUSSIAN_MODEL_VERSION
    )
    if not expected:
        raise M3VceLinkError("traceability_mismatch", "module3_result", "Result traceability does not match the steady snapshot.")
    x_axis = deterministic_grid_axis(snapshot.domain_x_min_m, snapshot.domain_x_max_m, snapshot.grid_dx_m).to_float64()
    y_axis = deterministic_grid_axis(snapshot.domain_y_min_m, snapshot.domain_y_max_m, snapshot.grid_dy_m).to_float64()
    if result.x_global_m.shape != (y_axis.size, x_axis.size):
        raise M3VceLinkError("result_shape_mismatch", "module3_result", "Result grid shape does not match the snapshot.")
    if not (
        np.array_equal(result.x_global_m[0, :], x_axis)
        and np.array_equal(result.y_global_m[:, 0], y_axis)
    ):
        raise M3VceLinkError("result_grid_mismatch", "module3_result", "Result coordinates do not match the snapshot grid.")
    return result


def mixture_molar_mass_kg_mol(snapshot: M3InputSnapshot) -> float:
    value = math.fsum(
        component.mole_fraction * component.molar_mass_kg_mol
        for component in snapshot.components
    )
    if not math.isfinite(value) or value <= 0.0:
        raise M3VceLinkError("calculation_error", "mixture_molar_mass", "Mixture molar mass is invalid.")
    return value


def evaluate_steady_mixture_kg_m3(
    snapshot: M3InputSnapshot,
    x_global_m: ArrayLike,
    y_global_m: ArrayLike,
    z_m: ArrayLike,
) -> NDArray[np.float64]:
    """Evaluate the frozen steady-Gaussian kernel at arbitrary 3-D points."""

    data = _validated_snapshot(snapshot)
    return _evaluate_validated_steady_mixture_kg_m3(data, x_global_m, y_global_m, z_m)


def _evaluate_validated_steady_mixture_kg_m3(
    data: M3InputSnapshot,
    x_global_m: ArrayLike,
    y_global_m: ArrayLike,
    z_m: ArrayLike,
) -> NDArray[np.float64]:
    """Internal hot path; caller has already made a defensive snapshot copy."""

    x = np.asarray(x_global_m)
    y = np.asarray(y_global_m)
    z = np.asarray(z_m)
    if x.dtype.kind not in "iuf" or y.dtype.kind not in "iuf" or z.dtype.kind not in "iuf":
        raise M3VceLinkError("input_type_error", "query_coordinates", "Numeric coordinates are required.")
    x, y, z = np.broadcast_arrays(x.astype(np.float64), y.astype(np.float64), z.astype(np.float64))
    if np.any(~np.isfinite(x)) or np.any(~np.isfinite(y)) or np.any(~np.isfinite(z)):
        raise M3VceLinkError("non_finite_input", "query_coordinates", "Coordinates must be finite.")
    if np.any(z < 0.0):
        raise M3VceLinkError("range_error", "z_m", "Evaluation height cannot be negative.")
    downwind, crosswind, wind_speed = transform_to_wind_coordinates(
        x,
        y,
        source_x_m=data.source_x_m,
        source_y_m=data.source_y_m,
        wind_x_m_s=data.wind_x_m_s,
        wind_y_m_s=data.wind_y_m_s,
    )
    values = np.zeros(x.shape, dtype=np.float64)
    mask = downwind > 0.0
    if np.any(mask):
        sigma_y, sigma_z = sigma_y_z(downwind[mask], data.surface_category, data.stability_class)
        values[mask] = gaussian_mixture_concentration(
            release_rate_kg_s=data.release_rate_kg_s,
            wind_speed_m_s=wind_speed,
            sigma_y_m=sigma_y,
            sigma_z_m=sigma_z,
            y_crosswind_m=crosswind[mask],
            eval_height_m=z[mask],
            effective_source_height_m=data.source_height_m,
        )
    if np.any(~np.isfinite(values)) or np.any(values < 0.0):
        raise M3VceLinkError("non_finite_calculation", "mixture_concentration", "M3 query returned invalid concentration.")
    return values


def _cell_interval_result(
    snapshot: M3InputSnapshot,
    x_m: float,
    y_m: float,
    limits: MixtureFlammabilityLimits,
    molar_mass: float,
    config: VerticalSearchConfig,
):
    downwind, _, _ = transform_to_wind_coordinates(
        np.asarray([x_m]),
        np.asarray([y_m]),
        source_x_m=snapshot.source_x_m,
        source_y_m=snapshot.source_y_m,
        wind_x_m_s=snapshot.wind_x_m_s,
        wind_y_m_s=snapshot.wind_y_m_s,
    )
    if downwind[0] <= 0.0:
        return None
    _, sigma_z = sigma_y_z(
        np.asarray([downwind[0]]), snapshot.surface_category, snapshot.stability_class
    )

    def concentration_vol_percent(z_m: float) -> float:
        mass = float(_evaluate_validated_steady_mixture_kg_m3(snapshot, x_m, y_m, z_m))
        return mass_concentration_to_volume_percent(
            mass,
            snapshot.ambient_temperature_k,
            molar_mass,
            snapshot.ambient_pressure_pa,
        )

    return solve_vertical_flammable_intervals(
        concentration_vol_percent,
        lfl_vol_percent=limits.lfl_vol_percent,
        ufl_vol_percent=limits.ufl_vol_percent,
        effective_source_height_m=snapshot.source_height_m,
        sigma_z_m=float(sigma_z[0]),
        config=config,
    )


def _edge_roles(snapshot: M3InputSnapshot) -> dict[str, tuple[str, ...]]:
    speed = snapshot.wind_speed_m_s
    along = (snapshot.wind_x_m_s / speed, snapshot.wind_y_m_s / speed)
    cross = (-snapshot.wind_y_m_s / speed, snapshot.wind_x_m_s / speed)
    normals = {
        "x_min": (-1.0, 0.0),
        "x_max": (1.0, 0.0),
        "y_min": (0.0, -1.0),
        "y_max": (0.0, 1.0),
    }
    along_scores = {edge: nx * along[0] + ny * along[1] for edge, (nx, ny) in normals.items()}
    cross_scores = {edge: nx * cross[0] + ny * cross[1] for edge, (nx, ny) in normals.items()}
    best_down = max(along_scores.values())
    best_left = max(cross_scores.values())
    best_right = min(cross_scores.values())
    return {
        "downstream": tuple(edge for edge, score in along_scores.items() if score == best_down),
        "left": tuple(edge for edge, score in cross_scores.items() if score == best_left),
        "right": tuple(edge for edge, score in cross_scores.items() if score == best_right),
    }


def _edge_points(edge: str, x_axis: NDArray[np.float64], y_axis: NDArray[np.float64]):
    if edge in {"x_min", "x_max"}:
        fixed = float(x_axis[0] if edge == "x_min" else x_axis[-1])
        varying = sorted({*(float(v) for v in y_axis), *(float((a + b) / 2.0) for a, b in zip(y_axis, y_axis[1:]))})
        return tuple((fixed, value) for value in varying)
    fixed = float(y_axis[0] if edge == "y_min" else y_axis[-1])
    varying = sorted({*(float(v) for v in x_axis), *(float((a + b) / 2.0) for a, b in zip(x_axis, x_axis[1:]))})
    return tuple((value, fixed) for value in varying)


def _boundary_hits(
    snapshot: M3InputSnapshot,
    x_axis: NDArray[np.float64],
    y_axis: NDArray[np.float64],
    limits: MixtureFlammabilityLimits,
    molar_mass: float,
    config: VerticalSearchConfig,
) -> tuple[BoundaryHit, ...]:
    hits: list[BoundaryHit] = []
    roles = _edge_roles(snapshot)
    seen: set[tuple[str, str, float, float]] = set()
    for role, edges in roles.items():
        for edge in edges:
            for x_m, y_m in _edge_points(edge, x_axis, y_axis):
                key = (role, edge, x_m, y_m)
                if key in seen:
                    continue
                seen.add(key)
                result = _cell_interval_result(snapshot, x_m, y_m, limits, molar_mass, config)
                if result is None or not result.intervals:
                    continue
                downwind, crosswind, _ = transform_to_wind_coordinates(
                    np.asarray([x_m]), np.asarray([y_m]),
                    source_x_m=snapshot.source_x_m, source_y_m=snapshot.source_y_m,
                    wind_x_m_s=snapshot.wind_x_m_s, wind_y_m_s=snapshot.wind_y_m_s,
                )
                hits.append(BoundaryHit(
                    role=role,
                    global_edge=edge,
                    x_global_m=x_m,
                    y_global_m=y_m,
                    x_downwind_m=float(downwind[0]),
                    y_crosswind_m=float(crosswind[0]),
                    intervals=result.intervals,
                ))
    return tuple(hits)


def run_steady_gaussian_vce_link(
    snapshot: M3InputSnapshot,
    options: M3VceLinkOptions,
    *,
    module3_result: DispersionResult | None = None,
) -> M3VceLinkResult:
    """Calculate inherited-grid flammable volume and route it to Module 4 VCE."""

    if type(options) is not M3VceLinkOptions:
        raise M3VceLinkError("input_contract_mismatch", "options", "M3VceLinkOptions is required.")
    data = _validated_snapshot(snapshot)
    steady_result = _validated_module3_result(module3_result, data)
    limits = calculate_ch4_h2s_mixture_limits(data.components)
    molar_mass = mixture_molar_mass_kg_mol(data)
    x_axis = deterministic_grid_axis(data.domain_x_min_m, data.domain_x_max_m, data.grid_dx_m).to_float64()
    y_axis = deterministic_grid_axis(data.domain_y_min_m, data.domain_y_max_m, data.grid_dy_m).to_float64()

    details: list[FlammableCellDetail] = []
    volumes: list[float] = []
    for cell_i, (y0, y1) in enumerate(zip(y_axis, y_axis[1:])):
        center_y = float((y0 + y1) / 2.0)
        height = float(y1 - y0)
        for cell_j, (x0, x1) in enumerate(zip(x_axis, x_axis[1:])):
            center_x = float((x0 + x1) / 2.0)
            area = float(x1 - x0) * height
            if not math.isfinite(area) or area <= 0.0:
                raise M3VceLinkError("grid_area_error", "module3_grid", "Cell area must be finite and positive.")
            interval_result = _cell_interval_result(
                data, center_x, center_y, limits, molar_mass, options.vertical_search
            )
            intervals = () if interval_result is None else interval_result.intervals
            thickness = math.fsum(item.thickness_m for item in intervals)
            volume = area * thickness
            if not math.isfinite(volume) or volume < 0.0:
                raise M3VceLinkError("non_finite_calculation", "flammable_volume", "Cell volume was invalid.")
            volumes.append(volume)
            if options.include_cell_details:
                details.append(FlammableCellDetail(
                    cell_i=cell_i,
                    cell_j=cell_j,
                    center_x_m=center_x,
                    center_y_m=center_y,
                    area_m2=area,
                    intervals=intervals,
                    total_flammable_thickness_m=thickness,
                    flammable_volume_m3=volume,
                    searched_upper_m=0.0 if interval_result is None else interval_result.searched_upper_m,
                ))
    total_volume = math.fsum(volumes)
    if not math.isfinite(total_volume) or total_volume <= 0.0:
        raise M3VceLinkError(
            "no_flammable_volume",
            "module3_domain",
            "No positive CH4/H2S flammable volume was identified on inherited M3 cells.",
        )

    boundary_hits = _boundary_hits(
        data, x_axis, y_axis, limits, molar_mass, options.vertical_search
    )
    warnings: list[LinkWarning] = []
    if boundary_hits:
        warnings.append(LinkWarning(
            code=BOUNDARY_WARNING_CODE,
            message=(
                "One or more sampled downstream/side boundary columns still contain "
                "concentrations at or above the mixed LFL; Vs may be truncated by the M3 domain."
            ),
        ))

    vce_input = VceInputSnapshot(
        scenario_id=data.scenario_id,
        explosion_source_id=options.explosion_source_id.strip(),
        source_x_m=options.explosion_source_x_m,
        source_y_m=options.explosion_source_y_m,
        source_z_m=options.explosion_source_z_m,
        vs_method="direct_input",
        r0=options.r0,
        ambient_pressure_pa_a=data.ambient_pressure_pa,
        direct_vs_m3=total_volume,
        overpressure_thresholds=options.overpressure_thresholds,
    )
    downstream = route_module4("vce", vce_input)
    boundary_status = "possibly_truncated" if boundary_hits else "complete_at_sampled_boundaries"
    summary = M3VceLinkSummary(
        link_mode=LINK_MODE,
        link_version=LINK_VERSION,
        source_module="module3",
        source_model=STEADY_GAUSSIAN_MODEL_VERSION,
        source_run_id=steady_result.run_id,
        source_snapshot_id=data.snapshot_id,
        source_scenario_id=data.scenario_id,
        source_input_schema_version=data.input_schema_version,
        source_model_version=steady_result.model_version,
        x_domain_m=(data.domain_x_min_m, data.domain_x_max_m),
        y_domain_m=(data.domain_y_min_m, data.domain_y_max_m),
        x_cell_count=x_axis.size - 1,
        y_cell_count=y_axis.size - 1,
        total_cell_count=(x_axis.size - 1) * (y_axis.size - 1),
        integrated_x_bounds_m=(float(x_axis[0]), float(x_axis[-1])),
        integrated_y_bounds_m=(float(y_axis[0]), float(y_axis[-1])),
        lfl_vol_percent=limits.lfl_vol_percent,
        ufl_vol_percent=limits.ufl_vol_percent,
        flammability_dataset_version=limits.dataset_version,
        flammability_method=limits.method,
        flammability_status=limits.status,
        flammability_limit_source=limits.source_summary,
        total_flammable_volume_m3=total_volume,
        boundary_completeness_status=boundary_status,
        boundary_status_semantics=(
            POSSIBLY_TRUNCATED_BOUNDARY_SEMANTICS
            if boundary_status == "possibly_truncated"
            else SAMPLED_BOUNDARIES_CLEAR_SEMANTICS
        ),
        boundary_hit_count=len(boundary_hits),
        spatial_connectivity_assessment="not_performed_total_volume_only",
    )
    return M3VceLinkResult(
        summary=summary,
        warnings=tuple(warnings),
        boundary_hits=boundary_hits,
        cell_details=tuple(details),
        downstream_vce_result=downstream,
    )


__all__ = [
    "BOUNDARY_WARNING_CODE",
    "LINK_MODE",
    "LINK_VERSION",
    "POSSIBLY_TRUNCATED_BOUNDARY_SEMANTICS",
    "SAMPLED_BOUNDARIES_CLEAR_SEMANTICS",
    "BoundaryHit",
    "FlammableCellDetail",
    "LinkWarning",
    "M3VceLinkOptions",
    "M3VceLinkResult",
    "M3VceLinkSummary",
    "evaluate_steady_mixture_kg_m3",
    "mixture_molar_mass_kg_mol",
    "run_steady_gaussian_vce_link",
]
