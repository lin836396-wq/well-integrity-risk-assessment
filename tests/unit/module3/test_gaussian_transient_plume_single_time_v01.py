from __future__ import annotations

import ast
import json
import math
from pathlib import Path

import numpy as np
import pytest

from contracts.gaussian_transient_plume_input import (
    GaussianTransientPlumeInputSnapshot,
)
from contracts.m3_input import M3InputSnapshot
from modules.module3_dispersion.gaussian_transient_plume import (
    PropagationState,
    ValueStatus,
    evaluate_transient_plume_field,
    evaluate_transient_plume_point,
    evaluate_transient_plume_points,
    evaluate_transient_receptors_at_time,
    propagation_envelope,
)
from modules.module3_dispersion.kernel import (
    gaussian_mixture_concentration,
    run_dispersion,
    sigma_y_z,
    transform_to_wind_coordinates,
)


FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "contracts"
    / "data"
    / "gaussian_transient_plume_doc_v03.json"
)


def raw(**updates):
    value = json.loads(FIXTURE.read_text(encoding="utf-8"))
    value.update(updates)
    return value


def snapshot(**updates):
    return GaussianTransientPlumeInputSnapshot.model_validate(raw(**updates))


def independent_formula(data, x_downwind, y_crosswind, z):
    sy, sz = sigma_y_z(
        np.asarray([x_downwind], dtype=float),
        data.surface_category,
        data.stability_class,
    )
    sy = float(sy[0])
    sz = float(sz[0])
    u = math.hypot(data.wind_x_m_s, data.wind_y_m_s)
    direct = math.exp(-((z - data.source_height_m) ** 2) / (2.0 * sz**2))
    mirror = math.exp(-((z + data.source_height_m) ** 2) / (2.0 * sz**2))
    expected = (
        data.release_rate_kg_s
        / (2.0 * math.pi * u * sy * sz)
        * math.exp(-(y_crosswind**2) / (2.0 * sy**2))
        * (direct + mirror)
    )
    return expected, direct, mirror, sy, sz


@pytest.mark.parametrize(
    "query,x,state,value_status,expected",
    [
        (4.0, 100.0, PropagationState.BEFORE_RELEASE, ValueStatus.EXACT_ZERO, 0.0),
        (4.0, -100.0, PropagationState.BEFORE_RELEASE, ValueStatus.EXACT_ZERO, 0.0),
        (5.0, 1.0, PropagationState.FRONT_NOT_ARRIVED, ValueStatus.EXACT_ZERO, 0.0),
        (55.0, -1.0, PropagationState.UPWIND_OR_SOURCE_ZONE, ValueStatus.EXACT_ZERO, 0.0),
        (55.0, 101.0, PropagationState.FRONT_NOT_ARRIVED, ValueStatus.EXACT_ZERO, 0.0),
        (606.0, 1.0, PropagationState.PLUME_PASSED, ValueStatus.EXACT_ZERO, 0.0),
        (606.0, 3.0, PropagationState.RELEASE_STOPPED_BUT_PLUME_PRESENT, ValueStatus.COMPUTED, None),
        (700.0, 100.0, PropagationState.PLUME_PASSED, ValueStatus.EXACT_ZERO, 0.0),
    ],
)
def test_state_priority_and_deterministic_zero(query, x, state, value_status, expected):
    result = evaluate_transient_plume_point(
        snapshot(), query_time_s=query, global_x_m=x, global_y_m=0.0,
        evaluation_height_m=1.5,
    )
    assert result.propagation_state is state
    assert result.value_status is value_status
    if expected is not None:
        assert result.mixture_kg_m3 == expected


def test_source_plane_is_nan_even_before_release():
    result = evaluate_transient_plume_point(
        snapshot(), query_time_s=0.0, global_x_m=0.0, global_y_m=0.0,
        evaluation_height_m=0.0,
    )
    assert result.propagation_state is PropagationState.UPWIND_OR_SOURCE_ZONE
    assert result.status_reason == "source_plane"
    assert result.value_status is ValueStatus.NOT_COMPUTABLE
    assert math.isnan(result.mixture_kg_m3)


