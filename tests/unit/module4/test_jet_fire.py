from __future__ import annotations

import pytest

from modules.module4_fire_explosion import JetFireInputSnapshot, Module4CalculationError, calculate_jet_fire
from modules.module4_fire_explosion.jet_fire import mixture_molar_mass_g_mol


def jet_input(direction="vertical", **changes):
    values = dict(
        scenario_id="JF-001", source_x_m=100.0, source_y_m=200.0, source_z_m=0.0,
        fuel_name="含硫天然气", ch4_mole_percent=90.0, h2s_mole_percent=10.0,
        mass_flow_rate_kg_s=1.0, jet_direction=direction, nozzle_diameter_m=0.020,
        heat_of_combustion_kj_kg=50000.0, radiative_fraction=0.15,
        air_molar_mass_g_mol=29.0, jet_temperature_k=298.15,
        flame_temperature_k=2200.0, fuel_molar_coefficient=0.0972,
        stoichiometric_parameter=1.0, ambient_temperature_k=298.15,
        relative_humidity_percent=70.0, max_calculation_distance_m=500.0,
    )
    if direction == "horizontal":
        values.update(nozzle_diameter_m=None, jet_temperature_k=None, flame_temperature_k=None,
                      fuel_molar_coefficient=None, stoichiometric_parameter=None,
                      ambient_temperature_k=None, relative_humidity_percent=None,
                      jet_azimuth_deg_clockwise_from_positive_y=90.0)
    values.update(changes)
    return JetFireInputSnapshot(**values)


def test_ch4_h2s_mixture_molar_mass():
    assert mixture_molar_mass_g_mol(90.0, 10.0) == pytest.approx(17.8467, abs=1e-10)


def test_vertical_standard_example_continuous_distances():
    result = calculate_jet_fire(jet_input())
    assert result.flame_length_m == pytest.approx(10.06, abs=0.02)
    assert result.minor_injury_distance_from_source_m == pytest.approx(11.02, abs=0.03)
    assert result.severe_injury_distance_from_source_m == pytest.approx(6.39, abs=0.03)
    assert result.fatality_distance_from_source_m == pytest.approx(3.77, abs=0.03)
    assert result.minor_injury_distance_from_leak_m == result.minor_injury_distance_from_source_m


def test_horizontal_standard_example_and_leak_reference_distances():
    result = calculate_jet_fire(jet_input("horizontal"))
    assert result.flame_length_m == pytest.approx(16.21, abs=0.02)
    assert result.equivalent_source_distance_m == pytest.approx(12.97, abs=0.02)
    assert result.minor_injury_distance_from_source_m == pytest.approx(11.35, abs=0.03)
    assert result.severe_injury_distance_from_source_m == pytest.approx(6.53, abs=0.03)
    assert result.fatality_distance_from_source_m == pytest.approx(3.83, abs=0.03)
    assert result.minor_injury_distance_from_leak_m == pytest.approx(24.32, abs=0.04)
    assert result.severe_injury_distance_from_leak_m == pytest.approx(19.50, abs=0.04)
    assert result.fatality_distance_from_leak_m == pytest.approx(16.80, abs=0.04)
    assert result.equivalent_source_x_m == pytest.approx(112.97, abs=0.02)
    assert result.equivalent_source_y_m == pytest.approx(200.0, abs=1e-12)


def test_source_singularity_is_never_returned_as_zero_distance():
    result = calculate_jet_fire(jet_input())
    assert result.fatality_distance_from_source_m > 0.0
    with pytest.raises(Module4CalculationError) as exc:
        calculate_jet_fire(jet_input(max_calculation_distance_m=1.0))
    assert exc.value.code == "threshold_intersection_not_found"


def test_zero_humidity_fails_explicitly_instead_of_nonfinite_or_zero():
    with pytest.raises(Module4CalculationError) as exc:
        calculate_jet_fire(jet_input(relative_humidity_percent=0.0))
    assert exc.value.code == "model_domain_error"


def test_wrong_contract_type_fails_closed():
    with pytest.raises(Module4CalculationError) as exc:
        calculate_jet_fire({})
    assert exc.value.code == "input_contract_error"
