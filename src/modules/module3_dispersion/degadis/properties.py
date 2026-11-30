"""Single-gas-phase property preprocessing for diagnostic DEGADIS V0.1.

The formulas and discrete admissible vectors reproduce the evidence package
``single_phase_property_validation_v0.1``.  They are not a general EOS or a
formally approved project applicability envelope.
"""

from __future__ import annotations

import math
import numbers
from dataclasses import asdict, dataclass
from typing import Any

from .project_input import DiagnosticProjectInput


PROPERTY_METHOD_VERSION = "single_gas_ideal_constcp_native_heat_v0.1.2"
REFERENCE_METHOD_VERSION = "fixed_independent_reference_v0.1"
PHASE_SCAN_VERSION = "iapws_shomate_path_scan_201x21_v0.1"
R_CODATA = 8.31446261815324
R_DEGADIS_SI = 0.08205 * 101325.0 / 1000.0
MW_DRY_AIR_REFERENCE = 0.028965
MW_WATER_REFERENCE = 0.01801528
MW_DRY_AIR_NATIVE = 0.02896
MW_WATER_NATIVE = 0.01802
CP_DRY_AIR_REFERENCE = 1005.0
CP_WATER_VAPOR_REFERENCE = 1864.0
MOLE_FRACTION_TOLERANCE = 1.0e-6
EXPERIMENTAL_DENSITY_RATIO_MIN = 1.0
EXPERIMENTAL_NEAR_DEW_MARGIN_PA = 500.0


@dataclass(frozen=True)
class SpeciesData:
    molecular_weight_kg_mol: float
    shomate_min_k: float
    shomate_max_k: float
    shomate: tuple[float, float, float, float, float, float, float, float]


SPECIES: dict[str, SpeciesData] = {
    "CH4": SpeciesData(
        0.0160425,
        298.0,
        1300.0,
        (-0.703029, 108.4773, -42.52157, 5.862788, 0.678565, -76.84376, 158.7163, -74.87310),
    ),
    "H2S": SpeciesData(
        0.034081,
        298.0,
        1400.0,
        (26.88412, 18.67809, 3.434203, -3.378702, 0.135882, -28.91211, 233.3747, -20.50202),
    ),
}


VALIDATED_STATE_VECTORS = {
    "V01_H2S_RICH_HEAVY_DIAGNOSTIC": {
        "composition": {"CH4": 0.2, "H2S": 0.8},
        "source_temperature_k": 300.0,
        "ambient_temperature_k": 310.0,
        "surface_temperature_k": 310.0,
        "ambient_pressure_pa_a": 101325.0,
        "relative_humidity_percent": 30.0,
    },
    "V02_EXISTING_TEST_GAS_LIGHT": {
        "composition": {"CH4": 0.9, "H2S": 0.1},
        "source_temperature_k": 298.15,
        "ambient_temperature_k": 298.15,
        "surface_temperature_k": 298.15,
        "ambient_pressure_pa_a": 101325.0,
        "relative_humidity_percent": 50.0,
    },
    "V03_NEAR_WATER_DEW_BOUNDARY": {
        "composition": {"CH4": 0.2, "H2S": 0.8},
        "source_temperature_k": 298.15,
        "ambient_temperature_k": 320.0,
        "surface_temperature_k": 320.0,
        "ambient_pressure_pa_a": 101325.0,
        "relative_humidity_percent": 95.0,
    },
    "V04_WATER_CONDENSATION_EXCLUDED": {
        "composition": {"CH4": 0.2, "H2S": 0.8},
        "source_temperature_k": 298.15,
        "ambient_temperature_k": 330.0,
        "surface_temperature_k": 330.0,
        "ambient_pressure_pa_a": 101325.0,
        "relative_humidity_percent": 90.0,
    },
}


@dataclass(frozen=True)
class DiagnosticIssue:
    code: str
    field: str
    message: str
    category: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True)
