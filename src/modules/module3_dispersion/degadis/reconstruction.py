"""Diagnostic-only model-consistent 2D reconstruction for DEGADIS 12260.

This module is deliberately separate from the native executable adapter and
from the frozen Gaussian branch.  It samples the non-jet DWNPNT profile from
DEG4S.FOR lines 599-653 and never changes the native one-dimensional result.
"""

from __future__ import annotations

import bisect
import math
import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR
from typing import Any, Iterable, Sequence

import numpy as np


RECONSTRUCTION_VERSION = "degadis_diagnostic_2d_dwnpnt_v0.1"

NO_DOWNWIND = "no_downwind"
SOURCE_AREA = "source_area"
RECONSTRUCTED = "reconstructed"
BELOW_OUTPUT_THRESHOLD = "below_output_threshold"
UNSOLVED_GAP = "unsolved_gap"
BEYOND_LAST_STATION = "beyond_last_station"
INVALID_PROFILE = "invalid_profile"
UNKNOWN = "unknown"


@dataclass(frozen=True)
class ProfileStation:
    distance_m: float
    centerline_mole_fraction: float
    centerline_mass_concentration_kg_m3: float
    mixture_density_kg_m3: float
    gamma: float
    temperature_k: float
    core_half_width_m: float
    sz_m: float
    sy_m: float


@dataclass(frozen=True)
class ReconstructionProfile:
    stations: tuple[ProfileStation, ...]
    alpha1: float
    source_radius_m: float
    ambient_air_density_kg_m3: float
    humidity_kg_water_per_kg_dry_air: float
    gas_molecular_weight_kg_kmol: float
    solver_stop_mole_fraction: float
    source_water_per_contaminant_mass: float = 0.0
    dry_air_molecular_weight_kg_kmol: float = 28.96
    water_molecular_weight_kg_kmol: float = 18.02
    reconstruction_version: str = RECONSTRUCTION_VERSION

    def __post_init__(self) -> None:
        if not self.stations:
            raise ValueError("At least one profile station is required.")
        distances = [item.distance_m for item in self.stations]
        if not all(math.isfinite(value) for value in distances):
            raise ValueError("Profile station distances must be finite.")
        if any(right <= left for left, right in zip(distances, distances[1:])):
            raise ValueError("Profile station distances must be strictly increasing.")


@dataclass(frozen=True)
class InterpolatedProfile:
    left_index: int
    right_index: int
    fraction: float
    centerline_mole_fraction: float
    centerline_mass_concentration_kg_m3: float
    mixture_density_kg_m3: float
    gamma: float
    temperature_k: float
    core_half_width_m: float
    sz_m: float
    sy_m: float


@dataclass(frozen=True)
class ReconstructedPoint:
    concentration_kg_m3: float
    status: str
    downwind_m: float
    crosswind_m: float
    local_mole_fraction: float | None = None
    profile: InterpolatedProfile | None = None
    ln_concentration_kg_m3: float | None = None


@dataclass(frozen=True)
class GridReconstruction:
    x_coordinates_m: np.ndarray
    y_coordinates_m: np.ndarray
    concentration_kg_m3: np.ndarray
    status: np.ndarray
    downwind_m: np.ndarray
    crosswind_m: np.ndarray
    evaluation_height_m: float
    source_x_m: float
    source_y_m: float
    wind_speed_x_m_s: float
    wind_speed_y_m_s: float
    reconstruction_version: str = RECONSTRUCTION_VERSION


def diagnostic_axis(minimum: float, maximum: float, step: float) -> np.ndarray:
    """Generate an inclusive diagnostic sampling axis using decimal semantics."""

    lo, hi, spacing = Decimal(str(minimum)), Decimal(str(maximum)), Decimal(str(step))
    if not all(item.is_finite() for item in (lo, hi, spacing)):
        raise ValueError("Diagnostic axis values must be finite.")
    if spacing <= 0 or hi < lo:
        raise ValueError("Diagnostic axis requires step > 0 and maximum >= minimum.")
    count = int(((hi - lo) / spacing).to_integral_value(rounding=ROUND_FLOOR)) + 1
    return np.asarray([float(lo + index * spacing) for index in range(count)], dtype=float)


