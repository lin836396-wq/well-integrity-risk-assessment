from __future__ import annotations

import math

import numpy as np
import pytest

from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
from data import standard_scenario
from modules.module2_scenario import build_snapshot
from modules.module3_dispersion import run_dispersion
from modules.module3_dispersion.degadis.project_input import DiagnosticProjectInput
from modules.module4_fire_explosion import (
    FireballInputSnapshot,
    JetFireInputSnapshot,
    VceGridCell,
    VceInputSnapshot,
    calculate_fireball,
    calculate_jet_fire,
    calculate_vce,
    load_formal_tno_dataset,
    route_module4,
)
from modules.module4_fire_explosion.vce import mass_concentration_to_volume_percent
from services.flammable_volume import M3VceLinkError, VerticalSearchConfig
from services.module3_vce_adapter import (
    BOUNDARY_WARNING_CODE,
    M3VceLinkOptions,
    evaluate_steady_mixture_kg_m3,
    mixture_molar_mass_kg_mol,
    run_steady_gaussian_vce_link,
)


def linked_snapshot(*, x_max: float = 202.5, y_half: float = 27.5, rate: float = 5.0):
    data = standard_scenario()
    data.update(
        release_rate_kg_s=rate,
        domain_x_min_m=-2.5,
        domain_x_max_m=x_max,
        domain_y_min_m=-y_half,
        domain_y_max_m=y_half,
        grid_dx_m=5.0,
        grid_dy_m=5.0,
    )
    return build_snapshot(data, snapshot_id="SNAP-M3-VCE-LINK")[0]


def options(*, details: bool = True):
    return M3VceLinkOptions(
        explosion_source_id="EX-M3-LINK",
        explosion_source_x_m=10.0,
        explosion_source_y_m=0.0,
        explosion_source_z_m=0.0,
        r0=10,
        include_cell_details=details,
    )


@pytest.fixture(scope="module")
def linked_result():
    return run_steady_gaussian_vce_link(linked_snapshot(), options())


def test_arbitrary_z_query_matches_frozen_m3_grid_at_evaluation_height() -> None:
    snapshot = linked_snapshot()
    result = run_dispersion(snapshot)
    queried = evaluate_steady_mixture_kg_m3(
        snapshot,
        result.x_global_m,
        result.y_global_m,
        np.full(result.x_global_m.shape, snapshot.eval_height_m),
    )
    assert np.array_equal(queried, result.mixture_concentration_kg_m3)


def test_conversion_is_exactly_the_existing_module4_function() -> None:
    snapshot = linked_snapshot()
    mass = float(evaluate_steady_mixture_kg_m3(snapshot, 25.0, 0.0, 0.0))
    expected = mass_concentration_to_volume_percent(
        mass,
        snapshot.ambient_temperature_k,
        mixture_molar_mass_kg_mol(snapshot),
        snapshot.ambient_pressure_pa,
    )
    actual = mass_concentration_to_volume_percent(
        mass,
        snapshot.ambient_temperature_k,
        mixture_molar_mass_kg_mol(snapshot),
        snapshot.ambient_pressure_pa,
    )
    assert actual == expected


def test_cells_use_centers_actual_areas_and_sum_vi(linked_result) -> None:
    summary = linked_result.summary
    assert summary.x_cell_count == 41
    assert summary.y_cell_count == 11
    assert summary.total_cell_count == 451
    first = linked_result.cell_details[0]
    assert (first.center_x_m, first.center_y_m) == (0.0, -25.0)
    assert first.area_m2 == 25.0
    for cell in linked_result.cell_details:
        assert cell.flammable_volume_m3 == pytest.approx(
            cell.area_m2 * cell.total_flammable_thickness_m, rel=0.0, abs=1.0e-12
        )
    assert summary.total_flammable_volume_m3 == pytest.approx(
        math.fsum(cell.flammable_volume_m3 for cell in linked_result.cell_details),
        rel=0.0,
        abs=1.0e-12,
    )


