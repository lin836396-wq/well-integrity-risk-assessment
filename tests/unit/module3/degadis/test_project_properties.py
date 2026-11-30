from __future__ import annotations

import json
import math
import pytest
from dataclasses import replace
from pathlib import Path

from modules.module3_dispersion.degadis.project_input import (
    DiagnosticProjectInput,
    GasComponentInput,
    fixed_v01_heavy_diagnostic_input,
)
from modules.module3_dispersion.degadis.properties import preprocess_single_phase


PROJECT_ROOT = next(
    path for path in Path(__file__).resolve().parents if (path / "01_项目技术文档").is_dir()
)
PROPERTY_DATA = (
    PROJECT_ROOT
    / "04_计算与测试结果"
    / "04_单气相物性方案验证_V0.1"
    / "data"
)


def _fixed_reference() -> dict[str, object]:
    path = PROPERTY_DATA / "fixed_reference_values.json"
    assert path.is_file(), "fixed_reference_values.json is required"
    return json.loads(path.read_text(encoding="utf-8"))


def _validation_cases() -> dict[str, dict[str, object]]:
    path = PROPERTY_DATA / "validation_cases.json"
    assert path.is_file(), "validation_cases.json is required"
    data = json.loads(path.read_text(encoding="utf-8"))
    return {item["case_id"]: item for item in data["cases"]}


def _project_from_validation(case_id: str) -> DiagnosticProjectInput:
    data = _validation_cases()[case_id]
    base = fixed_v01_heavy_diagnostic_input()
    return replace(
        base,
        case_id=case_id,
        components=tuple(
            GasComponentInput(key, value)
            for key, value in data["composition_mole_fraction"].items()
        ),
        source_temperature_k=data["source_temperature_K"],
        ambient_temperature_k=data["ambient_temperature_K"],
        surface_temperature_k=data["surface_temperature_K"],
        ambient_pressure_pa_a=data["ambient_pressure_Pa_a"],
        relative_humidity_percent=data["relative_humidity_percent"],
    )


def test_v01_properties_match_external_fixed_reference_values() -> None:
    expected = _fixed_reference()["cases"]["V01_H2S_RICH_HEAVY_DIAGNOSTIC"]
    result = preprocess_single_phase(fixed_v01_heavy_diagnostic_input())
    assert result.eligible_for_degadis
    actual = result.properties
    assert actual is not None
    assert actual.mixture_molecular_weight_kg_mol == expected["molecular_weight_kg_mol"]
    assert actual.constant_cp_j_kg_k == expected["cp_J_kg_K"]["305.000000"]
    assert actual.reference_source_sensible_enthalpy_j_kg_ref_ambient == expected["source_sensible_enthalpy_J_kg_ref_ambient"]
    assert actual.reference_humidity_ratio_kg_water_per_kg_dry_air == expected["humidity_ratio_kg_water_per_kg_dry_air"]
    assert math.isclose(actual.source_gas_density_kg_m3, expected["source_density_ideal_kg_m3"], rel_tol=0.0, abs_tol=3e-16)
    assert actual.humid_air_density_kg_m3 == expected["ambient_humid_air_density_ideal_kg_m3"]
    assert actual.path_state_count == 4221
    assert actual.condensation_state_count == 0


def test_mole_to_mass_fraction_is_not_identity() -> None:
    result = preprocess_single_phase(fixed_v01_heavy_diagnostic_input())
    weights = result.properties.component_mass_fractions
    assert math.isclose(weights["CH4"], 0.10528889224337372, rel_tol=0.0, abs_tol=1e-15)
    assert math.isclose(weights["H2S"], 0.8947111077566263, rel_tol=0.0, abs_tol=1e-15)
    assert math.isclose(sum(weights.values()), 1.0, rel_tol=0.0, abs_tol=1e-15)
    assert weights["CH4"] != 0.2
    assert weights["H2S"] != 0.8


def test_native_pressure_humidity_and_density_values_are_retained() -> None:
    result = preprocess_single_phase(fixed_v01_heavy_diagnostic_input())
    actual = result.properties
    assert actual.ambient_pressure_atm == 1.0
    assert math.isclose(actual.humidity_ratio_kg_water_per_kg_dry_air, 0.011694530202508949, rel_tol=0.0, abs_tol=1e-15)
    assert math.isclose(actual.native_source_gas_density_kg_m3, 1.2379971562055658, rel_tol=0.0, abs_tol=1e-15)
    assert math.isclose(actual.native_humid_air_density_kg_m3, 1.1306317225895741, rel_tol=0.0, abs_tol=1e-15)
    assert math.isclose(actual.native_source_to_air_density_ratio, 1.094960570688822, rel_tol=0.0, abs_tol=1e-15)


def test_nonfinite_and_mole_fraction_sum_errors_block() -> None:
    base = fixed_v01_heavy_diagnostic_input()
    invalid = replace(
        base,
        mass_release_rate_kg_s=float("nan"),
        components=(GasComponentInput("CH4", 0.2), GasComponentInput("H2S", 0.7)),
    )
    result = preprocess_single_phase(invalid)
    codes = {item.code for item in result.errors}
    assert result.status == "blocked"
    assert "positive_finite_required" in codes
    assert "mole_fraction_sum_invalid" in codes