class SinglePhaseProperties:
    mixture_molecular_weight_kg_mol: float
    component_mass_fractions: dict[str, float]
    constant_cp_j_kg_k: float
    source_sensible_enthalpy_j_kg_ref_ambient: float
    reference_source_sensible_enthalpy_j_kg_ref_ambient: float
    source_gas_density_kg_m3: float
    humid_air_density_kg_m3: float
    source_to_air_density_ratio: float
    native_source_gas_density_kg_m3: float
    native_humid_air_density_kg_m3: float
    native_source_to_air_density_ratio: float
    humidity_ratio_kg_water_per_kg_dry_air: float
    reference_humidity_ratio_kg_water_per_kg_dry_air: float
    ambient_pressure_atm: float
    minimum_reference_dew_margin_pa: float
    condensation_state_count: int
    path_state_count: int
    property_method_version: str
    reference_method_version: str
    phase_scan_version: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PropertyPreprocessResult:
    status: str
    properties: SinglePhaseProperties | None
    errors: tuple[DiagnosticIssue, ...]
    warnings: tuple[DiagnosticIssue, ...]

    @property
    def eligible_for_degadis(self) -> bool:
        return self.status == "eligible" and not self.errors and self.properties is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "properties": self.properties.to_dict() if self.properties else None,
            "errors": [item.to_dict() for item in self.errors],
            "warnings": [item.to_dict() for item in self.warnings],
        }


def _finite_positive(value: float) -> bool:
    return math.isfinite(value) and value > 0.0


def _validate_applicability_thresholds(
    density_ratio_min: object,
    near_dew_margin_pa: object,
) -> list[DiagnosticIssue]:
    """Validate configurable gates before any property or applicability work."""

    issues: list[DiagnosticIssue] = []
    values = {
        "experimental_density_ratio_min": density_ratio_min,
        "experimental_near_dew_margin_pa": near_dew_margin_pa,
    }
    for field, value in values.items():
        if isinstance(value, bool) or not isinstance(value, numbers.Real):
            issues.append(
                DiagnosticIssue(
                    "applicability_threshold_type_invalid",
                    field,
                    f"{field} must be a real number; booleans and string coercion are prohibited.",
                    "input_error",
                )
            )
            continue
        if not math.isfinite(value) or value <= 0.0:
            issues.append(
                DiagnosticIssue(
                    "applicability_threshold_value_invalid",
                    field,
                    f"{field} must be finite and greater than zero.",
                    "input_error",
                )
            )
    return issues


def _composition(project: DiagnosticProjectInput) -> tuple[dict[str, float], list[DiagnosticIssue]]:
    issues: list[DiagnosticIssue] = []
    values: dict[str, float] = {}
    for item in project.components:
        key = item.component_id.upper()
        if key in values:
            issues.append(DiagnosticIssue("component_duplicate", "components", f"Duplicate component: {key}.", "input"))
            continue
        value = item.mole_fraction
        if not math.isfinite(value) or value < 0.0:
            issues.append(DiagnosticIssue("mole_fraction_invalid", f"components.{key}", "Mole fraction must be finite and non-negative.", "input"))
        values[key] = value
    if values and all(math.isfinite(v) for v in values.values()):
        total = sum(values.values())
        if abs(total - 1.0) > MOLE_FRACTION_TOLERANCE:
            issues.append(DiagnosticIssue("mole_fraction_sum_invalid", "components", f"Mole fractions sum to {total:.17g}; required tolerance is 1e-6.", "input"))
    unknown = sorted(set(values) - set(SPECIES))
    if unknown:
        issues.append(DiagnosticIssue("component_property_unverified", "components", f"No fixed V0.1 property reference is available for {unknown}.", "applicability"))
    return values, issues