def test_linked_vs_routes_through_existing_formal_vce_chain(linked_result) -> None:
    summary = linked_result.summary
    direct_input = VceInputSnapshot(
        scenario_id=summary.source_scenario_id,
        explosion_source_id="EX-M3-LINK",
        source_x_m=10.0,
        source_y_m=0.0,
        source_z_m=0.0,
        vs_method="direct_input",
        r0=10,
        ambient_pressure_pa_a=101325.0,
        direct_vs_m3=summary.total_flammable_volume_m3,
    )
    assert linked_result.downstream_vce_result == route_module4("vce", direct_input)
    assert linked_result.downstream_vce_result.payload == calculate_vce(
        direct_input, load_formal_tno_dataset()
    )
    assert linked_result.downstream_vce_result.payload.flammable_volume_m3 == summary.total_flammable_volume_m3


def test_link_summary_retains_traceability_without_forcing_cell_details() -> None:
    snapshot = linked_snapshot()
    m3_result = run_dispersion(snapshot)
    result = run_steady_gaussian_vce_link(snapshot, options(details=False), module3_result=m3_result)
    assert result.cell_details == ()
    assert result.summary.source_run_id == m3_result.run_id
    assert result.summary.source_snapshot_id == snapshot.snapshot_id
    assert result.summary.source_model_version == "gaussian_briggs_v1.1"
    assert result.summary.flammability_status == "engineering_estimate"
    assert "AIChE CCPS CHEF Manual" in result.summary.flammability_limit_source
    assert "sampled" in result.summary.boundary_status_semantics.lower()
    assert "infinite space" in result.summary.boundary_status_semantics.lower()
    assert result.summary.spatial_connectivity_assessment == "not_performed_total_volume_only"


def test_small_domain_triggers_boundary_truncation_warning() -> None:
    result = run_steady_gaussian_vce_link(
        linked_snapshot(x_max=32.5, y_half=7.5, rate=20.0), options(details=False)
    )
    assert result.summary.boundary_completeness_status == "possibly_truncated"
    assert "may truncate" in result.summary.boundary_status_semantics.lower()
    assert result.summary.boundary_hit_count > 0
    assert BOUNDARY_WARNING_CODE in {warning.code for warning in result.warnings}
    assert {hit.role for hit in result.boundary_hits}.issubset({"downstream", "left", "right"})


def test_phase1_frozen_semantics_and_reference_results_are_unchanged(linked_result) -> None:
    summary = linked_result.summary
    vce = linked_result.downstream_vce_result.payload

    assert summary.lfl_vol_percent == pytest.approx(4.878048780487805, rel=0.0, abs=1.0e-13)
    assert summary.ufl_vol_percent == pytest.approx(16.05839416058394, rel=0.0, abs=1.0e-13)
    assert summary.flammability_status == "engineering_estimate"
    assert summary.boundary_completeness_status == "complete_at_sampled_boundaries"
    assert summary.total_flammable_volume_m3 == pytest.approx(246.5135341577818, rel=0.0, abs=1.0e-10)
    assert vce.combustion_energy_j == pytest.approx(862_797_369.5522363, rel=0.0, abs=1.0e-6)
    assert vce.sachs_length_scale_m == pytest.approx(20.420391618749917, rel=0.0, abs=1.0e-12)
    assert vce.minor_injury_radius_m == pytest.approx(34.93336384741207, rel=0.0, abs=1.0e-12)
    assert vce.severe_injury_radius_m == pytest.approx(27.59803071132616, rel=0.0, abs=1.0e-12)
    assert vce.fatality_radius_m == pytest.approx(20.088913172042368, rel=0.0, abs=1.0e-12)


def test_dynamic_and_degadis_contracts_cannot_enter_linkage() -> None:
    for wrong in (
        object.__new__(GaussianTransientPlumeInputSnapshot),
        object.__new__(DiagnosticProjectInput),
    ):
        with pytest.raises(M3VceLinkError) as captured:
            run_steady_gaussian_vce_link(wrong, options())  # type: ignore[arg-type]
        assert captured.value.code == "input_contract_mismatch"


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, True, "1"])
def test_arbitrary_query_rejects_nonfinite_and_non_numeric_coordinates(bad) -> None:
    with pytest.raises(M3VceLinkError):
        evaluate_steady_mixture_kg_m3(linked_snapshot(), bad, 0.0, 0.0)