def global_to_downwind_crosswind(
    x_global_m: float,
    y_global_m: float,
    *,
    source_x_m: float,
    source_y_m: float,
    wind_speed_x_m_s: float,
    wind_speed_y_m_s: float,
) -> tuple[float, float]:
    values = (
        x_global_m,
        y_global_m,
        source_x_m,
        source_y_m,
        wind_speed_x_m_s,
        wind_speed_y_m_s,
    )
    if not all(math.isfinite(value) for value in values):
        return math.nan, math.nan
    speed = math.hypot(wind_speed_x_m_s, wind_speed_y_m_s)
    if speed <= 0.0:
        return math.nan, math.nan
    ex, ey = wind_speed_x_m_s / speed, wind_speed_y_m_s / speed
    dx, dy = x_global_m - source_x_m, y_global_m - source_y_m
    return dx * ex + dy * ey, -dx * ey + dy * ex


def _lerp(left: float, right: float, fraction: float) -> float:
    return left + fraction * (right - left)


def interpolate_profile(profile: ReconstructionProfile, downwind_m: float) -> InterpolatedProfile | None:
    distances = [item.distance_m for item in profile.stations]
    if downwind_m < distances[0] or downwind_m > distances[-1]:
        return None
    right = bisect.bisect_left(distances, downwind_m)
    if right < len(distances) and distances[right] == downwind_m:
        left = right
        fraction = 0.0
    else:
        left = right - 1
        fraction = (downwind_m - distances[left]) / (distances[right] - distances[left])
    a, b = profile.stations[left], profile.stations[right]

    def value(name: str) -> float:
        return getattr(a, name) if left == right else _lerp(getattr(a, name), getattr(b, name), fraction)

    return InterpolatedProfile(
        left_index=left,
        right_index=right,
        fraction=fraction,
        centerline_mole_fraction=value("centerline_mole_fraction"),
        centerline_mass_concentration_kg_m3=value("centerline_mass_concentration_kg_m3"),
        mixture_density_kg_m3=value("mixture_density_kg_m3"),
        gamma=value("gamma"),
        temperature_k=value("temperature_k"),
        core_half_width_m=value("core_half_width_m"),
        sz_m=value("sz_m"),
        sy_m=value("sy_m"),
    )


def _profile_is_valid(profile: ReconstructionProfile, values: InterpolatedProfile, y_abs: float) -> bool:
    numbers = (
        profile.alpha1,
        profile.ambient_air_density_kg_m3,
        profile.humidity_kg_water_per_kg_dry_air,
        profile.gas_molecular_weight_kg_kmol,
        profile.dry_air_molecular_weight_kg_kmol,
        profile.water_molecular_weight_kg_kmol,
        values.centerline_mole_fraction,
        values.centerline_mass_concentration_kg_m3,
        values.mixture_density_kg_m3,
        values.gamma,
        values.temperature_k,
        values.core_half_width_m,
        values.sz_m,
        values.sy_m,
    )
    if not all(math.isfinite(value) for value in numbers):
        return False
    if profile.alpha1 <= 0.0 or profile.ambient_air_density_kg_m3 <= 0.0:
        return False
    if profile.gas_molecular_weight_kg_kmol <= 0.0 or profile.dry_air_molecular_weight_kg_kmol <= 0.0 or profile.water_molecular_weight_kg_kmol <= 0.0:
        return False
    if (
        values.centerline_mole_fraction < 0.0
        or values.centerline_mass_concentration_kg_m3 < 0.0
        or values.mixture_density_kg_m3 <= 0.0
        or values.temperature_k <= 0.0
        or values.core_half_width_m < 0.0
        or values.sz_m <= 0.0
        or values.sy_m < 0.0
    ):
        return False
    if values.sy_m == 0.0 and y_abs > values.core_half_width_m:
        return False
    return True


def _local_mole_fraction(profile: ReconstructionProfile, mass_concentration: float, gamma: float) -> float | None:
    density = profile.ambient_air_density_kg_m3 + gamma * mass_concentration
    if not math.isfinite(density) or density <= 0.0:
        return None
    wc = mass_concentration / density
    wa = (1.0 - (1.0 + profile.source_water_per_contaminant_mass) * wc) / (
        1.0 + profile.humidity_kg_water_per_kg_dry_air
    )
    ww = 1.0 - wc - wa
    if min(wc, wa, ww) < -1.0e-12:
        return None
    reciprocal_mw = (
        wc / profile.gas_molecular_weight_kg_kmol
        + wa / profile.dry_air_molecular_weight_kg_kmol
        + ww / profile.water_molecular_weight_kg_kmol
    )
    if reciprocal_mw <= 0.0 or not math.isfinite(reciprocal_mw):
        return None
    mixture_mw = 1.0 / reciprocal_mw
    value = mixture_mw / profile.gas_molecular_weight_kg_kmol * wc
    return value if math.isfinite(value) and value >= 0.0 else None