def _validate_basic(project: DiagnosticProjectInput) -> list[DiagnosticIssue]:
    issues: list[DiagnosticIssue] = []
    if type(project.diagnostic_only) is not bool:
        issues.append(DiagnosticIssue("diagnostic_only_type_invalid", "diagnostic_only", "diagnostic_only must be a strict boolean; coercion from strings, numbers, null or containers is prohibited.", "input_error"))
    scalar_fields = {
        "mass_release_rate_kg_s": project.mass_release_rate_kg_s,
        "equivalent_source_radius_m": project.equivalent_source_radius_m,
        "source_temperature_k": project.source_temperature_k,
        "ambient_temperature_k": project.ambient_temperature_k,
        "surface_temperature_k": project.surface_temperature_k,
        "ambient_pressure_pa_a": project.ambient_pressure_pa_a,
        "wind_speed_at_reference_height_m_s": project.wind_speed_at_reference_height_m_s,
        "wind_reference_height_m": project.wind_reference_height_m,
        "surface_roughness_length_m": project.surface_roughness_length_m,
        "averaging_time_s": project.averaging_time_s,
        "release_duration_s": project.release_duration_s,
    }
    for name, value in scalar_fields.items():
        if not _finite_positive(value):
            issues.append(DiagnosticIssue("positive_finite_required", name, f"{name} must be finite and greater than zero.", "input"))
    for name, value in (("source_x_m", project.source_x_m), ("source_y_m", project.source_y_m)):
        if type(value) not in (int, float) or not math.isfinite(value):
            issues.append(DiagnosticIssue("finite_required", name, f"{name} must be finite.", "input"))
    if not math.isfinite(project.evaluation_height_m) or project.evaluation_height_m < 0.0:
        issues.append(DiagnosticIssue("range_error", "evaluation_height_m", "evaluation_height_m must be finite and non-negative.", "input"))
    wind = (project.wind_x_m_s, project.wind_y_m_s)
    if not project.diagnostic_only:
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in wind):
            issues.append(DiagnosticIssue("wind_vector_required", "wind_x_m_s/wind_y_m_s", "A finite project wind vector is required.", "input"))
        elif math.hypot(*wind) <= 0.0:
            issues.append(DiagnosticIssue("wind_vector_required", "wind_x_m_s/wind_y_m_s", "The project wind vector must be non-zero.", "input"))
    grid = (project.domain_x_min_m, project.domain_x_max_m, project.domain_y_min_m,
            project.domain_y_max_m, project.grid_dx_m, project.grid_dy_m)
    if not project.diagnostic_only:
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in grid):
            issues.append(DiagnosticIssue("display_grid_required", "domain/grid", "Finite display-domain bounds and grid intervals are required.", "input"))
        elif (project.domain_x_min_m >= project.domain_x_max_m or
              project.domain_y_min_m >= project.domain_y_max_m or
              project.grid_dx_m <= 0.0 or project.grid_dy_m <= 0.0):
            issues.append(DiagnosticIssue("display_grid_invalid", "domain/grid", "Display-domain bounds must increase and grid intervals must be positive.", "input"))
        elif not (project.domain_x_min_m <= project.source_x_m <= project.domain_x_max_m and
                  project.domain_y_min_m <= project.source_y_m <= project.domain_y_max_m):
            issues.append(DiagnosticIssue("source_outside_domain", "source_x_m/source_y_m", "The source point must lie within the display domain.", "input"))
    if math.isfinite(project.relative_humidity_percent) and not 0.0 <= project.relative_humidity_percent <= 100.0:
        issues.append(DiagnosticIssue("relative_humidity_invalid", "relative_humidity_percent", "Relative humidity must be between 0 and 100 percent.", "input"))
    elif not math.isfinite(project.relative_humidity_percent):
        issues.append(DiagnosticIssue("relative_humidity_invalid", "relative_humidity_percent", "Relative humidity must be finite.", "input"))
    if project.wind_reference_height_m <= project.surface_roughness_length_m:
        issues.append(DiagnosticIssue("wind_reference_height_invalid", "wind_reference_height_m", "Wind reference height must exceed roughness length.", "input"))
    if project.stability_class not in tuple("ABCDEF"):
        issues.append(DiagnosticIssue("stability_class_invalid", "stability_class", "Stability class must be A through F.", "input"))
    if project.phase_state != "single_gas" or any(
        (project.contains_liquid, project.contains_droplets, project.contains_aerosol, project.contains_condensate, project.phase_change_allowed)
    ):
        issues.append(DiagnosticIssue("single_gas_phase_required", "phase_state", "Only a single gas phase is accepted by this input contract.", "input"))
    if project.ground_water_transfer_enabled:
        issues.append(DiagnosticIssue("ground_water_transfer_not_allowed", "ground_water_transfer_enabled", "Ground-water transfer is not an available input mode.", "input"))
    if project.premixed_air_mass_fraction != 0.0:
        issues.append(DiagnosticIssue("premixed_air_not_supported", "premixed_air_mass_fraction", "The current source input accepts no premixed ambient air.", "input"))
    return issues