def test_front_boundary_is_closed_and_nextafter_is_exact():
    data = snapshot()
    query = 55.0
    front = 2.0 * (query - 5.0)
    behind = math.nextafter(front, -math.inf)
    ahead = math.nextafter(front, math.inf)
    at = evaluate_transient_plume_point(
        data, query_time_s=query, global_x_m=front, global_y_m=0.0,
        evaluation_height_m=1.5,
    )
    inside = evaluate_transient_plume_point(
        data, query_time_s=query, global_x_m=behind, global_y_m=0.0,
        evaluation_height_m=1.5,
    )
    outside = evaluate_transient_plume_point(
        data, query_time_s=query, global_x_m=ahead, global_y_m=0.0,
        evaluation_height_m=1.5,
    )
    assert at.propagation_state is PropagationState.ACTIVE_PLUME
    assert inside.propagation_state is PropagationState.ACTIVE_PLUME
    assert outside.propagation_state is PropagationState.FRONT_NOT_ARRIVED


def test_trailing_boundary_is_open_and_nextafter_is_exact():
    data = snapshot()
    query = 655.0
    trailing = 2.0 * (query - 605.0)
    passed_side = math.nextafter(trailing, -math.inf)
    active_side = math.nextafter(trailing, math.inf)
    before = evaluate_transient_plume_point(
        data, query_time_s=query, global_x_m=passed_side, global_y_m=0.0,
        evaluation_height_m=1.5,
    )
    at = evaluate_transient_plume_point(
        data, query_time_s=query, global_x_m=trailing, global_y_m=0.0,
        evaluation_height_m=1.5,
    )
    after = evaluate_transient_plume_point(
        data, query_time_s=query, global_x_m=active_side, global_y_m=0.0,
        evaluation_height_m=1.5,
    )
    assert before.propagation_state is PropagationState.PLUME_PASSED
    assert at.propagation_state is PropagationState.PLUME_PASSED
    assert at.status_reason == "rear_passed"
    assert after.propagation_state is PropagationState.RELEASE_STOPPED_BUT_PLUME_PRESENT


def test_envelope_signed_edges_and_mass():
    data = snapshot()
    before = propagation_envelope(data, 0.0)
    during = propagation_envelope(data, 105.0)
    stopped = propagation_envelope(data, 705.0)
    assert before.leading_edge_downwind_m == -10.0
    assert before.trailing_edge_downwind_m == -1210.0
    assert before.active_region_empty
    assert during.active_lower_downwind_m == 0.0
    assert during.active_upper_downwind_m == 200.0
    assert during.released_mass_kg == 100.0
    assert stopped.active_lower_downwind_m == 200.0
    assert stopped.active_upper_downwind_m == 1400.0
    assert stopped.released_mass_kg == 600.0


def test_non_axis_wind_rotation_and_active_formula():
    data = snapshot(
        source_x_m=10.0, source_y_m=-20.0,
        wind_x_m_s=3.0, wind_y_m_s=4.0,
    )
    result = evaluate_transient_plume_point(
        data, query_time_s=105.0, global_x_m=72.0, global_y_m=64.0,
        evaluation_height_m=1.5,
    )
    # Relative vector is (62,84): x'=(3*62+4*84)/5=104.4,
    # y'=(-4*62+3*84)/5=0.8.
    assert result.downwind_x_m == pytest.approx(104.4, rel=0.0, abs=1e-14)
    assert result.crosswind_y_m == pytest.approx(0.8, rel=0.0, abs=1e-14)
    expected, *_ = independent_formula(data, 104.4, 0.8, 1.5)
    assert result.mixture_kg_m3 == pytest.approx(expected, rel=2e-15)


@pytest.mark.parametrize("surface", ["open_country", "urban"])
@pytest.mark.parametrize("stability", list("ABCDEF"))
@pytest.mark.parametrize("z", [0.0, 1.5, 7.0])
def test_active_region_float_equivalence_to_frozen_kernel(surface, stability, z):
    data = snapshot(surface_category=surface, stability_class=stability)
    query = 505.0
    x_values = np.asarray([100.0, 300.0, 700.0])
    y_values = np.asarray([-75.0, 0.0, 125.0])
    result = evaluate_transient_plume_points(
        data, query_time_s=query, global_x_m=x_values, global_y_m=y_values,
        evaluation_height_m=z,
    )
    xw, yw, speed = transform_to_wind_coordinates(
        x_values, y_values, source_x_m=data.source_x_m, source_y_m=data.source_y_m,
        wind_x_m_s=data.wind_x_m_s, wind_y_m_s=data.wind_y_m_s,
    )
    sy, sz = sigma_y_z(xw, surface, stability)
    expected = gaussian_mixture_concentration(
        release_rate_kg_s=data.release_rate_kg_s, wind_speed_m_s=speed,
        sigma_y_m=sy, sigma_z_m=sz, y_crosswind_m=yw,
        eval_height_m=z, effective_source_height_m=data.source_height_m,
    )
    assert np.array_equal(result.mixture_kg_m3, expected)


