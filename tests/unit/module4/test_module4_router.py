from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest
from pydantic import ValidationError

from modules.module4_fire_explosion import (
    FireballInputSnapshot,
    JetFireInputSnapshot,
    Module4CalculationError,
    Module4RoutingError,
    TnoCurveDataset,
    VceGridCell,
    VceInputSnapshot,
    calculate_fireball,
    calculate_jet_fire,
    calculate_vce,
    load_formal_tno_dataset,
    route_module4,
)


def jet_input(direction: str = "vertical") -> JetFireInputSnapshot:
    values = dict(
        scenario_id=f"JF-{direction}",
        source_x_m=100.0,
        source_y_m=200.0,
        source_z_m=2.0,
        fuel_name="含硫天然气",
        ch4_mole_percent=90.0,
        h2s_mole_percent=10.0,
        mass_flow_rate_kg_s=1.0,
        jet_direction=direction,
        nozzle_diameter_m=0.020,
        heat_of_combustion_kj_kg=50000.0,
        radiative_fraction=0.15,
        air_molar_mass_g_mol=29.0,
        jet_temperature_k=298.15,
        flame_temperature_k=2200.0,
        fuel_molar_coefficient=0.0972,
        stoichiometric_parameter=1.0,
        ambient_temperature_k=298.15,
        relative_humidity_percent=70.0,
        max_calculation_distance_m=500.0,
    )
    if direction == "horizontal":
        values.update(
            nozzle_diameter_m=None,
            jet_temperature_k=None,
            flame_temperature_k=None,
            fuel_molar_coefficient=None,
            stoichiometric_parameter=None,
            ambient_temperature_k=None,
            relative_humidity_percent=None,
            jet_azimuth_deg_clockwise_from_positive_y=90.0,
        )
    return JetFireInputSnapshot(**values)


def fireball_input() -> FireballInputSnapshot:
    return FireballInputSnapshot(
        scenario_id="FB-route",
        source_x_m=10.0,
        source_y_m=5.0,
        source_z_m=0.0,
        fuel_name="含硫天然气",
        participating_mass_kg=1_000_000.0,
        source_absolute_pressure_pa_a=2_000_000.0,
        heat_of_combustion_kj_kg=50_000.0,
        vaporization_heat_kj_kg=0.0,
        liquid_cp_kj_kg_k=0.0,
        flame_ambient_delta_t_k=1700.0,
        ambient_temperature_k=293.15,
        relative_humidity_percent=60.0,
    )


def direct_vce_input() -> VceInputSnapshot:
    return VceInputSnapshot(
        scenario_id="VCE-route-direct",
        explosion_source_id="EX-direct",
        source_x_m=10.0,
        source_y_m=5.0,
        source_z_m=1.5,
        vs_method="direct_input",
        r0=10,
        ambient_pressure_pa_a=101325.0,
        direct_vs_m3=1600.0,
    )


def grid_vce_input() -> VceInputSnapshot:
    return VceInputSnapshot(
        scenario_id="VCE-route-grid",
        explosion_source_id="EX-grid",
        source_x_m=10.0,
        source_y_m=5.0,
        source_z_m=1.5,
        vs_method="grid_mass_concentration",
        r0=10,
        ambient_pressure_pa_a=101325.0,
        grid_cells=(
            VceGridCell(
                cell_id="CELL-001",
                cell_volume_m3=100.0,
                mass_concentration_kg_m3=0.05,
            ),
        ),
        fuel_molar_mass_kg_mol=0.017,
        ambient_temperature_k=298.15,
        lfl_vol_percent=5.0,
        ufl_vol_percent=15.0,
    )


@pytest.mark.parametrize("direction", ["vertical", "horizontal"])
def test_jet_fire_route_equals_direct_call(direction):
    snapshot = jet_input(direction)
    routed = route_module4("jet_fire", snapshot)
    assert routed.payload == calculate_jet_fire(snapshot)
    assert routed.scenario_id == snapshot.scenario_id
    assert routed.input_schema_version == snapshot.input_schema_version
    assert routed.model_version == snapshot.model_version