def test_light_gas_fixed_vector_keeps_property_evidence_without_gate() -> None:
    result = preprocess_single_phase(_project_from_validation("V02_EXISTING_TEST_GAS_LIGHT"))
    assert result.status == "eligible"
    assert result.properties is not None
    assert math.isclose(result.properties.source_to_air_density_ratio, 0.619800, rel_tol=1e-6)
    assert not result.errors


def test_near_dew_boundary_fixed_vector_keeps_property_evidence_without_gate() -> None:
    result = preprocess_single_phase(_project_from_validation("V03_NEAR_WATER_DEW_BOUNDARY"))
    assert result.status == "eligible"
    assert result.properties is not None
    assert result.properties.minimum_reference_dew_margin_pa < 500.0
    assert not result.errors


def test_high_humidity_cold_source_keeps_property_evidence_without_gate() -> None:
    result = preprocess_single_phase(_project_from_validation("V04_WATER_CONDENSATION_EXCLUDED"))
    assert result.status == "eligible"
    assert result.properties is not None
    assert result.properties.condensation_state_count > 0
    assert not result.errors


def test_unverified_component_returns_unverified_without_estimation() -> None:
    base = fixed_v01_heavy_diagnostic_input()
    project = replace(
        base,
        case_id="V05_REFERENCE_DATA_GAP",
        components=(
            GasComponentInput("CH4", 0.7),
            GasComponentInput("H2S", 0.1),
            GasComponentInput("C2H6", 0.2),
        ),
        source_temperature_k=298.15,
        relative_humidity_percent=50.0,
    )
    result = preprocess_single_phase(project)
    assert result.status == "unverified"
    assert result.properties is None
    assert "component_property_unverified" in {item.code for item in result.errors}


def test_nonregistered_temperature_uses_the_defined_property_method() -> None:
    project = replace(fixed_v01_heavy_diagnostic_input(), source_temperature_k=301.0)
    result = preprocess_single_phase(project)
    assert result.status == "eligible"
    assert result.properties is not None
    assert math.isfinite(result.properties.constant_cp_j_kg_k)
    assert not result.errors


def test_explicit_non_gas_phase_is_blocked() -> None:
    project = replace(fixed_v01_heavy_diagnostic_input(), contains_aerosol=True)
    result = preprocess_single_phase(project)
    assert result.status == "blocked"
    assert "single_gas_phase_required" in {item.code for item in result.errors}


@pytest.mark.parametrize('species_id', ['CH4', 'H2S'])
def test_all_components_use_25c_cp_outside_both_bounds(species_id):
    from modules.module3_dispersion.degadis.properties import SPECIES, _shomate_cp_molar, _shomate_h_molar
    species = SPECIES[species_id]
    cp = _shomate_cp_molar(species_id, 298.15)
    for boundary, direction in ((species.shomate_min_k, -1), (species.shomate_max_k, 1)):
        for delta in (1.e-6, 15., 100.):
            temperature = boundary + direction * delta
            assert _shomate_cp_molar(species_id, temperature) == cp
            assert _shomate_h_molar(species_id, temperature) == pytest.approx(
                _shomate_h_molar(species_id, boundary) + cp * direction * delta)
        a,b,c,d,e,*_ = species.shomate
        t = boundary / 1000.
        assert _shomate_cp_molar(species_id, boundary) == pytest.approx(a+b*t+c*t*t+d*t**3+e/t**2)


@pytest.mark.parametrize('species_id', ['CH4', 'H2S'])
@pytest.mark.parametrize('temperature', [0., -1., float('nan'), float('inf')])
def test_fallback_does_not_accept_invalid_temperature(species_id, temperature):
    from modules.module3_dispersion.degadis.properties import _shomate_cp_molar, _shomate_h_molar
    for calculate in (_shomate_cp_molar, _shomate_h_molar):
        with pytest.raises(ValueError, match='positive and finite'):
            calculate(species_id, temperature)


def test_mixture_fallback_is_per_component_and_keeps_native_temperature():
    from modules.module3_dispersion.degadis.properties import _cp_mass, _shomate_cp_molar
    from modules.module3_dispersion.degadis.native_input import map_project_to_native
    mixture = {'CH4': .2, 'H2S': .8}
    assert _cp_mass(mixture, 283.15) == _cp_mass(mixture, 298.15)
    # At 1350 K only CH4 is outside its range; H2S retains the valid value.
    expected = (.2*_shomate_cp_molar('CH4',298.15)+.8*_shomate_cp_molar('H2S',1350.)) / (.2*.0160425+.8*.034081)
    assert _cp_mass(mixture,1350.) == pytest.approx(expected)
    project = replace(fixed_v01_heavy_diagnostic_input(), source_temperature_k=283.15, ambient_temperature_k=293.15)
    result = preprocess_single_phase(project)
    assert result.eligible_for_degadis, result.errors
    assert result.properties.constant_cp_j_kg_k == _cp_mass(mixture,298.15)
    native = map_project_to_native(project,result)
    assert native.gas_reference_temperature_k == 283.15
    assert native.source_rows[0].temperature_k == 283.15