def test_active_grid_float_equivalence_to_frozen_run_entry():
    data = snapshot(
        domain_x_min_m=0.0, domain_x_max_m=1000.0,
        domain_y_min_m=-100.0, domain_y_max_m=100.0,
        grid_dx_m=100.0, grid_dy_m=100.0,
    )
    calculation = {
        "input_schema_version": "m3_input_v1.0",
        "snapshot_id": "steady-equivalence",
        "scenario_id": data.scenario_id,
        "scenario_version": data.scenario_version,
        "validated_at": data.validated_at,
        "coordinate_system": data.coordinate_system.model_dump(),
        "gas_mixture_id": data.gas_mixture_id,
        "gas_mixture_version": data.gas_mixture_version,
        "source_x_m": data.source_x_m,
        "source_y_m": data.source_y_m,
        "release_rate_kg_s": data.release_rate_kg_s,
        "source_height_m": data.source_height_m,
        "wind_x_m_s": data.wind_x_m_s,
        "wind_y_m_s": data.wind_y_m_s,
        "wind_reference_height_m": data.wind_reference_height_m,
        "stability_class": data.stability_class,
        "surface_category": data.surface_category,
        "domain_x_min_m": data.domain_x_min_m,
        "domain_x_max_m": data.domain_x_max_m,
        "domain_y_min_m": data.domain_y_min_m,
        "domain_y_max_m": data.domain_y_max_m,
        "grid_dx_m": data.grid_dx_m,
        "grid_dy_m": data.grid_dy_m,
        "eval_height_m": 1.5,
        "components": [item.model_dump() for item in data.components],
        "ambient_temperature_k": data.ambient_temperature_k,
        "ambient_pressure_pa": data.ambient_pressure_pa,
        "confirmed_warning_codes": [],
        "source_data_versions": [item.model_dump() for item in data.source_data_versions],
    }
    steady = run_dispersion(M3InputSnapshot.model_validate(calculation))
    transient = evaluate_transient_plume_field(
        data, query_time_s=505.0, evaluation_height_m=1.5
    )
    active = np.fromiter(
        (item is PropagationState.ACTIVE_PLUME for item in transient.propagation_state.flat),
        dtype=bool,
    ).reshape(transient.propagation_state.shape)
    assert np.all(active[:, 1:])
    assert np.array_equal(
        transient.mixture_kg_m3[active], steady.mixture_concentration_kg_m3[active]
    )


def test_independent_formula_has_both_ground_terms_and_height_effect():
    data = snapshot(source_height_m=10.0)
    low = evaluate_transient_plume_point(
        data, query_time_s=505.0, global_x_m=300.0, global_y_m=40.0,
        evaluation_height_m=3.0,
    )
    high = evaluate_transient_plume_point(
        data, query_time_s=505.0, global_x_m=300.0, global_y_m=40.0,
        evaluation_height_m=14.0,
    )
    expected, direct, mirror, sy, sz = independent_formula(data, 300.0, 40.0, 3.0)
    no_mirror = expected * direct / (direct + mirror)
    assert mirror > 0.0
    assert sy > 0.0 and sz > 0.0
    assert low.mixture_kg_m3 == pytest.approx(expected, rel=2e-15)
    assert low.mixture_kg_m3 > no_mirror
    assert high.mixture_kg_m3 != low.mixture_kg_m3


def test_crosswind_symmetry():
    data = snapshot()
    result = evaluate_transient_plume_points(
        data, query_time_s=205.0,
        global_x_m=[200.0, 200.0], global_y_m=[-50.0, 50.0],
        evaluation_height_m=1.5,
    )
    assert result.mixture_kg_m3[0] == result.mixture_kg_m3[1]


