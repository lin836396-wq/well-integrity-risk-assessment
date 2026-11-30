from __future__ import annotations

import json
import math

import pytest
from pydantic import ValidationError

from modules.module4_fire_explosion import FireballInputSnapshot, JetFireInputSnapshot, VceGridCell, VceInputSnapshot


def vertical_input(**changes):
    values = dict(
        scenario_id="JF-001", source_x_m=10.0, source_y_m=20.0, source_z_m=0.0,
        fuel_name="含硫天然气", ch4_mole_percent=90.0, h2s_mole_percent=10.0,
        mass_flow_rate_kg_s=1.0, jet_direction="vertical", nozzle_diameter_m=0.020,
        heat_of_combustion_kj_kg=50000.0, radiative_fraction=0.15,
        air_molar_mass_g_mol=29.0, jet_temperature_k=298.15,
        flame_temperature_k=2200.0, fuel_molar_coefficient=0.0972,
        stoichiometric_parameter=1.0, ambient_temperature_k=298.15,
        relative_humidity_percent=70.0, max_calculation_distance_m=500.0,
    )
    values.update(changes)
    return JetFireInputSnapshot(**values)


def fireball_input(**changes):
    values = dict(
        scenario_id="FB-001", source_x_m=1.0, source_y_m=2.0, source_z_m=0.0,
        fuel_name="含硫天然气", participating_mass_kg=1_000_000.0,
        source_absolute_pressure_pa_a=2_000_000.0,
        heat_of_combustion_kj_kg=50_000.0, vaporization_heat_kj_kg=0.0,
        liquid_cp_kj_kg_k=0.0, flame_ambient_delta_t_k=1700.0,
        ambient_temperature_k=293.15, relative_humidity_percent=60.0,
    )
    values.update(changes)
    return FireballInputSnapshot(**values)


def test_snapshot_is_frozen_forbids_extra_and_roundtrips_utf8(tmp_path):
    snapshot = vertical_input()
    with pytest.raises(ValidationError):
        vertical_input(unknown_field=1)
    with pytest.raises(ValidationError):
        snapshot.scenario_id = "changed"
    path = snapshot.to_json_file(tmp_path / "喷射火输入.json")
    assert "含硫天然气" in path.read_text(encoding="utf-8")
    assert JetFireInputSnapshot.from_json_file(path) == snapshot


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, True, "1.0"])
def test_numeric_contract_fails_closed(bad):
    with pytest.raises(ValidationError):
        vertical_input(mass_flow_rate_kg_s=bad)


def test_composition_not_silently_normalized():
    with pytest.raises(ValidationError) as exc:
        vertical_input(ch4_mole_percent=80.0)
    assert "composition" in str(exc.value)


def test_horizontal_requires_azimuth_but_not_vertical_only_fields():
    snapshot = vertical_input(
        jet_direction="horizontal", nozzle_diameter_m=None, jet_temperature_k=None,
        flame_temperature_k=None, fuel_molar_coefficient=None,
        stoichiometric_parameter=None, ambient_temperature_k=None,
        relative_humidity_percent=None, jet_azimuth_deg_clockwise_from_positive_y=45.0,
    )
    assert snapshot.jet_direction == "horizontal"
    with pytest.raises(ValidationError):
        vertical_input(jet_direction="horizontal", jet_azimuth_deg_clockwise_from_positive_y=None)


def test_fireball_mass_is_direct_and_hf_is_not_an_input():
    snapshot = fireball_input()
    assert snapshot.participating_mass_kg == 1_000_000.0
    with pytest.raises(ValidationError):
        fireball_input(fireball_center_height_m=100.0)


def test_vce_conditional_fields_and_r0_strictness():
    direct = VceInputSnapshot(
        scenario_id="VCE-1", explosion_source_id="EX-1", source_x_m=0.0,
        source_y_m=0.0, source_z_m=1.5, vs_method="direct_input", r0=10,
        ambient_pressure_pa_a=101325.0, direct_vs_m3=1600.0,
    )
    assert direct.direct_vs_m3 == 1600.0
    for bad in (True, 1.0, "1", 0, 11):
        with pytest.raises(ValidationError):
            VceInputSnapshot.model_validate({**direct.model_dump(), "r0": bad})
    with pytest.raises(ValidationError):
        VceInputSnapshot.model_validate({**direct.model_dump(), "vs_method": "grid_mass_concentration", "grid_cells": []})


def test_lfl_must_be_below_ufl():
    with pytest.raises(ValidationError):
        VceInputSnapshot(
            scenario_id="VCE-2", explosion_source_id="EX-2", source_x_m=0.0,
            source_y_m=0.0, source_z_m=0.0, vs_method="grid_mass_concentration",
            r0=1, ambient_pressure_pa_a=101325.0,
            grid_cells=(VceGridCell(cell_id="C1", cell_volume_m3=100.0, mass_concentration_kg_m3=0.05),),
            fuel_molar_mass_kg_mol=0.017, ambient_temperature_k=298.15,
            lfl_vol_percent=15.0, ufl_vol_percent=5.0,
        )