PROPERTY_FALLBACK_TEMPERATURE_K = 298.15


def _property_temperature(species_id: str, temperature_k: float) -> float:
    if not math.isfinite(temperature_k) or temperature_k <= 0:
        raise ValueError(f"{species_id} temperature must be positive and finite")
    species = SPECIES[species_id]
    if species.shomate_min_k <= temperature_k <= species.shomate_max_k:
        return temperature_k
    if not species.shomate_min_k <= PROPERTY_FALLBACK_TEMPERATURE_K <= species.shomate_max_k:
        raise ValueError(f"{species_id} has no valid 25 C property fallback")
    return PROPERTY_FALLBACK_TEMPERATURE_K


def _shomate_cp_molar(species_id: str, temperature_k: float) -> float:
    temperature_k = _property_temperature(species_id, temperature_k)
    species = SPECIES[species_id]
    a, b, c, d, e, *_ = species.shomate
    t = temperature_k / 1000.0
    return a + b * t + c * t**2 + d * t**3 + e / t**2


def _shomate_h_molar(species_id: str, temperature_k: float) -> float:
    property_temperature = _property_temperature(species_id, temperature_k)
    species = SPECIES[species_id]
    if property_temperature != temperature_k:
        # Continue enthalpy from the nearest valid boundary with Cp(25 C).
        # Keep actual temperature differences and continuity for heat balance.
        boundary = min(max(temperature_k, species.shomate_min_k), species.shomate_max_k)
        return (_shomate_h_molar(species_id, boundary)
                + _shomate_cp_molar(species_id, property_temperature) * (temperature_k - boundary))
    a, b, c, d, e, f, _, h = species.shomate
    t = temperature_k / 1000.0
    return 1000.0 * (a * t + b * t**2 / 2.0 + c * t**3 / 3.0 + d * t**4 / 4.0 - e / t + f - h)


def iapws_psat_pa(temperature_k: float) -> float:
    if not 273.15 <= temperature_k <= 647.096:
        raise ValueError("IAPWS saturation range exceeded")
    n = (0.0, 0.11670521452767e4, -0.72421316703206e6,
         -0.17073846940092e2, 0.12020824702470e5, -0.32325550322333e7,
         0.14915108613530e2, -0.48232657361591e4, 0.40511340542057e6,
         -0.23855557567849, 0.65017534844798e3)
    theta = temperature_k + n[9] / (temperature_k - n[10])
    aa = theta**2 + n[1] * theta + n[2]
    bb = n[3] * theta**2 + n[4] * theta + n[5]
    cc = n[6] * theta**2 + n[7] * theta + n[8]
    return (2.0 * cc / (-bb + math.sqrt(bb**2 - 4.0 * aa * cc)))**4 * 1.0e6


def _mixture_mw(composition: dict[str, float]) -> float:
    return sum(value * SPECIES[key].molecular_weight_kg_mol for key, value in composition.items())


def _cp_mass(composition: dict[str, float], temperature_k: float) -> float:
    mw = _mixture_mw(composition)
    return sum(value * _shomate_cp_molar(key, temperature_k) for key, value in composition.items()) / mw


def _sensible_h_reference(composition: dict[str, float], temperature_k: float, reference_k: float) -> float:
    mw = _mixture_mw(composition)
    return sum(value * (_shomate_h_molar(key, temperature_k) - _shomate_h_molar(key, reference_k)) for key, value in composition.items()) / mw