def test_near_source_is_additive_and_does_not_override_primary_state():
    data = snapshot()
    active = evaluate_transient_plume_point(
        data, query_time_s=55.0, global_x_m=50.0, global_y_m=0.0,
        evaluation_height_m=1.5,
    )
    unarrived = evaluate_transient_plume_point(
        data, query_time_s=6.0, global_x_m=50.0, global_y_m=0.0,
        evaluation_height_m=1.5,
    )
    boundary = evaluate_transient_plume_point(
        data, query_time_s=55.0, global_x_m=100.0, global_y_m=0.0,
        evaluation_height_m=1.5,
    )
    assert active.propagation_state is PropagationState.ACTIVE_PLUME
    assert active.near_source_warning
    assert "near_source_warning" in active.applicability_flags
    assert unarrived.propagation_state is PropagationState.FRONT_NOT_ARRIVED
    assert unarrived.near_source_warning
    assert not boundary.near_source_warning


def test_field_orientation_shape_counts_and_readonly():
    data = snapshot(
        domain_x_min_m=-50.0, domain_x_max_m=150.0,
        domain_y_min_m=-50.0, domain_y_max_m=50.0,
        grid_dx_m=50.0, grid_dy_m=50.0,
    )
    field = evaluate_transient_plume_field(
        data, query_time_s=105.0, evaluation_height_m=1.5
    )
    assert field.mixture_kg_m3.shape == (3, 5)
    assert field.global_x_m.shape == field.global_y_m.shape == (3, 5)
    assert np.array_equal(field.global_x_m[0], [-50, 0, 50, 100, 150])
    assert np.array_equal(field.global_y_m[:, 0], [-50, 0, 50])
    assert sum(field.state_counts.values()) == 15
    assert field.nan_count == 3  # one source-plane column
    with pytest.raises(ValueError):
        field.mixture_kg_m3[0, 0] = 1.0


def test_grid_node_scalar_batch_field_and_receptor_are_identical():
    data = snapshot(
        domain_x_min_m=0.0, domain_x_max_m=1000.0,
        domain_y_min_m=0.0, domain_y_max_m=100.0,
        grid_dx_m=50.0, grid_dy_m=50.0,
    )
    query = 505.0
    scalar = evaluate_transient_plume_point(
        data, query_time_s=query, global_x_m=1000.0, global_y_m=50.0,
        evaluation_height_m=1.5,
    )
    batch = evaluate_transient_plume_points(
        data, query_time_s=query, global_x_m=[1000.0], global_y_m=[50.0],
        evaluation_height_m=[1.5],
    )
    field = evaluate_transient_plume_field(
        data, query_time_s=query, evaluation_height_m=1.5
    )
    receptor = evaluate_transient_receptors_at_time(data, query_time_s=query)[0].result
    assert scalar.mixture_kg_m3 == batch.mixture_kg_m3[0]
    assert scalar.mixture_kg_m3 == field.mixture_kg_m3[1, 20]
    assert scalar.mixture_kg_m3 == receptor.mixture_kg_m3


def test_output_schedule_does_not_affect_same_query_result():
    a = snapshot(explicit_output_times_s=[0.0, 5.0, 605.0, 1200.0])
    b = snapshot(explicit_output_times_s=[0.0, 105.0, 1200.0], output_interval_s=7.0)
    kwargs = dict(query_time_s=105.0, global_x_m=100.0, global_y_m=25.0,
                  evaluation_height_m=1.5)
    assert evaluate_transient_plume_point(a, **kwargs).mixture_kg_m3 == \
        evaluate_transient_plume_point(b, **kwargs).mixture_kg_m3


def test_query_order_independence_and_snapshot_unchanged():
    data = snapshot()
    before = data.to_json()
    first = evaluate_transient_plume_field(data, query_time_s=100.0, evaluation_height_m=0.0)
    evaluate_transient_plume_field(data, query_time_s=700.0, evaluation_height_m=0.0)
    second = evaluate_transient_plume_field(data, query_time_s=100.0, evaluation_height_m=0.0)
    assert np.array_equal(first.mixture_kg_m3, second.mixture_kg_m3, equal_nan=True)
    assert data.to_json() == before


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, True, False, "55", None, [], {}])
def test_query_time_strict_failure(bad):
    with pytest.raises((TypeError, ValueError)):
        evaluate_transient_plume_point(
            snapshot(), query_time_s=bad, global_x_m=100.0, global_y_m=0.0,
            evaluation_height_m=1.5,
        )


