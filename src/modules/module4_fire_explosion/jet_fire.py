from __future__ import annotations

import math

from .contracts import JET_FIRE_MODEL_VERSION, JetFireInputSnapshot, JetFireResult
from .errors import Module4CalculationError


MOLAR_MASS_CH4_G_MOL = 16.043
MOLAR_MASS_H2S_G_MOL = 34.080


def mixture_molar_mass_g_mol(ch4_mole_percent: float, h2s_mole_percent: float) -> float:
    values = (ch4_mole_percent, h2s_mole_percent)
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) for value in values):
        raise Module4CalculationError("input_type_error", "composition", "Composition values must be finite numbers.")
    if min(values) < 0.0 or abs(sum(values) - 100.0) > 1.0e-6:
        raise Module4CalculationError("composition_error", "composition", "CH4 and H2S mole percentages must sum to 100 within tolerance.")
    return (ch4_mole_percent * MOLAR_MASS_CH4_G_MOL + h2s_mole_percent * MOLAR_MASS_H2S_G_MOL) / 100.0


def _validate_snapshot(snapshot: JetFireInputSnapshot) -> JetFireInputSnapshot:
    if type(snapshot) is not JetFireInputSnapshot:
        raise Module4CalculationError("input_contract_error", "snapshot", "JetFireInputSnapshot is required.")
    return JetFireInputSnapshot.model_validate(snapshot.model_dump(mode="python"))


def _bisect_decreasing(function, threshold: float, upper: float) -> float:
    if upper <= 0.0 or not math.isfinite(upper):
        raise Module4CalculationError("range_error", "max_calculation_distance_m", "Search upper bound must be finite and positive.")
    high_value = function(upper)
    if not math.isfinite(high_value):
        raise Module4CalculationError("non_finite_calculation", "heat_flux", "Non-finite heat flux at search upper bound.")
    if high_value > threshold:
        raise Module4CalculationError("threshold_intersection_not_found", "max_calculation_distance_m", "Threshold crossing lies beyond the configured calculation range.")
    low = min(1.0, upper / 2.0)
    for _ in range(256):
        value = function(low)
        if math.isfinite(value) and value >= threshold:
            break
        low /= 2.0
    else:
        raise Module4CalculationError("threshold_intersection_not_found", "heat_flux", "Could not bracket the threshold without evaluating the singular source point.")
    high = upper
    for _ in range(100):
        mid = (low + high) / 2.0
        value = function(mid)
        if not math.isfinite(value):
            raise Module4CalculationError("non_finite_calculation", "heat_flux", "Non-finite heat flux during threshold solve.")
        if value >= threshold:
            low = mid
        else:
            high = mid
    return (low + high) / 2.0


def vertical_radiation_parameters(snapshot: JetFireInputSnapshot) -> tuple[float, float]:
    """D09 authorized extraction: original Pw and power, Pa and kW."""
    rh = snapshot.relative_humidity_percent / 100.0
    pw = 101325.0 * rh * math.exp(14.4114 - 5328.0 / snapshot.ambient_temperature_k)
    power = snapshot.radiative_fraction * snapshot.mass_flow_rate_kg_s * snapshot.heat_of_combustion_kj_kg
    return pw, power


def vertical_heat_flux_kw_m2(distance_m: float, pw: float, power: float) -> float:
    """Original local kernel, now callable. r>0, Pw>0; no geometry inferred."""
    transmission = 2.02 * (pw * distance_m) ** -0.09
    return transmission * power / (4.0 * math.pi * distance_m**2)


def horizontal_heat_flux_kw_m2(distance_m: float, power_factor: float) -> float:
    """Original local kernel; distance is FROM EQUIVALENT FLAME POINT SOURCE."""
    transmission = 1.0 - 0.0565 * math.log(distance_m)
    value = power_factor * transmission / distance_m**2
    if value < 0.0:
        raise Module4CalculationError("model_domain_error", "equivalent_source_distance_m", "Horizontal atmospheric transmission became negative.")
    return value