def reconstruct_point(
    profile: ReconstructionProfile,
    downwind_m: float,
    crosswind_m: float,
    evaluation_height_m: float,
) -> ReconstructedPoint:
    if not all(math.isfinite(value) for value in (downwind_m, crosswind_m, evaluation_height_m)):
        return ReconstructedPoint(math.nan, UNKNOWN, downwind_m, crosswind_m)
    radial_distance = math.hypot(downwind_m, crosswind_m)
    if radial_distance < profile.source_radius_m:
        return ReconstructedPoint(math.nan, SOURCE_AREA, downwind_m, crosswind_m)
    if downwind_m <= 0.0:
        return ReconstructedPoint(math.nan, NO_DOWNWIND, downwind_m, crosswind_m)
    if evaluation_height_m < 0.0:
        return ReconstructedPoint(math.nan, UNKNOWN, downwind_m, crosswind_m)
    first, last = profile.stations[0].distance_m, profile.stations[-1].distance_m
    if downwind_m < first:
        return ReconstructedPoint(math.nan, UNSOLVED_GAP, downwind_m, crosswind_m)
    if downwind_m > last:
        return ReconstructedPoint(math.nan, BEYOND_LAST_STATION, downwind_m, crosswind_m)
    values = interpolate_profile(profile, downwind_m)
    y_abs = abs(crosswind_m)
    if values is None or not _profile_is_valid(profile, values, y_abs):
        return ReconstructedPoint(math.nan, INVALID_PROFILE, downwind_m, crosswind_m, profile=values)
    vertical = (evaluation_height_m / values.sz_m) ** profile.alpha1
    horizontal = 0.0
    if y_abs > values.core_half_width_m:
        horizontal = ((y_abs - values.core_half_width_m) / values.sy_m) ** 2
    argument = vertical + horizontal
    decay = math.exp(-argument)
    concentration = values.centerline_mass_concentration_kg_m3 * decay
    if values.centerline_mass_concentration_kg_m3 > 0.0 and concentration == 0.0:
        # Retain the continuous mass profile even where its binary64 value
        # underflows. DEG4S/DWNPNT reports zero mole fraction for arg >= 80.
        log_c = math.log(values.centerline_mass_concentration_kg_m3) - argument
        if not math.isfinite(log_c):
            return ReconstructedPoint(math.nan, UNKNOWN, downwind_m, crosswind_m, profile=values)
        concentration = math.exp(log_c)
        if concentration == 0.0:
            return ReconstructedPoint(math.nan, BELOW_OUTPUT_THRESHOLD, downwind_m, crosswind_m,
                                      profile=values, ln_concentration_kg_m3=log_c)
    local_mole_fraction = _local_mole_fraction(profile, concentration, values.gamma)
    if local_mole_fraction is None:
        return ReconstructedPoint(math.nan, INVALID_PROFILE, downwind_m, crosswind_m, profile=values)
    status = (
        BELOW_OUTPUT_THRESHOLD
        if local_mole_fraction < profile.solver_stop_mole_fraction
        else RECONSTRUCTED
    )
    return ReconstructedPoint(
        concentration,
        status,
        downwind_m,
        crosswind_m,
        local_mole_fraction,
        values,
    )


