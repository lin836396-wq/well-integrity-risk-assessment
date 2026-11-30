from __future__ import annotations

import hashlib
import math
from pathlib import Path

import pytest

from modules.module4_fire_explosion import (
    FORMAL_TNO_DATASET_PATH,
    JetFireInputSnapshot,
    Module4CalculationError,
    TnoCurveDataset,
    VceGridCell,
    VceInputSnapshot,
    calculate_jet_fire,
    calculate_vce,
    dpbar_from_rbar,
    load_formal_tno_dataset,
    rbar_from_dpbar,
)


PROJECT_ROOT = Path(__file__).resolve().parents[3]
SOURCE_PDF = PROJECT_ROOT.parent / "01_项目技术文档/05_模块4_火灾爆炸后果/TNO参考资料/GBT_37243-2019.pdf"
EXPECTED_ASSET_SHA256 = "F080A565CF4FB966B1137765D18DC94089AFB19617F4BF5ED82284BD0813E5C3"
EXPECTED_SOURCE_SHA256 = "FAC5271D555147A898D9936A95ACFCAF1975A7B196933D0899D5EFAEC33599F9"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def direct_input(**changes) -> VceInputSnapshot:
    values = dict(
        scenario_id="VCE-FORMAL-A", explosion_source_id="EX-A",
        source_x_m=0.0, source_y_m=0.0, source_z_m=0.0,
        vs_method="direct_input", r0=10, ambient_pressure_pa_a=101325.0,
        direct_vs_m3=1600.0,
    )
    values.update(changes)
    return VceInputSnapshot(**values)


def grid_input() -> VceInputSnapshot:
    return VceInputSnapshot(
        scenario_id="VCE-FORMAL-B", explosion_source_id="EX-B",
        source_x_m=0.0, source_y_m=0.0, source_z_m=0.0,
        vs_method="grid_mass_concentration", r0=10, ambient_pressure_pa_a=101325.0,
        grid_cells=(VceGridCell(cell_id="CELL-001", cell_volume_m3=100.0, mass_concentration_kg_m3=0.05),),
        fuel_molar_mass_kg_mol=0.017, ambient_temperature_k=298.15,
        lfl_vol_percent=5.0, ufl_vol_percent=15.0,
    )


def test_formal_asset_loads_with_traceable_metadata():
    dataset = load_formal_tno_dataset()
    assert dataset.engineering_confirmed is True
    assert dataset.dataset_version == dataset.version == "tno_sachs_d1_gbt37243_2019_v1"
    assert dataset.source_standard.startswith("GB/T 37243-2019")
    assert dataset.source_page == "printed page 42, Figure D.1"
    assert dataset.source_sha256 == EXPECTED_SOURCE_SHA256
    assert sha256(SOURCE_PDF) == EXPECTED_SOURCE_SHA256


def test_formal_asset_has_complete_monotonic_r0_curves():
    dataset = load_formal_tno_dataset()
    assert [curve.r0 for curve in dataset.curves] == list(range(1, 11))
    assert [len(curve.points) for curve in dataset.curves] == [16, 18, 20, 22, 23, 24, 24, 24, 24, 24]
    for curve in dataset.curves:
        assert all(right.rbar > left.rbar for left, right in zip(curve.points, curve.points[1:]))
        assert all(right.dpbar <= left.dpbar for left, right in zip(curve.points, curve.points[1:]))


def test_formal_forward_and_reverse_log_log_interpolation():
    dataset = load_formal_tno_dataset()
    expected = 0.467 * 1.4**-1.58
    assert dpbar_from_rbar(dataset, 10, 1.4) == pytest.approx(expected, rel=2.0e-12)
    assert rbar_from_dpbar(dataset, 10, expected) == pytest.approx(1.4, rel=2.0e-12)


def test_formal_plateau_inverse_returns_documented_platform_start():
    dataset = load_formal_tno_dataset()
    assert dpbar_from_rbar(dataset, 5, 0.4) == 0.2
    assert rbar_from_dpbar(dataset, 5, 0.2) == 0.23