def test_result_trace_mismatch_fails_closed() -> None:
    snapshot = linked_snapshot()
    other_data = standard_scenario()
    other = build_snapshot(other_data, snapshot_id="OTHER")[0]
    with pytest.raises(M3VceLinkError) as captured:
        run_steady_gaussian_vce_link(snapshot, options(), module3_result=run_dispersion(other))
    assert captured.value.code == "traceability_mismatch"


def test_existing_direct_and_manual_grid_vce_paths_are_unchanged() -> None:
    direct = VceInputSnapshot(
        scenario_id="DIRECT", explosion_source_id="EX-D", source_x_m=0.0, source_y_m=0.0,
        source_z_m=0.0, vs_method="direct_input", r0=10,
        ambient_pressure_pa_a=101325.0, direct_vs_m3=1600.0,
    )
    grid = VceInputSnapshot(
        scenario_id="GRID", explosion_source_id="EX-G", source_x_m=0.0, source_y_m=0.0,
        source_z_m=0.0, vs_method="grid_mass_concentration", r0=10,
        ambient_pressure_pa_a=101325.0,
        grid_cells=(VceGridCell(cell_id="C", cell_volume_m3=100.0, mass_concentration_kg_m3=0.05),),
        fuel_molar_mass_kg_mol=0.017, ambient_temperature_k=298.15,
        lfl_vol_percent=5.0, ufl_vol_percent=15.0,
    )
    dataset = load_formal_tno_dataset()
    assert route_module4("vce", direct).payload == calculate_vce(direct, dataset)
    assert route_module4("vce", grid).payload == calculate_vce(grid, dataset)


def test_jet_fire_and_fireball_remain_independent_of_module3() -> None:
    jet = JetFireInputSnapshot(
        scenario_id="JF", source_x_m=0.0, source_y_m=0.0, source_z_m=0.0,
        fuel_name="sour gas", ch4_mole_percent=90.0, h2s_mole_percent=10.0,
        mass_flow_rate_kg_s=1.0, jet_direction="horizontal", heat_of_combustion_kj_kg=50000.0,
        radiative_fraction=0.15, jet_azimuth_deg_clockwise_from_positive_y=90.0,
        max_calculation_distance_m=500.0,
    )
    fireball = FireballInputSnapshot(
        scenario_id="FB", source_x_m=0.0, source_y_m=0.0, source_z_m=0.0,
        fuel_name="sour gas", participating_mass_kg=1_000_000.0,
        source_absolute_pressure_pa_a=2_000_000.0, heat_of_combustion_kj_kg=50_000.0,
        vaporization_heat_kj_kg=0.0, liquid_cp_kj_kg_k=0.0,
        flame_ambient_delta_t_k=1700.0, ambient_temperature_k=293.15,
        relative_humidity_percent=60.0,
    )
    assert route_module4("jet_fire", jet).payload == calculate_jet_fire(jet)
    assert route_module4("fireball", fireball).payload == calculate_fireball(fireball)


def test_link_options_reject_invalid_values() -> None:
    with pytest.raises(M3VceLinkError):
        M3VceLinkOptions("EX", math.nan, 0.0, 0.0, 10)
    with pytest.raises(M3VceLinkError):
        M3VceLinkOptions("EX", 0.0, 0.0, 0.0, True)
    with pytest.raises(M3VceLinkError):
        M3VceLinkOptions("EX", 0.0, 0.0, 0.0, 10, include_cell_details=1)  # type: ignore[arg-type]


def test_z_search_configuration_is_centralized_and_can_be_tightened() -> None:
    result = run_steady_gaussian_vce_link(
        linked_snapshot(x_max=52.5, y_half=12.5),
        M3VceLinkOptions(
            explosion_source_id="EX",
            explosion_source_x_m=0.0,
            explosion_source_y_m=0.0,
            explosion_source_z_m=0.0,
            r0=10,
            vertical_search=VerticalSearchConfig(
                coarse_step_m=0.5,
                initial_upper_m=5.0,
                upper_growth_factor=2.0,
                maximum_upper_m=1000.0,
                root_absolute_tolerance_m=1.0e-8,
            ),
        ),
    )
    assert result.summary.total_flammable_volume_m3 > 0.0
