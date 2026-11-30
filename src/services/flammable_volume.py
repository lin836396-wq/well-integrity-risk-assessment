"""Flammability limits and vertical interval reconstruction for M3-to-VCE linkage.

This module contains no dispersion or VCE consequence physics.  It translates
the documented CH4/H2S mixture limits and locates threshold crossings supplied
by an external concentration evaluator.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Iterable

from contracts.m3_input import GasComponent, MOLE_FRACTION_TOLERANCE


FLAMMABILITY_LIMIT_DATASET_VERSION = "ch4_h2s_aiche_chef_v2_cdc_niosh_v1"
FLAMMABILITY_LIMIT_METHOD = "Le Chatelier reciprocal mixture estimate"

# Base values are volume percent in air.
# CH4: CDC/ATSDR, Landfill Gas Primer, Chapter 3, Table 3-1 (5--15 vol%).
# H2S: NIOSH Pocket Guide, Hydrogen sulfide (4--44 vol%).
# Mixture relation: AIChE CCPS CHEF Manual v2.0, p. 25, Estimation of
# Flammable Limits for Vapor Mixtures.  Both mixed limits are engineering
# estimates; they are not experimental limits for a specific sour-gas sample.
BASE_FLAMMABILITY_LIMITS_VOL_PERCENT: dict[str, tuple[float, float]] = {
    "CH4": (5.0, 15.0),
    "H2S": (4.0, 44.0),
}


class M3VceLinkError(ValueError):
    """Fail-closed linkage error with a stable machine-readable code."""

    def __init__(self, code: str, field: str, message: str) -> None:
        self.code = code
        self.field = field
        self.message = message
        super().__init__(f"{code}:{field}: {message}")

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "field": self.field, "message": self.message}


def _strict_finite(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise M3VceLinkError("input_type_error", field, "A finite number is required.")
    result = float(value)
    if not math.isfinite(result):
        raise M3VceLinkError("non_finite_input", field, "A finite number is required.")
    return result


@dataclass(frozen=True, slots=True)
class MixtureFlammabilityLimits:
    lfl_vol_percent: float
    ufl_vol_percent: float
    dataset_version: str = FLAMMABILITY_LIMIT_DATASET_VERSION
    method: str = FLAMMABILITY_LIMIT_METHOD
    status: str = "engineering_estimate"
    source_summary: str = (
        "CH4 5/15 vol%: CDC/ATSDR Landfill Gas Primer ch.3 table 3-1; "
        "H2S 4/44 vol%: NIOSH Pocket Guide; mixture estimate: AIChE CCPS "
        "CHEF Manual v2.0 p.25."
    )


@dataclass(frozen=True, slots=True)
class VerticalSearchConfig:
    """Centralized numerical controls; none is a concentration cutoff."""

    # Maximum coarse spacing.  The solver automatically reduces it to at most
    # sigma_z/8 so a narrow, near-source Gaussian profile is not skipped.
    coarse_step_m: float = 0.25
    initial_upper_m: float = 10.0
    upper_growth_factor: float = 2.0
    maximum_upper_m: float = 10_000.0
    root_absolute_tolerance_m: float = 1.0e-7
    maximum_root_iterations: int = 100

    def __post_init__(self) -> None:
        numeric = {
            "coarse_step_m": self.coarse_step_m,
            "initial_upper_m": self.initial_upper_m,
            "upper_growth_factor": self.upper_growth_factor,
            "maximum_upper_m": self.maximum_upper_m,
            "root_absolute_tolerance_m": self.root_absolute_tolerance_m,
        }
        checked = {name: _strict_finite(value, name) for name, value in numeric.items()}
        if checked["coarse_step_m"] <= 0.0:
            raise M3VceLinkError("range_error", "coarse_step_m", "Coarse step must be positive.")
        if checked["initial_upper_m"] <= 0.0:
            raise M3VceLinkError("range_error", "initial_upper_m", "Initial upper bound must be positive.")
        if checked["upper_growth_factor"] <= 1.0:
            raise M3VceLinkError("range_error", "upper_growth_factor", "Growth factor must exceed one.")
        if checked["maximum_upper_m"] <= checked["initial_upper_m"]:
            raise M3VceLinkError("range_error", "maximum_upper_m", "Maximum upper bound must exceed the initial bound.")
        if checked["root_absolute_tolerance_m"] <= 0.0:
            raise M3VceLinkError("range_error", "root_absolute_tolerance_m", "Root tolerance must be positive.")
        if isinstance(self.maximum_root_iterations, bool) or not isinstance(self.maximum_root_iterations, int):
            raise M3VceLinkError("input_type_error", "maximum_root_iterations", "An integer is required.")
        if self.maximum_root_iterations < 1:
            raise M3VceLinkError("range_error", "maximum_root_iterations", "At least one root iteration is required.")


@dataclass(frozen=True, slots=True)
class VerticalInterval:
    lower_m: float
    upper_m: float

    @property
    def thickness_m(self) -> float:
        return self.upper_m - self.lower_m


@dataclass(frozen=True, slots=True)
class VerticalIntervalResult:
    intervals: tuple[VerticalInterval, ...]
    searched_upper_m: float
    coarse_sample_count: int
    root_count: int

    @property
    def total_thickness_m(self) -> float:
        return math.fsum(interval.thickness_m for interval in self.intervals)


def calculate_ch4_h2s_mixture_limits(
    components: Iterable[GasComponent],
) -> MixtureFlammabilityLimits:
    """Calculate Le Chatelier mixed limits without normalizing bad input."""

    items = tuple(components)
    if any(type(item) is not GasComponent for item in items):
        raise M3VceLinkError("input_contract_error", "components", "GasComponent entries are required.")
    by_id = {item.component_id.upper(): item for item in items}
    if len(by_id) != len(items) or set(by_id) != {"CH4", "H2S"}:
        raise M3VceLinkError(
            "unsupported_composition",
            "components",
            "The V1.0 linkage accepts exactly one CH4 component and one H2S component.",
        )
    fraction_sum = math.fsum(item.mole_fraction for item in items)
    if abs(fraction_sum - 1.0) > MOLE_FRACTION_TOLERANCE:
        raise M3VceLinkError(
            "composition_error",
            "components[].mole_fraction",
            "CH4 and H2S mole fractions must sum to one within 1e-6; no normalization is performed.",
        )
    if any(item.mole_fraction < 0.0 or not math.isfinite(item.mole_fraction) for item in items):
        raise M3VceLinkError("composition_error", "components", "Mole fractions must be finite and non-negative.")

    lfl_denominator = math.fsum(
        item.mole_fraction / BASE_FLAMMABILITY_LIMITS_VOL_PERCENT[item.component_id.upper()][0]
        for item in items
    )
    ufl_denominator = math.fsum(
        item.mole_fraction / BASE_FLAMMABILITY_LIMITS_VOL_PERCENT[item.component_id.upper()][1]
        for item in items
    )
    if lfl_denominator <= 0.0 or ufl_denominator <= 0.0:
        raise M3VceLinkError("composition_error", "components", "Mixture limit denominators must be positive.")
    lfl = 1.0 / lfl_denominator
    ufl = 1.0 / ufl_denominator
    if not (math.isfinite(lfl) and math.isfinite(ufl) and 0.0 < lfl < ufl):
        raise M3VceLinkError("flammability_limits_invalid", "components", "Calculated mixture limits are invalid.")
    return MixtureFlammabilityLimits(lfl_vol_percent=lfl, ufl_vol_percent=ufl)


def _checked_value(function: Callable[[float], float], z_m: float) -> float:
    value = function(z_m)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise M3VceLinkError("non_finite_calculation", "vertical_profile", "Vertical concentration evaluation was non-finite.")
    if value < 0.0:
        raise M3VceLinkError("negative_concentration", "vertical_profile", "Vertical concentration cannot be negative.")
    return float(value)


def _checked_signed_value(function: Callable[[float], float], z_m: float) -> float:
    value = function(z_m)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise M3VceLinkError("non_finite_calculation", "vertical_profile", "Root function evaluation was non-finite.")
    return float(value)


def _bisect_root(
    function: Callable[[float], float],
    lower_m: float,
    upper_m: float,
    lower_value: float,
    upper_value: float,
    config: VerticalSearchConfig,
) -> float:
    if lower_value == 0.0:
        return lower_m
    if upper_value == 0.0:
        return upper_m
    if lower_value * upper_value > 0.0:
        raise M3VceLinkError("root_not_bracketed", "vertical_profile", "A threshold root was not bracketed.")
    lo, hi = lower_m, upper_m
    flo, fhi = lower_value, upper_value
    for _ in range(config.maximum_root_iterations):
        if hi - lo <= config.root_absolute_tolerance_m:
            return 0.5 * (lo + hi)
        mid = 0.5 * (lo + hi)
        fmid = _checked_signed_value(function, mid)
        if fmid == 0.0:
            return mid
        if flo * fmid < 0.0:
            hi, fhi = mid, fmid
        else:
            lo, flo = mid, fmid
    raise M3VceLinkError("root_solver_failed", "vertical_profile", "Bisection did not meet the configured tolerance.")


def _unique_sorted(values: Iterable[float], tolerance: float) -> list[float]:
    result: list[float] = []
    for value in sorted(values):
        if not result or abs(value - result[-1]) > tolerance:
            result.append(value)
    return result


def solve_vertical_flammable_intervals(
    concentration_vol_percent_at_z: Callable[[float], float],
    *,
    lfl_vol_percent: float,
    ufl_vol_percent: float,
    effective_source_height_m: float,
    sigma_z_m: float,
    config: VerticalSearchConfig = VerticalSearchConfig(),
) -> VerticalIntervalResult:
    """Locate every z>=0 interval satisfying inclusive LFL/UFL limits.

    Coarse samples only bracket roots.  Returned boundaries come from bounded
    bisection and therefore are not quantized to ``coarse_step_m``.
    """

    lfl = _strict_finite(lfl_vol_percent, "lfl_vol_percent")
    ufl = _strict_finite(ufl_vol_percent, "ufl_vol_percent")
    source_height = _strict_finite(effective_source_height_m, "effective_source_height_m")
    sigma_z = _strict_finite(sigma_z_m, "sigma_z_m")
    if not (0.0 < lfl < ufl):
        raise M3VceLinkError("flammability_limits_invalid", "flammability_limits", "Limits must satisfy 0 < LFL < UFL.")
    if source_height < 0.0 or sigma_z <= 0.0:
        raise M3VceLinkError("range_error", "vertical_profile", "Source height must be non-negative and sigma-z positive.")

    # Four sigma above the effective source is only the first search extent.
    # The actual stopping condition is a descending top below LFL; otherwise
    # the bound grows automatically until the configured numerical safety cap.
    upper = max(config.initial_upper_m, source_height + 4.0 * sigma_z)
    upper = min(upper, config.maximum_upper_m)
    z_values: list[float] = []
    c_values: list[float] = []
    while True:
        effective_step = min(config.coarse_step_m, sigma_z / 8.0)
        interval_count = int(math.ceil(upper / effective_step))
        z_values = [min(index * effective_step, upper) for index in range(interval_count + 1)]
        z_values[-1] = upper
        c_values = [_checked_value(concentration_vol_percent_at_z, z) for z in z_values]
        descending_at_top = len(c_values) >= 2 and c_values[-1] <= c_values[-2]
        if upper > source_height and c_values[-1] < lfl and descending_at_top:
            break
        if upper >= config.maximum_upper_m:
            raise M3VceLinkError(
                "vertical_search_limit_reached",
                "maximum_upper_m",
                "The Gaussian tail could not be confirmed below LFL before the safety upper bound.",
            )
        upper = min(upper * config.upper_growth_factor, config.maximum_upper_m)

    roots: list[float] = []
    for threshold in (lfl, ufl):
        shifted = [value - threshold for value in c_values]
        for index in range(len(z_values) - 1):
            z0, z1 = z_values[index], z_values[index + 1]
            f0, f1 = shifted[index], shifted[index + 1]
            if f0 == 0.0:
                roots.append(z0)
            if f0 * f1 < 0.0:
                roots.append(
                    _bisect_root(
                        lambda z, threshold=threshold: _checked_value(concentration_vol_percent_at_z, z) - threshold,
                        z0,
                        z1,
                        f0,
                        f1,
                        config,
                    )
                )
            if index == len(z_values) - 2 and f1 == 0.0:
                roots.append(z1)

    roots = _unique_sorted(roots, config.root_absolute_tolerance_m)
    boundaries = _unique_sorted((0.0, *roots, upper), config.root_absolute_tolerance_m)
    intervals: list[VerticalInterval] = []
    for lower, upper_boundary in zip(boundaries, boundaries[1:]):
        if upper_boundary <= lower:
            continue
        midpoint = 0.5 * (lower + upper_boundary)
        value = _checked_value(concentration_vol_percent_at_z, midpoint)
        if lfl <= value <= ufl:
            intervals.append(VerticalInterval(lower_m=lower, upper_m=upper_boundary))

    return VerticalIntervalResult(
        intervals=tuple(intervals),
        searched_upper_m=upper,
        coarse_sample_count=len(z_values),
        root_count=len(roots),
    )


__all__ = [
    "BASE_FLAMMABILITY_LIMITS_VOL_PERCENT",
    "FLAMMABILITY_LIMIT_DATASET_VERSION",
    "FLAMMABILITY_LIMIT_METHOD",
    "M3VceLinkError",
    "MixtureFlammabilityLimits",
    "VerticalInterval",
    "VerticalIntervalResult",
    "VerticalSearchConfig",
    "calculate_ch4_h2s_mixture_limits",
    "solve_vertical_flammable_intervals",
]