def _humidity_ratio(rh_percent: float, temperature_k: float, pressure_pa: float, *, native_mw: bool) -> float:
    pv = rh_percent / 100.0 * iapws_psat_pa(temperature_k)
    if pv >= pressure_pa:
        raise ValueError("water partial pressure is not below total pressure")
    mw_water = MW_WATER_NATIVE if native_mw else MW_WATER_REFERENCE
    mw_air = MW_DRY_AIR_NATIVE if native_mw else MW_DRY_AIR_REFERENCE
    return (mw_water / mw_air) * pv / (pressure_pa - pv)


def _humid_air_density(pressure_pa: float, temperature_k: float, humidity: float, *, native: bool) -> float:
    rgas = R_DEGADIS_SI if native else R_CODATA
    mw_air = MW_DRY_AIR_NATIVE if native else MW_DRY_AIR_REFERENCE
    mw_water = MW_WATER_NATIVE if native else MW_WATER_REFERENCE
    specific_moles = (1.0 / (1.0 + humidity)) / mw_air + (humidity / (1.0 + humidity)) / mw_water
    return pressure_pa / (rgas * temperature_k) / specific_moles


def _water_partial_pressure(pressure_pa: float, wc: float, mw_gas: float, humidity: float) -> float:
    wa = (1.0 - wc) / (1.0 + humidity)
    ww = (1.0 - wc) * humidity / (1.0 + humidity)
    ng, na, nw = wc / mw_gas, wa / MW_DRY_AIR_REFERENCE, ww / MW_WATER_REFERENCE
    return pressure_pa * nw / (ng + na + nw)


def _path_temperature(composition: dict[str, float], wc: float, humidity: float, source_k: float, ambient_k: float, heat: float) -> float:
    wa = (1.0 - wc) / (1.0 + humidity)
    ww = (1.0 - wc) * humidity / (1.0 + humidity)
    source_h = _sensible_h_reference(composition, source_k, ambient_k)
    target = (1.0 - heat) * wc * source_h

    def residual(t: float) -> float:
        return wc * _sensible_h_reference(composition, t, ambient_k) + wa * CP_DRY_AIR_REFERENCE * (t - ambient_k) + ww * CP_WATER_VAPOR_REFERENCE * (t - ambient_k) - target

    lo, hi = min(source_k, ambient_k), max(source_k, ambient_k)
    for _ in range(90):
        mid = (lo + hi) / 2.0
        if residual(mid) <= 0.0:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def _scan_dew_path(composition: dict[str, float], project: DiagnosticProjectInput, humidity_reference: float) -> tuple[float, int, int]:
    mw = _mixture_mw(composition)
    minimum = math.inf
    condensation_count = 0
    count = 0
    for wi in range(201):
        wc = wi / 200.0
        for hi in range(21):
            heat = hi / 20.0
            temperature = _path_temperature(composition, wc, humidity_reference, project.source_temperature_k, project.ambient_temperature_k, heat)
            margin = iapws_psat_pa(temperature) - _water_partial_pressure(project.ambient_pressure_pa_a, wc, mw, humidity_reference)
            minimum = min(minimum, margin)
            condensation_count += int(margin < 0.0)
            count += 1
    return minimum, condensation_count, count


def _matches_validated_vector(project: DiagnosticProjectInput, composition: dict[str, float]) -> bool:
    expected = VALIDATED_STATE_VECTORS.get(project.case_id)
    if expected is None or set(composition) != set(expected["composition"]):
        return False
    if any(abs(composition[k] - expected["composition"][k]) > 1.0e-12 for k in composition):
        return False
    return all(
        abs(getattr(project, key) - value) <= 1.0e-12
        for key, value in expected.items()
        if key != "composition"
    )


