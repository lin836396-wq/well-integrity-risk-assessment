from __future__ import annotations

import math

from .contracts import FIREBALL_MODEL_VERSION, FireballInputSnapshot, FireballResult
from .errors import Module4CalculationError


def _validate_snapshot(snapshot: FireballInputSnapshot) -> FireballInputSnapshot:
    if type(snapshot) is not FireballInputSnapshot:
        raise Module4CalculationError("input_contract_error", "snapshot", "FireballInputSnapshot is required.")
    return FireballInputSnapshot.model_validate(snapshot.model_dump(mode="python"))


def saturation_water_vapor_pressure_pa(ambient_temperature_k: float) -> float:
    if isinstance(ambient_temperature_k, bool) or not isinstance(ambient_temperature_k, (int, float)) or not math.isfinite(ambient_temperature_k) or ambient_temperature_k <= 0.0:
        raise Module4CalculationError("input_type_error", "ambient_temperature_k", "A finite positive Kelvin temperature is required.")
    temperature_c = ambient_temperature_k - 273.15
    denominator = 243.04 + temperature_c
    if denominator == 0.0:
        raise Module4CalculationError("model_domain_error", "ambient_temperature_k", "Saturation-pressure correlation denominator is zero.")
    result = 610.94 * math.exp(17.625 * temperature_c / denominator)
    if not math.isfinite(result) or result <= 0.0:
        raise Module4CalculationError("non_finite_calculation", "saturation_water_vapor_pressure_pa", "Saturation-pressure calculation failed.")
    return result


def _transmission(pw_pa: float, path_m: float) -> float:
    product = pw_pa * path_m
    if product <= 0.0 or not math.isfinite(product):
        raise Module4CalculationError("model_domain_error", "atmospheric_transmission", "Pw*d must be finite and greater than zero.")
    if product < 1.0e4:
        value = 1.53 * product ** -0.06
    elif product < 1.0e5:
        value = 2.02 * product ** -0.09
    else:
        value = 2.85 * product ** -0.12
    if not math.isfinite(value):
        raise Module4CalculationError("non_finite_calculation", "atmospheric_transmission", "Atmospheric transmission is non-finite.")
    return value


def fireball_heat_flux_kw_m2(horizontal_distance_m: float, height: float,
                           diameter: float, sep: float, pw: float) -> float:
    """D09 authorized extraction of the original ground receptor kernel.

    x>=0, H=D>0, SEP>0, Pw>0. This is not an arbitrary receiver-height model.
    """
    slant_to_center = math.hypot(height, horizontal_distance_m)
    path = slant_to_center - diameter / 2.0
    view_factor = diameter**2 / (4.0 * (height**2 + horizontal_distance_m**2))
    return sep * view_factor * _transmission(pw, path)


def calculate_fireball(snapshot: FireballInputSnapshot) -> FireballResult:
    snapshot = _validate_snapshot(snapshot)
    if snapshot.relative_humidity_percent == 0.0:
        raise Module4CalculationError("model_domain_error", "relative_humidity_percent", "The documented atmospheric transmission formula is singular at zero relative humidity.")
    mass = snapshot.participating_mass_kg
    diameter = 6.48 * mass**0.325
    duration = 0.852 * mass**0.26
    height = diameter
    radiative_fraction = 0.00325 * snapshot.source_absolute_pressure_pa_a**0.32
    net_heat = snapshot.heat_of_combustion_kj_kg - snapshot.vaporization_heat_kj_kg - snapshot.liquid_cp_kj_kg_k * snapshot.flame_ambient_delta_t_k
    sep = net_heat * mass * radiative_fraction / (math.pi * diameter**2 * duration)
    saturation = saturation_water_vapor_pressure_pa(snapshot.ambient_temperature_k)
    pw = snapshot.relative_humidity_percent / 100.0 * saturation

    def heat_flux(horizontal_distance_m: float) -> float:
        return fireball_heat_flux_kw_m2(horizontal_distance_m, height, diameter, sep, pw)

    def solve(threshold: float) -> float:
        q0 = heat_flux(0.0)
        if q0 < threshold:
            raise Module4CalculationError("threshold_intersection_not_found", "thermal_thresholds", "Threshold exceeds maximum modeled fireball heat flux.")
        low, high = 0.0, diameter
        for _ in range(256):
            if heat_flux(high) <= threshold:
                break
            high *= 2.0
            if not math.isfinite(high):
                raise Module4CalculationError("threshold_intersection_not_found", "thermal_thresholds", "Could not bracket fireball threshold.")
        else:
            raise Module4CalculationError("threshold_intersection_not_found", "thermal_thresholds", "Could not bracket fireball threshold.")
        for _ in range(100):
            mid = (low + high) / 2.0
            if heat_flux(mid) >= threshold:
                low = mid
            else:
                high = mid
        return (low + high) / 2.0

    thresholds = snapshot.thermal_thresholds
    distances = tuple(solve(value) for value in (
        thresholds.minor_injury_kw_m2,
        thresholds.severe_injury_kw_m2,
        thresholds.fatality_kw_m2,
    ))
    if not (distances[0] >= distances[1] >= distances[2]):
        raise Module4CalculationError("damage_distance_nonmonotonic", "damage_distances", "Fireball injury distances are not monotonic.")
    values = (diameter, duration, height, radiative_fraction, sep, saturation, pw, *distances)
    if any(not math.isfinite(value) for value in values):
        raise Module4CalculationError("non_finite_calculation", "fireball", "Fireball calculation produced a non-finite value.")
    return FireballResult(
        scenario_id=snapshot.scenario_id,
        calculation_status="success",
        model_version=FIREBALL_MODEL_VERSION,
        source_x_m=snapshot.source_x_m,
        source_y_m=snapshot.source_y_m,
        source_z_m=snapshot.source_z_m,
        maximum_diameter_m=diameter,
        duration_s=duration,
        fireball_center_height_m=height,
        radiative_fraction=radiative_fraction,
        net_heat_kj_kg=net_heat,
        surface_emissive_power_kw_m2=sep,
        saturation_water_vapor_pressure_pa=saturation,
        water_vapor_partial_pressure_pa=pw,
        minor_injury_horizontal_radius_m=distances[0],
        severe_injury_horizontal_radius_m=distances[1],
        fatality_horizontal_radius_m=distances[2],
    )


__all__ = ["calculate_fireball", "saturation_water_vapor_pressure_pa"]