@pytest.mark.parametrize("r0,rbar,expected", [
    (1, 3.0, 0.00640 * 3.0**-0.97),
    (5, 3.0, 0.117 * 3.0**-0.99),
    (8, 3.0, 0.318 * 3.0**-1.13),
    (10, 3.0, 0.318 * 3.0**-1.13),
])
def test_representative_strength_levels_match_independent_power_segments(r0, rbar, expected):
    assert dpbar_from_rbar(load_formal_tno_dataset(), r0, rbar) == pytest.approx(expected, rel=2.0e-12)


def test_curve_boundaries_are_available_but_extrapolation_is_prohibited():
    dataset = load_formal_tno_dataset()
    for curve in dataset.curves:
        assert dpbar_from_rbar(dataset, curve.r0, curve.points[0].rbar) == curve.points[0].dpbar
        assert dpbar_from_rbar(dataset, curve.r0, curve.points[-1].rbar) == curve.points[-1].dpbar
        with pytest.raises(Module4CalculationError, match="extrapolation"):
            dpbar_from_rbar(dataset, curve.r0, math.nextafter(curve.points[0].rbar, 0.0))


def test_engineering_confirmation_flag_cannot_be_bypassed():
    dataset = load_formal_tno_dataset()
    unconfirmed = TnoCurveDataset.model_validate({**dataset.model_dump(mode="python"), "engineering_confirmed": False})
    with pytest.raises(Module4CalculationError) as exc:
        calculate_vce(direct_input(), unconfirmed)
    assert exc.value.code == "tno_dataset_not_engineering_confirmed"


def test_direct_vs_formal_reference_radii():
    result = calculate_vce(direct_input(), load_formal_tno_dataset())
    assert result.combustion_energy_j == 5.60e9
    assert result.sachs_length_scale_m == pytest.approx(38.091125470992026, rel=1.0e-14)
    assert result.minor_injury_radius_m == pytest.approx(65.16286123591242, rel=1.0e-12)
    assert result.severe_injury_radius_m == pytest.approx(51.47991626233906, rel=1.0e-12)
    assert result.fatality_radius_m == pytest.approx(37.47280299509625, rel=1.0e-12)


def test_grid_path_formal_reference_radii():
    result = calculate_vce(grid_input(), load_formal_tno_dataset())
    assert result.cell_results[0].volume_fraction_percent == pytest.approx(7.195706969717096, rel=1.0e-14)
    assert result.flammable_volume_m3 == 100.0
    assert result.combustion_energy_j == 3.50e8
    assert result.sachs_length_scale_m == pytest.approx(15.116473160826358, rel=1.0e-14)
    assert result.minor_injury_radius_m == pytest.approx(25.8598986187863, rel=1.0e-12)
    assert result.severe_injury_radius_m == pytest.approx(20.429818307517966, rel=1.0e-12)
    assert result.fatality_radius_m == pytest.approx(14.871091723653223, rel=1.0e-12)


def test_formal_damage_distances_are_monotonic():
    for snapshot in (direct_input(), grid_input()):
        result = calculate_vce(snapshot, load_formal_tno_dataset())
        assert result.minor_injury_radius_m >= result.severe_injury_radius_m >= result.fatality_radius_m


def test_formal_asset_sha256_is_stable():
    assert sha256(FORMAL_TNO_DATASET_PATH) == EXPECTED_ASSET_SHA256


def test_horizontal_jet_fire_spatial_contract_retains_both_reference_frames():
    snapshot = JetFireInputSnapshot(
        scenario_id="JF-SPATIAL", source_x_m=100.0, source_y_m=200.0, source_z_m=2.0,
        fuel_name="含硫天然气", ch4_mole_percent=90.0, h2s_mole_percent=10.0,
        mass_flow_rate_kg_s=1.0, jet_direction="horizontal",
        heat_of_combustion_kj_kg=50000.0, radiative_fraction=0.15,
        jet_azimuth_deg_clockwise_from_positive_y=90.0,
        max_calculation_distance_m=500.0,
    )
    result = calculate_jet_fire(snapshot)
    assert snapshot.jet_azimuth_deg_clockwise_from_positive_y == 90.0
    assert result.equivalent_source_x_m > snapshot.source_x_m
    assert result.equivalent_source_y_m == pytest.approx(snapshot.source_y_m, abs=1.0e-12)
    assert result.minor_injury_distance_from_leak_m > result.minor_injury_distance_from_source_m

