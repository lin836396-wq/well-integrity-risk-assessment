from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from modules.module4_fire_explosion import (
    Module4CalculationError, TnoCurve, TnoCurveDataset, TnoPoint,
    VceGridCell, VceInputSnapshot, calculate_vce, dpbar_from_rbar, rbar_from_dpbar,
)
from modules.module4_fire_explosion.vce import mass_concentration_to_volume_percent


def direct_input(**changes):
    values = dict(
        scenario_id="SCN-001", explosion_source_id="EX-001",
        source_x_m=10.0, source_y_m=5.0, source_z_m=1.5,
        vs_method="direct_input", r0=10, ambient_pressure_pa_a=101325.0,
        direct_vs_m3=1600.0,
    )
    values.update(changes)
    return VceInputSnapshot(**values)


def grid_input(**changes):
    values = dict(
        scenario_id="SCN-001", explosion_source_id="EX-001",
        source_x_m=10.0, source_y_m=5.0, source_z_m=1.5,
        vs_method="grid_mass_concentration", r0=10, ambient_pressure_pa_a=101325.0,
        grid_cells=(VceGridCell(cell_id="CELL-001", cell_volume_m3=100.0, mass_concentration_kg_m3=0.05),),
        fuel_molar_mass_kg_mol=0.017, ambient_temperature_k=298.15,
        lfl_vol_percent=5.0, ufl_vol_percent=15.0,
    )
    values.update(changes)
    return VceInputSnapshot(**values)


def test_mass_concentration_conversion_and_inclusive_flammable_limits(confirmed_tno_dataset):
    value = mass_concentration_to_volume_percent(0.05, 298.15, 0.017, 101325.0)
    assert value == pytest.approx(7.195, abs=0.002)
    cm_at_lfl = 5.0 * 0.017 * 101325.0 / (100.0 * 8.31446261815324 * 298.15)
    snap = grid_input(grid_cells=(VceGridCell(cell_id="LFL", cell_volume_m3=2.0, mass_concentration_kg_m3=cm_at_lfl),))
    result = calculate_vce(snap, confirmed_tno_dataset)
    assert result.cell_results[0].volume_fraction_percent == pytest.approx(5.0, rel=1e-14)
    assert result.cell_results[0].flammable is True
    assert result.flammable_volume_m3 == 2.0


def test_energy_and_sachs_scales(confirmed_tno_dataset):
    direct = calculate_vce(direct_input(), confirmed_tno_dataset)
    grid = calculate_vce(grid_input(), confirmed_tno_dataset)
    assert direct.combustion_energy_j == pytest.approx(5.60e9)
    assert direct.sachs_length_scale_m == pytest.approx(38.09, abs=0.02)
    assert grid.cell_results[0].volume_fraction_percent == pytest.approx(7.195, abs=0.002)
    assert grid.cell_results[0].flammable is True
    assert grid.flammable_volume_m3 == 100.0
    assert grid.combustion_energy_j == pytest.approx(3.50e8)
    assert grid.sachs_length_scale_m == pytest.approx(15.12, abs=0.02)


def test_forward_and_reverse_log_log_interpolation(confirmed_tno_dataset):
    root2 = math.sqrt(2.0)
    assert dpbar_from_rbar(confirmed_tno_dataset, 5, root2) == pytest.approx(1.0 / root2, rel=1e-14)
    assert rbar_from_dpbar(confirmed_tno_dataset, 5, 1.0 / root2) == pytest.approx(root2, rel=1e-14)


def test_plateau_inverse_returns_platform_start():
    curves = []
    for r0 in range(1, 11):
        points = (TnoPoint(rbar=1.0, dpbar=1.0), TnoPoint(rbar=2.0, dpbar=0.5),
                  TnoPoint(rbar=3.0, dpbar=0.5), TnoPoint(rbar=6.0, dpbar=0.25))
        curves.append(TnoCurve(r0=r0, points=points))
    data = TnoCurveDataset(model="TNO_Sachs_D1", version="plateau_fixture",
                           engineering_confirmed=True, curves=tuple(curves))
    assert dpbar_from_rbar(data, 1, 2.5) == 0.5
    assert rbar_from_dpbar(data, 1, 0.5) == 2.0


def test_extrapolation_is_prohibited(confirmed_tno_dataset):
    with pytest.raises(Module4CalculationError) as exc:
        dpbar_from_rbar(confirmed_tno_dataset, 1, 0.5)
    assert exc.value.code == "tno_query_out_of_range"
    with pytest.raises(Module4CalculationError):
        rbar_from_dpbar(confirmed_tno_dataset, 1, 0.01)


def test_unconfirmed_dataset_rejected_for_engineering_use(confirmed_tno_dataset):
    unconfirmed = TnoCurveDataset.model_validate({**confirmed_tno_dataset.model_dump(), "engineering_confirmed": False})
    with pytest.raises(Module4CalculationError) as exc:
        calculate_vce(direct_input(), unconfirmed)
    assert exc.value.code == "tno_dataset_not_engineering_confirmed"
    # Explicit non-engineering use remains available for interpolation-engine tests.
    assert dpbar_from_rbar(unconfirmed, 1, 2.0, engineering_use=False) == 0.5


def test_dataset_completeness_and_curve_monotonicity():
    curves = tuple(TnoCurve(r0=i, points=(TnoPoint(rbar=1.0, dpbar=1.0), TnoPoint(rbar=2.0, dpbar=0.5))) for i in range(1, 10))
    with pytest.raises(ValidationError):
        TnoCurveDataset(model="TNO_Sachs_D1", version="missing", engineering_confirmed=True, curves=curves)
    with pytest.raises(ValidationError):
        TnoCurve(r0=1, points=(TnoPoint(rbar=2.0, dpbar=0.5), TnoPoint(rbar=1.0, dpbar=0.4)))
    with pytest.raises(ValidationError):
        TnoCurve(r0=1, points=(TnoPoint(rbar=1.0, dpbar=0.5), TnoPoint(rbar=2.0, dpbar=0.6)))


def test_no_flammable_volume_is_failure_not_zero_result(confirmed_tno_dataset):
    cell = VceGridCell(cell_id="LEAN", cell_volume_m3=100.0, mass_concentration_kg_m3=0.0)
    with pytest.raises(Module4CalculationError) as exc:
        calculate_vce(grid_input(grid_cells=(cell,)), confirmed_tno_dataset)
    assert exc.value.code == "no_flammable_volume"


def test_vce_damage_distances_are_monotonic(confirmed_tno_dataset):
    result = calculate_vce(direct_input(), confirmed_tno_dataset)
    assert result.minor_injury_radius_m >= result.severe_injury_radius_m >= result.fatality_radius_m