@pytest.mark.parametrize("bad", [-1.0, 1200.0000001])
def test_query_time_range_failure(bad):
    with pytest.raises(ValueError):
        evaluate_transient_plume_field(snapshot(), query_time_s=bad, evaluation_height_m=0.0)


@pytest.mark.parametrize("field,bad", [
    ("global_x_m", math.nan), ("global_x_m", math.inf),
    ("global_y_m", True), ("global_y_m", "0"),
    ("evaluation_height_m", -1.0), ("evaluation_height_m", False),
])
def test_point_coordinate_strict_failure(field, bad):
    args = dict(query_time_s=55.0, global_x_m=50.0, global_y_m=0.0,
                evaluation_height_m=1.5)
    args[field] = bad
    with pytest.raises((TypeError, ValueError)):
        evaluate_transient_plume_point(snapshot(), **args)


def test_batch_shape_and_nonfinite_fail_closed():
    data = snapshot()
    with pytest.raises(ValueError):
        evaluate_transient_plume_points(
            data, query_time_s=55.0, global_x_m=[1.0, 2.0], global_y_m=[1.0],
            evaluation_height_m=0.0,
        )
    with pytest.raises(ValueError):
        evaluate_transient_plume_points(
            data, query_time_s=55.0, global_x_m=[1.0], global_y_m=[math.nan],
            evaluation_height_m=0.0,
        )


def test_tampered_snapshot_is_revalidated():
    data = snapshot()
    object.__setattr__(data, "confirmed_warning_codes", ())
    with pytest.raises(Exception, match="warning|confirmed"):
        evaluate_transient_plume_field(data, query_time_s=55.0, evaluation_height_m=0.0)


def test_no_puff_or_sigma_x_semantics_in_new_runtime_sources():
    root = Path(__file__).resolve().parents[3] / "src" / "modules" / "module3_dispersion" \
        / "gaussian_transient_plume"
    symbols = set()
    for path in root.glob("*.py"):
        if path.name == "__init__.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        symbols.update(node.id for node in ast.walk(tree) if isinstance(node, ast.Name))
        symbols.update(node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute))
    assert not symbols.intersection({
        "puff_release_interval_s", "puff_count", "sigma_x", "epsilon",
    })


def test_active_tail_is_not_artificially_cut_off():
    data = snapshot()
    # Very large crosswind distance is still evaluated by the formula. IEEE
    # underflow is explicitly distinguished from an exact propagation zero.
    result = evaluate_transient_plume_point(
        data, query_time_s=505.0, global_x_m=500.0, global_y_m=1e6,
        evaluation_height_m=1.5,
    )
    assert result.propagation_state is PropagationState.ACTIVE_PLUME
    assert result.mixture_kg_m3 == 0.0
    assert result.value_status is ValueStatus.NATURAL_UNDERFLOW


def test_cross_section_flux_finite_domain_diagnostic():
    data = snapshot(source_height_m=10.0)
    x = 500.0
    sy, sz = sigma_y_z(np.asarray([x]), data.surface_category, data.stability_class)
    sy, sz = float(sy[0]), float(sz[0])
    y = np.linspace(-8.0 * sy, 8.0 * sy, 1601)
    z = np.linspace(0.0, data.source_height_m + 8.0 * sz, 1601)
    yy, zz = np.meshgrid(y, z, indexing="xy")
    c = gaussian_mixture_concentration(
        release_rate_kg_s=data.release_rate_kg_s,
        wind_speed_m_s=2.0,
        sigma_y_m=sy,
        sigma_z_m=sz,
        y_crosswind_m=yy,
        eval_height_m=zz,
        effective_source_height_m=data.source_height_m,
    )
    flux = 2.0 * np.trapezoid(np.trapezoid(c, y, axis=1), z)
    assert flux == pytest.approx(data.release_rate_kg_s, rel=2e-7)


def test_finite_plume_analytic_mass_matches_released_and_stopped_mass():
    data = snapshot()
    during = propagation_envelope(data, 105.0)
    stopped = propagation_envelope(data, 705.0)
    speed = 2.0
    during_length = during.active_upper_downwind_m - during.active_lower_downwind_m
    stopped_length = stopped.active_upper_downwind_m - stopped.active_lower_downwind_m
    assert data.release_rate_kg_s / speed * during_length == during.released_mass_kg
    assert data.release_rate_kg_s / speed * stopped_length == stopped.released_mass_kg
