from __future__ import annotations

import pytest

from modules.module4_fire_explosion import FireballInputSnapshot, Module4CalculationError, calculate_fireball
from modules.module4_fire_explosion.fireball import saturation_water_vapor_pressure_pa


def fireball_input(**changes):
    values = dict(
        scenario_id="FB-001", source_x_m=10.0, source_y_m=5.0, source_z_m=0.0,
        fuel_name="含硫天然气", participating_mass_kg=1_000_000.0,
        source_absolute_pressure_pa_a=2_000_000.0,
        heat_of_combustion_kj_kg=50_000.0, vaporization_heat_kj_kg=0.0,
        liquid_cp_kj_kg_k=0.0, flame_ambient_delta_t_k=1700.0,
        ambient_temperature_k=293.15, relative_humidity_percent=60.0,
    )
    values.update(changes)
    return FireballInputSnapshot(**values)


def test_kelvin_is_converted_to_celsius_for_pw0():
    expected = 610.94 * __import__("math").exp(17.625 * 20.0 / (243.04 + 20.0))
    assert saturation_water_vapor_pressure_pa(293.15) == pytest.approx(expected, rel=1e-14)
    assert expected == pytest.approx(2333.44, abs=0.1)


def test_fireball_standard_example():
    result = calculate_fireball(fireball_input())
    assert result.maximum_diameter_m == pytest.approx(577.5, abs=0.2)
    assert result.duration_s == pytest.approx(30.94, abs=0.03)
    assert result.fireball_center_height_m == result.maximum_diameter_m
    assert result.surface_emissive_power_kw_m2 == pytest.approx(520.0, rel=0.01)
    assert result.fatality_horizontal_radius_m == pytest.approx(566.0, rel=0.015)
    assert result.severe_injury_horizontal_radius_m == pytest.approx(1210.0, rel=0.015)
    assert result.minor_injury_horizontal_radius_m == pytest.approx(2210.0, rel=0.015)


def test_absolute_pressure_changes_radiative_fraction():
    low = calculate_fireball(fireball_input(source_absolute_pressure_pa_a=1_000_000.0))
    high = calculate_fireball(fireball_input(source_absolute_pressure_pa_a=2_000_000.0))
    assert high.radiative_fraction > low.radiative_fraction


def test_invalid_net_heat_and_zero_humidity_fail_closed():
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        fireball_input(heat_of_combustion_kj_kg=100.0, vaporization_heat_kj_kg=200.0)
    with pytest.raises(Module4CalculationError) as exc:
        calculate_fireball(fireball_input(relative_humidity_percent=0.0))
    assert exc.value.code == "model_domain_error"