def test_horizontal_route_retains_spatial_contract_and_azimuth():
    snapshot = jet_input("horizontal")
    routed = route_module4("jet_fire", snapshot)
    result = routed.payload
    assert (result.source_x_m, result.source_y_m, result.source_z_m) == (
        snapshot.source_x_m,
        snapshot.source_y_m,
        snapshot.source_z_m,
    )
    assert result.equivalent_source_x_m > snapshot.source_x_m
    assert result.equivalent_source_y_m == pytest.approx(snapshot.source_y_m, abs=1.0e-12)
    assert result.minor_injury_distance_from_leak_m > result.minor_injury_distance_from_source_m
    assert ("jet_azimuth_deg_clockwise_from_positive_y", "90.0") in routed.traceability


def test_fireball_route_equals_direct_call():
    snapshot = fireball_input()
    routed = route_module4("fireball", snapshot)
    assert routed.payload == calculate_fireball(snapshot)
    assert routed.scenario_id == snapshot.scenario_id
    assert routed.input_schema_version == snapshot.input_schema_version
    assert routed.model_version == snapshot.model_version


@pytest.mark.parametrize("factory", [direct_vce_input, grid_vce_input])
def test_vce_routes_equal_direct_formal_tno_call(factory):
    snapshot = factory()
    direct = calculate_vce(snapshot, load_formal_tno_dataset())
    routed = route_module4("vce", snapshot)
    assert routed.payload == direct
    assert routed.payload.tno_dataset_version == "tno_sachs_d1_gbt37243_2019_v1"
    assert routed.scenario_id == snapshot.scenario_id
    assert routed.input_schema_version == snapshot.input_schema_version
    assert routed.model_version == snapshot.model_version


def test_route_envelope_is_frozen_and_preserves_strong_payload():
    routed = route_module4("fireball", fireball_input())
    assert type(routed.payload) is type(calculate_fireball(fireball_input()))
    assert routed.calculation_status == "success"
    assert routed.warnings == ()
    with pytest.raises(FrozenInstanceError):
        routed.model_type = "vce"


@pytest.mark.parametrize("bad", ["unknown", "JET_FIRE", "", None, True, 1])
def test_unknown_or_non_string_model_type_fails_closed(bad):
    with pytest.raises(Module4RoutingError) as exc:
        route_module4(bad, jet_input())
    assert exc.value.code in {"model_type_unknown", "model_type_type_invalid"}


@pytest.mark.parametrize(
    "model_type,snapshot,expected",
    [
        ("jet_fire", fireball_input(), "JetFireInputSnapshot"),
        ("fireball", direct_vce_input(), "FireballInputSnapshot"),
        ("vce", jet_input(), "VceInputSnapshot"),
        ("vce", {}, "VceInputSnapshot"),
    ],
)
def test_model_type_contract_mismatch_fails_without_fallback(model_type, snapshot, expected):
    with pytest.raises(Module4RoutingError) as exc:
        route_module4(model_type, snapshot)
    assert exc.value.code == "input_contract_mismatch"
    assert exc.value.expected == expected


def test_invalid_enum_and_extra_field_fail_before_routing():
    base = jet_input().model_dump(mode="python")
    with pytest.raises(ValidationError):
        JetFireInputSnapshot.model_validate({**base, "jet_direction": "diagonal"})
    with pytest.raises(ValidationError):
        JetFireInputSnapshot.model_validate({**base, "unexpected": 1})


def test_formal_tno_confirmation_protection_is_not_bypassed(monkeypatch):
    from modules.module4_fire_explosion import router

    dataset = load_formal_tno_dataset()
    unconfirmed = TnoCurveDataset.model_validate(
        {**dataset.model_dump(mode="python"), "engineering_confirmed": False}
    )
    monkeypatch.setattr(router, "load_formal_tno_dataset", lambda: unconfirmed)
    with pytest.raises(Module4CalculationError) as exc:
        route_module4("vce", direct_vce_input())
    assert exc.value.code == "tno_dataset_not_engineering_confirmed"


def test_downstream_failure_is_propagated_not_returned_as_success():
    invalid_domain = fireball_input().model_copy(update={"relative_humidity_percent": 0.0})
    with pytest.raises(Module4CalculationError) as exc:
        route_module4("fireball", invalid_domain)
    assert exc.value.code == "model_domain_error"