def _vertical(snapshot: JetFireInputSnapshot, molar_mass: float) -> tuple[float, tuple[float, float, float]]:
    if snapshot.relative_humidity_percent == 0.0:
        raise Module4CalculationError("model_domain_error", "relative_humidity_percent", "The documented atmospheric transmission formula is singular at zero relative humidity.")
    factor = snapshot.fuel_molar_coefficient + (1.0 - snapshot.fuel_molar_coefficient) * (snapshot.air_molar_mass_g_mol / molar_mass)
    flame_length = snapshot.nozzle_diameter_m * (5.3 / snapshot.fuel_molar_coefficient) * (snapshot.flame_temperature_k / snapshot.jet_temperature_k) ** snapshot.stoichiometric_parameter * math.sqrt(factor)
    pw, power = vertical_radiation_parameters(snapshot)

    def heat_flux(distance_m: float) -> float:
        return vertical_heat_flux_kw_m2(distance_m, pw, power)

    thresholds = snapshot.thermal_thresholds
    distances = tuple(
        _bisect_decreasing(heat_flux, threshold, snapshot.max_calculation_distance_m)
        for threshold in (thresholds.minor_injury_kw_m2, thresholds.severe_injury_kw_m2, thresholds.fatality_kw_m2)
    )
    return flame_length, distances


def _horizontal(snapshot: JetFireInputSnapshot) -> tuple[float, tuple[float, float, float]]:
    heat_j_kg = snapshot.heat_of_combustion_kj_kg * 1000.0
    flame_length = (heat_j_kg * snapshot.mass_flow_rate_kg_s) ** 0.444 / 161.66
    power_factor = snapshot.radiative_fraction * snapshot.heat_of_combustion_kj_kg * snapshot.mass_flow_rate_kg_s / (4.0 * math.pi)

    def heat_flux(distance_m: float) -> float:
        return horizontal_heat_flux_kw_m2(distance_m, power_factor)

    thresholds = snapshot.thermal_thresholds
    distances = tuple(
        _bisect_decreasing(heat_flux, threshold, snapshot.max_calculation_distance_m)
        for threshold in (thresholds.minor_injury_kw_m2, thresholds.severe_injury_kw_m2, thresholds.fatality_kw_m2)
    )
    return flame_length, distances


def calculate_jet_fire(snapshot: JetFireInputSnapshot) -> JetFireResult:
    snapshot = _validate_snapshot(snapshot)
    molar_mass = (snapshot.fuel_composition.properties()['molar_mass_g_mol']
                  if snapshot.fuel_composition is not None else
                  mixture_molar_mass_g_mol(snapshot.ch4_mole_percent, snapshot.h2s_mole_percent))
    if snapshot.jet_direction == "vertical":
        flame_length, source_distances = _vertical(snapshot, molar_mass)
        offset = 0.0
        azimuth_rad = 0.0
    else:
        flame_length, source_distances = _horizontal(snapshot)
        offset = 0.8 * flame_length
        azimuth_rad = math.radians(snapshot.jet_azimuth_deg_clockwise_from_positive_y)
    leak_distances = tuple(offset + value for value in source_distances)
    if not (leak_distances[0] >= leak_distances[1] >= leak_distances[2]):
        raise Module4CalculationError("damage_distance_nonmonotonic", "damage_distances", "Jet-fire injury distances are not monotonic.")
    return JetFireResult(
        scenario_id=snapshot.scenario_id,
        calculation_status="success",
        model_version=snapshot.model_version,
        jet_direction=snapshot.jet_direction,
        source_x_m=snapshot.source_x_m,
        source_y_m=snapshot.source_y_m,
        source_z_m=snapshot.source_z_m,
        mixture_molar_mass_g_mol=molar_mass,
        flame_length_m=flame_length,
        equivalent_source_distance_m=offset,
        equivalent_source_x_m=snapshot.source_x_m + math.sin(azimuth_rad) * offset,
        equivalent_source_y_m=snapshot.source_y_m + math.cos(azimuth_rad) * offset,
        minor_injury_distance_from_source_m=source_distances[0],
        severe_injury_distance_from_source_m=source_distances[1],
        fatality_distance_from_source_m=source_distances[2],
        minor_injury_distance_from_leak_m=leak_distances[0],
        severe_injury_distance_from_leak_m=leak_distances[1],
        fatality_distance_from_leak_m=leak_distances[2],
    )


__all__ = ["calculate_jet_fire", "mixture_molar_mass_g_mol"]