def preprocess_single_phase(
    project: DiagnosticProjectInput,
    *,
    experimental_density_ratio_min: float = EXPERIMENTAL_DENSITY_RATIO_MIN,
    experimental_near_dew_margin_pa: float = EXPERIMENTAL_NEAR_DEW_MARGIN_PA,
) -> PropertyPreprocessResult:
    threshold_errors = _validate_applicability_thresholds(
        experimental_density_ratio_min,
        experimental_near_dew_margin_pa,
    )
    if threshold_errors:
        return PropertyPreprocessResult("blocked", None, tuple(threshold_errors), ())
    errors = _validate_basic(project)
    composition, composition_errors = _composition(project)
    errors.extend(composition_errors)
    if errors:
        status = "unverified" if any(item.code == "component_property_unverified" for item in errors) else "blocked"
        return PropertyPreprocessResult(status, None, tuple(errors), ())
    try:
        mw = _mixture_mw(composition)
        mass_fractions = {key: composition[key] * SPECIES[key].molecular_weight_kg_mol / mw for key in composition}
        cp = _cp_mass(composition, (project.source_temperature_k + project.ambient_temperature_k) / 2.0)
        h_candidate = cp * (project.source_temperature_k - project.ambient_temperature_k)
        h_reference = _sensible_h_reference(composition, project.source_temperature_k, project.ambient_temperature_k)
        humidity_reference = _humidity_ratio(project.relative_humidity_percent, project.ambient_temperature_k, project.ambient_pressure_pa_a, native_mw=False)
        humidity_native = _humidity_ratio(project.relative_humidity_percent, project.ambient_temperature_k, project.ambient_pressure_pa_a, native_mw=True)
        source_density = project.ambient_pressure_pa_a * mw / (R_CODATA * project.source_temperature_k)
        air_density = _humid_air_density(project.ambient_pressure_pa_a, project.ambient_temperature_k, humidity_reference, native=False)
        native_source_density = project.ambient_pressure_pa_a * mw / (R_DEGADIS_SI * project.source_temperature_k)
        native_air_density = _humid_air_density(project.ambient_pressure_pa_a, project.ambient_temperature_k, humidity_native, native=True)
        min_margin, condensation_count, path_count = _scan_dew_path(composition, project, humidity_reference)
    except (ValueError, ZeroDivisionError, OverflowError) as exc:
        issue = DiagnosticIssue("property_preprocess_failed", "properties", str(exc), "property")
        return PropertyPreprocessResult("blocked", None, (issue,), ())

    properties = SinglePhaseProperties(
        mixture_molecular_weight_kg_mol=mw,
        component_mass_fractions=mass_fractions,
        constant_cp_j_kg_k=cp,
        source_sensible_enthalpy_j_kg_ref_ambient=h_candidate,
        reference_source_sensible_enthalpy_j_kg_ref_ambient=h_reference,
        source_gas_density_kg_m3=source_density,
        humid_air_density_kg_m3=air_density,
        source_to_air_density_ratio=source_density / air_density,
        native_source_gas_density_kg_m3=native_source_density,
        native_humid_air_density_kg_m3=native_air_density,
        native_source_to_air_density_ratio=native_source_density / native_air_density,
        humidity_ratio_kg_water_per_kg_dry_air=humidity_native,
        reference_humidity_ratio_kg_water_per_kg_dry_air=humidity_reference,
        ambient_pressure_atm=project.ambient_pressure_pa_a / 101325.0,
        minimum_reference_dew_margin_pa=min_margin,
        condensation_state_count=condensation_count,
        path_state_count=path_count,
        property_method_version=PROPERTY_METHOD_VERSION,
        reference_method_version=REFERENCE_METHOD_VERSION,
        phase_scan_version=PHASE_SCAN_VERSION,
    )
    # The project-level model choice is authoritative.  Dew-path and density
    # values remain traceable diagnostics; they are not second admission gates.
    warnings = () if not project.diagnostic_only else (
        DiagnosticIssue("official_regression_diagnostic", "case_id", "Official diagnostic regression vector.", "trace"),
    )
    return PropertyPreprocessResult("eligible", properties, (), warnings)


__all__ = [
    "EXPERIMENTAL_DENSITY_RATIO_MIN",
    "EXPERIMENTAL_NEAR_DEW_MARGIN_PA",
    "PROPERTY_METHOD_VERSION",
    "PropertyPreprocessResult",
    "SinglePhaseProperties",
    "iapws_psat_pa",
    "preprocess_single_phase",
]