def reconstruct_grid(
    profile: ReconstructionProfile,
    x_coordinates_m: Sequence[float],
    y_coordinates_m: Sequence[float],
    *,
    evaluation_height_m: float,
    source_x_m: float,
    source_y_m: float,
    wind_speed_x_m_s: float,
    wind_speed_y_m_s: float,
) -> GridReconstruction:
    xs = np.asarray(x_coordinates_m, dtype=float)
    ys = np.asarray(y_coordinates_m, dtype=float)
    if xs.ndim != 1 or ys.ndim != 1 or xs.size == 0 or ys.size == 0:
        raise ValueError("Grid coordinates must be non-empty one-dimensional arrays.")
    if np.any(np.diff(xs) <= 0.0) or np.any(np.diff(ys) <= 0.0):
        raise ValueError("Grid coordinates must be strictly increasing.")
    shape = (ys.size, xs.size)
    concentrations = np.full(shape, np.nan, dtype=float)
    states = np.full(shape, UNKNOWN, dtype=object)
    downwind = np.full(shape, np.nan, dtype=float)
    crosswind = np.full(shape, np.nan, dtype=float)
    for row, y_value in enumerate(ys):
        for column, x_value in enumerate(xs):
            x_d, y_c = global_to_downwind_crosswind(
                float(x_value),
                float(y_value),
                source_x_m=source_x_m,
                source_y_m=source_y_m,
                wind_speed_x_m_s=wind_speed_x_m_s,
                wind_speed_y_m_s=wind_speed_y_m_s,
            )
            result = reconstruct_point(profile, x_d, y_c, evaluation_height_m)
            concentrations[row, column] = result.concentration_kg_m3
            states[row, column] = result.status
            downwind[row, column] = x_d
            crosswind[row, column] = y_c
    return GridReconstruction(
        xs,
        ys,
        concentrations,
        states,
        downwind,
        crosswind,
        evaluation_height_m,
        source_x_m,
        source_y_m,
        wind_speed_x_m_s,
        wind_speed_y_m_s,
    )


def extract_alpha_from_tr2(lines: Iterable[str]) -> float:
    """Read the actual ALPHA written after the six logical flags in TR2."""

    material = list(lines)
    flags = re.compile(r"^\s*[TF](?:\s+[TF]){5}\s*$", re.IGNORECASE)
    number = re.compile(r"^\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?)\s*$")
    for index, line in enumerate(material[:-1]):
        if not flags.match(line):
            continue
        match = number.match(material[index + 1])
        if not match:
            raise ValueError("TR2 ALPHA record after logical flags is invalid.")
        alpha = float(match.group(1))
        if not math.isfinite(alpha) or alpha <= -1.0:
            raise ValueError("TR2 ALPHA must be finite and alpha+1 must be positive.")
        return alpha
    raise ValueError("TR2 ALPHA record was not found.")


def profile_from_v07_payload(payload: dict[str, Any], *, alpha: float, run_index: int = 0) -> ReconstructionProfile:
    run = payload["controlled_runs"][run_index]
    rows = run["execution"]["parsed_profile"]["rows"]
    stations = tuple(
        ProfileStation(
            distance_m=float(row["distance_m"]),
            centerline_mole_fraction=float(row["centerline_mole_fraction"]),
            centerline_mass_concentration_kg_m3=float(row["mass_concentration_kg_m3"]),
            mixture_density_kg_m3=float(row["mixture_density_kg_m3"]),
            gamma=float(row["gamma"]),
            temperature_k=float(row["temperature_k"]),
            core_half_width_m=float(row["core_half_width_m"]),
            sz_m=float(row["sz_m"]),
            sy_m=float(row["sy_m"]),
        )
        for row in rows
    )
    native = run["native_parameters"]
    properties = payload["preprocessing"]["properties"]
    return ReconstructionProfile(
        stations=stations,
        alpha1=alpha + 1.0,
        source_radius_m=float(payload["project_input"]["equivalent_source_radius_m"]),
        ambient_air_density_kg_m3=float(properties["native_humid_air_density_kg_m3"]),
        humidity_kg_water_per_kg_dry_air=float(native["humid_kg_water_per_kg_dry_air"]),
        gas_molecular_weight_kg_kmol=float(native["gas_molecular_weight_kg_kmol"]),
        solver_stop_mole_fraction=float(native["solver_stop_mole_fraction"]),
    )


__all__ = [
    "BELOW_OUTPUT_THRESHOLD",
    "BEYOND_LAST_STATION",
    "GridReconstruction",
    "INVALID_PROFILE",
    "NO_DOWNWIND",
    "ProfileStation",
    "RECONSTRUCTED",
    "RECONSTRUCTION_VERSION",
    "ReconstructedPoint",
    "ReconstructionProfile",
    "SOURCE_AREA",
    "UNKNOWN",
    "UNSOLVED_GAP",
    "diagnostic_axis",
    "extract_alpha_from_tr2",
    "global_to_downwind_crosswind",
    "interpolate_profile",
    "profile_from_v07_payload",
    "reconstruct_grid",
    "reconstruct_point",
]
