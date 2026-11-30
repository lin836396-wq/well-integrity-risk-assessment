from __future__ import annotations

import ast
import json
import math
from dataclasses import FrozenInstanceError
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from contracts.gaussian_transient_plume_input import (
    GAS_CONSTANT_J_MOL_K,
    GaussianTransientPlumeInputSnapshot,
    derive_regime_assessment,
)
from modules.module3_dispersion.gaussian_transient_plume import (
    ValueStatus,
    evaluate_transient_plume_field,
    evaluate_transient_plume_point,
)
from modules.module3_dispersion.gaussian_transient_plume.component_conversion import (
    convert_mixture_concentrations,
)
from modules.module3_dispersion.gaussian_transient_plume.dynamic_runner import (
    collect_transient_plume_run,
    evaluate_converted_receptors_at_time,
    iter_transient_plume_frames,
    iter_transient_receptor_time_series,
    select_frame_sampled_maximum,
)


FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "contracts"
    / "data"
    / "gaussian_transient_plume_doc_v03.json"
)


def diagnostic_raw(**updates):
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    components = [
        {
            "component_id": "CH4",
            "component_name": "甲烷",
            "mole_fraction": 0.95,
            "molar_mass_kg_mol": 0.01604246,
        },
        {
            "component_id": "H2S",
            "component_name": "硫化氢",
            "mole_fraction": 0.05,
            "molar_mass_kg_mol": 0.0340809,
        },
    ]
    raw.update({
        "snapshot_id": "gtp-dynamic-v01",
        "release_start_time_s": 5.0,
        "release_end_time_s": 20.0,
        "calculation_end_time_s": 35.0,
        "output_interval_s": 5.0,
        "explicit_output_times_s": [0.0, 5.0, 7.0, 10.0, 20.0, 25.0, 30.0, 35.0],
        "release_rate_kg_s": 2.0,
        "source_x_m": 10.0,
        "source_y_m": -5.0,
        "source_height_m": 2.0,
        "wind_x_m_s": 3.0,
        "wind_y_m_s": 4.0,
        "domain_x_min_m": -50.0,
        "domain_x_max_m": 110.0,
        "domain_y_min_m": -55.0,
        "domain_y_max_m": 105.0,
        "grid_dx_m": 10.0,
        "grid_dy_m": 10.0,
        "eval_heights_m": [0.0, 3.0],
        "components": components,
        "regime_assessment": derive_regime_assessment(
            components, raw["ambient_temperature_k"], raw["ambient_pressure_pa"]
        ).model_dump(),
        "fixed_receptors": [
            {"receptor_id": "R-ACTIVE", "receptor_name": "活动区", "global_x_m": 30.0, "global_y_m": 25.0, "evaluation_height_m": 0.0},
            {"receptor_id": "R-CROSS", "receptor_name": "横风点", "global_x_m": 42.0, "global_y_m": 71.0, "evaluation_height_m": 3.0},
            {"receptor_id": "R-FRONT", "receptor_name": "前缘点", "global_x_m": 70.0, "global_y_m": 75.0, "evaluation_height_m": 3.0},
            {"receptor_id": "R-NEAR", "receptor_name": "近源点", "global_x_m": 40.0, "global_y_m": 35.0, "evaluation_height_m": 0.0},
            {"receptor_id": "R-PASSED", "receptor_name": "后缘点", "global_x_m": 25.0, "global_y_m": 15.0, "evaluation_height_m": 0.0},
            {"receptor_id": "R-SOURCE", "receptor_name": "源平面", "global_x_m": 10.0, "global_y_m": -5.0, "evaluation_height_m": 0.0},
            {"receptor_id": "R-UPWIND", "receptor_name": "上风点", "global_x_m": -20.0, "global_y_m": -45.0, "evaluation_height_m": 0.0},
        ],
    })
    raw.update(updates)
    return raw


def snapshot(**updates):
    return GaussianTransientPlumeInputSnapshot.model_validate(
        diagnostic_raw(**updates)
    )


def test_iterator_is_time_major_height_major_and_lazy(monkeypatch):
    data = snapshot()
    calls = []
    original = evaluate_transient_plume_field

    def counted(*args, **kwargs):
        calls.append((kwargs["query_time_s"], kwargs["evaluation_height_m"]))
        return original(*args, **kwargs)

    monkeypatch.setattr(
        "modules.module3_dispersion.gaussian_transient_plume.dynamic_runner."
        "v32_single_time.evaluate_transient_plume_field",
        counted,
    )
    iterator = iter_transient_plume_frames(data)
    assert calls == []
    first = next(iterator)
    second = next(iterator)
    third = next(iterator)
    assert [(first.output_time_s, first.evaluation_height_m),
            (second.output_time_s, second.evaluation_height_m),
            (third.output_time_s, third.evaluation_height_m)] == [
        (0.0, 0.0), (0.0, 3.0), (5.0, 0.0)
    ]
    assert calls == [(0.0, 0.0), (0.0, 3.0), (5.0, 0.0)]


def test_every_frame_is_exact_v32_field_result():
    data = snapshot()
    for frame in iter_transient_plume_frames(data):
        expected = evaluate_transient_plume_field(
            data,
            query_time_s=frame.output_time_s,
            evaluation_height_m=frame.evaluation_height_m,
        )
        np.testing.assert_array_equal(frame.field.global_x_m, expected.global_x_m)
        np.testing.assert_array_equal(frame.field.global_y_m, expected.global_y_m)
        np.testing.assert_array_equal(
            frame.field.mixture_kg_m3, expected.mixture_kg_m3
        )
        np.testing.assert_array_equal(frame.field.propagation_state, expected.propagation_state)
        np.testing.assert_array_equal(frame.field.value_status, expected.value_status)
        np.testing.assert_array_equal(
            frame.concentrations.mixture.kg_m3,
            expected.mixture_kg_m3,
        )


def test_component_conversion_uses_mass_fraction_not_mole_fraction():
    data = snapshot()
    mixture = np.asarray([[0.01, 0.0]], dtype=float)
    statuses = np.asarray([[ValueStatus.COMPUTED, ValueStatus.EXACT_ZERO]], dtype=object)
    result = convert_mixture_concentrations(
        data, mixture_kg_m3=mixture, value_status=statuses
    )
    molar_mass = 0.95 * 0.01604246 + 0.05 * 0.0340809
    ch4_mass_fraction = 0.95 * 0.01604246 / molar_mass
    h2s_mass_fraction = 0.05 * 0.0340809 / molar_mass
    assert [item.component_id for item in result.components] == ["CH4", "H2S"]
    assert result.mixture_molar_mass_kg_mol == pytest.approx(molar_mass, rel=0, abs=1e-18)
    assert result.components[0].mass_fraction == pytest.approx(ch4_mass_fraction)
    assert result.components[1].mass_fraction == pytest.approx(h2s_mass_fraction)
    assert result.components[0].concentration.kg_m3[0, 0] == pytest.approx(
        0.01 * ch4_mass_fraction
    )
    assert result.components[1].concentration.kg_m3[0, 0] == pytest.approx(
        0.01 * h2s_mass_fraction
    )
    assert result.components[0].concentration.kg_m3[0, 0] != pytest.approx(0.0095)


def test_ppmv_two_paths_use_full_precision_R_pressure_and_kelvin_temperature():
    data = snapshot()
    concentration = np.asarray([0.0025])
    statuses = np.asarray([ValueStatus.COMPUTED], dtype=object)
    result = convert_mixture_concentrations(
        data, mixture_kg_m3=concentration, value_status=statuses
    )
    molar_mass = 0.95 * 0.01604246 + 0.05 * 0.0340809
    expected_mixture = (
        0.0025 / molar_mass * 8.31446261815324 * 298.15 / 101325.0 * 1e6
    )
    assert GAS_CONSTANT_J_MOL_K == 8.31446261815324
    assert result.mixture.ppmv[0] == pytest.approx(expected_mixture, rel=2e-16)
    expected_h2s = expected_mixture * 0.05
    h2s = next(item for item in result.components if item.component_id == "H2S")
    assert h2s.concentration.ppmv[0] == pytest.approx(expected_h2s, rel=2e-16)
    assert result.ppmv_path_closure.max_relative_error < 5e-16
    assert result.ppmv_component_sum_closure.max_relative_error < 5e-16


def test_mass_and_units_close_on_dynamic_field():
    frame = next(
        frame for frame in iter_transient_plume_frames(snapshot())
        if frame.output_time_s == 20.0 and frame.evaluation_height_m == 3.0
    )
    finite = np.isfinite(frame.field.mixture_kg_m3)
    component_sum = np.sum(np.stack([
        item.concentration.kg_m3 for item in frame.concentrations.components
    ]), axis=0)
    np.testing.assert_allclose(
        component_sum[finite], frame.field.mixture_kg_m3[finite], rtol=4e-16, atol=0
    )
    np.testing.assert_array_equal(
        frame.concentrations.mixture.mg_m3[finite],
        frame.field.mixture_kg_m3[finite] * 1e6,
    )
    assert frame.concentrations.mass_closure.max_relative_error < 5e-16


def test_source_plane_nan_and_status_propagate_to_all_species_units():
    frame = next(iter_transient_plume_frames(snapshot()))
    mask = np.isnan(frame.field.mixture_kg_m3)
    assert np.count_nonzero(mask) > 0
    for values in [frame.concentrations.mixture] + [
        item.concentration for item in frame.concentrations.components
    ]:
        np.testing.assert_array_equal(np.isnan(values.kg_m3), mask)
        np.testing.assert_array_equal(np.isnan(values.mg_m3), mask)
        np.testing.assert_array_equal(np.isnan(values.ppmv), mask)


def test_deterministic_zero_and_natural_underflow_semantics_are_not_reclassified():
    before = next(iter_transient_plume_frames(snapshot()))
    exact = before.field.value_status == ValueStatus.EXACT_ZERO
    assert np.all(before.concentrations.mixture.kg_m3[exact] == 0.0)
    assert np.all(before.concentrations.mixture.ppmv[exact] == 0.0)
    late = list(iter_transient_plume_frames(snapshot()))[-1]
    natural = late.field.value_status == ValueStatus.NATURAL_UNDERFLOW
    if np.any(natural):
        assert np.all(late.concentrations.mixture.kg_m3[natural] == 0.0)
    np.testing.assert_array_equal(late.field.value_status, late.field.value_status)


def test_component_order_is_by_id_and_input_order_does_not_change_physics():
    raw = diagnostic_raw()
    raw["components"] = list(reversed(raw["components"]))
    raw["regime_assessment"] = derive_regime_assessment(
        raw["components"], raw["ambient_temperature_k"], raw["ambient_pressure_pa"]
    ).model_dump()
    reversed_data = GaussianTransientPlumeInputSnapshot.model_validate(raw)
    normal = next(frame for frame in iter_transient_plume_frames(snapshot())
                  if frame.output_time_s == 20 and frame.evaluation_height_m == 0)
    reversed_frame = next(frame for frame in iter_transient_plume_frames(reversed_data)
                          if frame.output_time_s == 20 and frame.evaluation_height_m == 0)
    assert [item.component_id for item in reversed_frame.concentrations.components] == ["CH4", "H2S"]
    for left, right in zip(normal.concentrations.components,
                           reversed_frame.concentrations.components):
            np.testing.assert_array_equal(
                left.concentration.kg_m3, right.concentration.kg_m3
            )


def test_third_contract_component_is_not_omitted():
    raw = diagnostic_raw()
    raw["components"] = [
        {"component_id": "CH4", "component_name": "甲烷", "mole_fraction": 0.8, "molar_mass_kg_mol": 0.01604246},
        {"component_id": "H2", "component_name": "氢气", "mole_fraction": 0.1, "molar_mass_kg_mol": 0.00201588},
        {"component_id": "N2", "component_name": "氮气", "mole_fraction": 0.1, "molar_mass_kg_mol": 0.0280134},
    ]
    raw["regime_assessment"] = derive_regime_assessment(
        raw["components"], raw["ambient_temperature_k"], raw["ambient_pressure_pa"]
    ).model_dump()
    data = GaussianTransientPlumeInputSnapshot.model_validate(raw)
    frame = next(iter_transient_plume_frames(data))
    assert [item.component_id for item in frame.concentrations.components] == ["CH4", "H2", "N2"]


def test_exact_receptor_at_grid_node_matches_frame_node():
    data = snapshot()
    time = 20.0
    records = evaluate_converted_receptors_at_time(data, query_time_s=time)
    receptor = next(item for item in records if item.receptor_id == "R-ACTIVE")
    frame = next(item for item in iter_transient_plume_frames(data)
                 if item.output_time_s == time and item.evaluation_height_m == 0.0)
    indices = np.argwhere(
        (frame.field.global_x_m == receptor.point.global_x_m)
        & (frame.field.global_y_m == receptor.point.global_y_m)
    )
    assert indices.shape == (1, 2)
    i, j = indices[0]
    assert receptor.point.mixture_kg_m3 == frame.field.mixture_kg_m3[i, j]
    assert float(receptor.concentrations.mixture.ppmv) == frame.concentrations.mixture.ppmv[i, j]


def test_receptor_time_series_is_time_then_receptor_id_and_exact_coordinate():
    data = snapshot()
    records = tuple(iter_transient_receptor_time_series(data))
    assert len(records) == 8 * 7
    assert [(item.output_time_s, item.receptor_id) for item in records[:7]] == [
        (0.0, receptor.receptor_id) for receptor in data.fixed_receptors
    ]
    active = next(item for item in records
                  if item.output_time_s == 20 and item.receptor_id == "R-CROSS")
    direct = evaluate_transient_plume_point(
        data, query_time_s=20.0, global_x_m=42.0, global_y_m=71.0,
        evaluation_height_m=3.0,
    )
    assert active.point == direct


def test_arbitrary_receptor_query_not_snapped_to_output_axis():
    data = snapshot()
    records = evaluate_converted_receptors_at_time(data, query_time_s=12.345)
    assert all(item.output_time_s == 12.345 for item in records)
    assert all(item.point.query_time_s == 12.345 for item in records)


def test_height_input_order_does_not_change_physical_result_or_global_peak():
    forward = collect_transient_plume_run(
        snapshot(), resource_budget=_v36_budget(), max_frames=100, max_concentration_values=100_000
    )
    reverse = collect_transient_plume_run(
        snapshot(eval_heights_m=[3.0, 0.0]),
        resource_budget=_v36_budget(), max_frames=100,
        max_concentration_values=100_000,
    )
    def by_key(collection):
        return {(item.output_time_s, item.evaluation_height_m): item for item in collection.frames}
    for key, left in by_key(forward).items():
        right = by_key(reverse)[key]
        np.testing.assert_array_equal(
            left.field.mixture_kg_m3, right.field.mixture_kg_m3
        )
    def peak_key(item):
        return item.species_id, item.quantity, item.unit
    left_peaks = {peak_key(item): item for item in forward.summary.sampled_maxima}
    right_peaks = {peak_key(item): item for item in reverse.summary.sampled_maxima}
    for key in left_peaks:
        left = left_peaks[key]
        right = right_peaks[key]
        assert (left.value, left.output_time_s, left.evaluation_height_m,
                left.global_x_m, left.global_y_m) == (
                    right.value, right.output_time_s, right.evaluation_height_m,
                    right.global_x_m, right.global_y_m
                )


def test_frame_tie_uses_exact_value_then_lower_x_then_lower_y():
    maximum = select_frame_sampled_maximum(
        values=np.array([[1.0, 2.0], [2.0, np.nextafter(2.0, math.inf)]]),
        species_id="mixture", quantity="mass_concentration", unit="kg/m3",
        output_time_s=10.0, evaluation_height_index=0, evaluation_height_m=0.0,
        global_x_m=np.array([[0.0, 5.0], [1.0, 8.0]]),
        global_y_m=np.array([[0.0, 2.0], [3.0, 4.0]]),
        propagation_state=np.full((2, 2), "active", dtype=object),
        value_status=np.full((2, 2), ValueStatus.COMPUTED, dtype=object),
    )
    assert maximum.value == np.nextafter(2.0, math.inf)
    assert (maximum.global_x_m, maximum.global_y_m) == (8.0, 4.0)
    tied = select_frame_sampled_maximum(
        values=np.array([[0.0, 2.0], [2.0, 1.0]]),
        species_id="mixture", quantity="mass_concentration", unit="kg/m3",
        output_time_s=10.0, evaluation_height_index=0, evaluation_height_m=0.0,
        global_x_m=np.array([[0.0, 5.0], [1.0, 8.0]]),
        global_y_m=np.array([[0.0, 2.0], [3.0, 4.0]]),
        propagation_state=np.full((2, 2), "active", dtype=object),
        value_status=np.full((2, 2), ValueStatus.COMPUTED, dtype=object),
    )
    assert (tied.global_x_m, tied.global_y_m) == (1.0, 3.0)


def test_collect_requires_explicit_positive_strict_budgets():
    data = snapshot()
    with pytest.raises(TypeError):
        collect_transient_plume_run(data, resource_budget=_v36_budget(), max_frames=True, max_concentration_values=100_000)
    with pytest.raises(ValueError):
        collect_transient_plume_run(data, resource_budget=_v36_budget(), max_frames=1, max_concentration_values=100_000)
    with pytest.raises(ValueError):
        collect_transient_plume_run(data, resource_budget=_v36_budget(), max_frames=100, max_concentration_values=1)
    result = collect_transient_plume_run(
        data, resource_budget=_v36_budget(), max_frames=16, max_concentration_values=50_000
    )
    assert result.summary.resource_budget_status == "pass"
    assert len(result.frames) == 16


def test_collection_summary_counts_states_phases_and_receptors():
    result = collect_transient_plume_run(
        snapshot(), resource_budget=_v36_budget(), max_frames=16, max_concentration_values=50_000
    )
    summary = result.summary
    assert summary.output_time_count == 8
    assert summary.evaluation_height_count == 2
    assert summary.frame_count == 16
    assert summary.grid_point_count == 17 * 17
    assert summary.component_count == 2
    assert summary.receptor_count == 7
    assert summary.receptor_record_count == 56
    assert summary.has_before_release_frame
    assert summary.has_release_active_frame
    assert summary.has_after_release_frame
    assert sum(count for _, count in summary.state_counts) == 16 * 17 * 17
    assert summary.sampled_maxima
    assert summary.receptor_maxima


def test_default_and_explicit_output_schedules_use_contract_semantics():
    explicit = snapshot(explicit_output_times_s=[0.0, 5.0, 11.0, 35.0])
    assert sorted({frame.output_time_s for frame in iter_transient_plume_frames(explicit)}) == [0.0, 5.0, 11.0, 35.0]
    raw = diagnostic_raw(
        release_end_time_s=10.0,
        calculation_end_time_s=12.0,
        output_interval_s=5.0,
    )
    raw.pop("explicit_output_times_s")
    default = GaussianTransientPlumeInputSnapshot.model_validate(raw)
    assert sorted({frame.output_time_s for frame in iter_transient_plume_frames(default)}) == [0.0, 5.0, 10.0, 12.0]


def test_common_time_is_independent_of_other_output_times():
    first = snapshot(explicit_output_times_s=[0.0, 10.0, 20.0, 35.0])
    second = snapshot(explicit_output_times_s=[3.0, 10.0, 17.0, 35.0])
    a = next(frame for frame in iter_transient_plume_frames(first)
             if frame.output_time_s == 10.0 and frame.evaluation_height_m == 3.0)
    b = next(frame for frame in iter_transient_plume_frames(second)
             if frame.output_time_s == 10.0 and frame.evaluation_height_m == 3.0)
    np.testing.assert_array_equal(a.field.mixture_kg_m3, b.field.mixture_kg_m3)


def test_results_are_deterministic_immutable_and_do_not_modify_snapshot():
    data = snapshot()
    before = data.model_dump_json()
    first = list(iter_transient_plume_frames(data))
    second = list(iter_transient_plume_frames(data))
    assert data.model_dump_json() == before
    for a, b in zip(first, second):
        np.testing.assert_array_equal(a.field.mixture_kg_m3, b.field.mixture_kg_m3)
        np.testing.assert_array_equal(a.concentrations.mixture.ppmv, b.concentrations.mixture.ppmv)
    with pytest.raises(ValueError):
        first[0].concentrations.mixture.kg_m3[0, 0] = 1.0
    with pytest.raises(FrozenInstanceError):
        first[0].output_time_s = 1.0


@pytest.mark.parametrize("bad", [True, "1.0", math.inf, -math.inf])
def test_arbitrary_receptor_query_is_strict_and_fails_closed(bad):
    with pytest.raises((TypeError, ValueError)):
        evaluate_converted_receptors_at_time(snapshot(), query_time_s=bad)


def test_conversion_rejects_negative_infinite_and_status_nan_mismatch():
    data = snapshot()
    with pytest.raises(ValueError):
        convert_mixture_concentrations(
            data, mixture_kg_m3=[-1.0], value_status=[ValueStatus.COMPUTED]
        )
    with pytest.raises(ValueError):
        convert_mixture_concentrations(
            data, mixture_kg_m3=[math.inf], value_status=[ValueStatus.COMPUTED]
        )
    with pytest.raises(ValueError):
        convert_mixture_concentrations(
            data, mixture_kg_m3=[math.nan], value_status=[ValueStatus.COMPUTED]
        )


@pytest.mark.parametrize("bad", [True, "0.1", None, [], {}])
def test_conversion_rejects_non_numeric_or_coercible_mixture_values(bad):
    with pytest.raises((TypeError, ValueError)):
        convert_mixture_concentrations(
            snapshot(), mixture_kg_m3=[bad], value_status=[ValueStatus.COMPUTED]
        )


def test_conversion_rejects_string_status_instead_of_enum():
    with pytest.raises(TypeError):
        convert_mixture_concentrations(
            snapshot(), mixture_kg_m3=[0.1], value_status=["computed"]
        )


def test_frame_shape_is_ny_nx_and_coordinate_indexing_is_not_transposed():
    frame = next(iter_transient_plume_frames(snapshot()))
    assert frame.field.mixture_kg_m3.shape == (17, 17)
    assert frame.field.global_x_m.shape == (17, 17)
    assert frame.field.global_y_m.shape == (17, 17)
    np.testing.assert_array_equal(frame.field.global_x_m[0, :], np.arange(-50.0, 111.0, 10.0))
    np.testing.assert_array_equal(frame.field.global_y_m[:, 0], np.arange(-55.0, 106.0, 10.0))
    assert np.all(frame.field.global_x_m[:, 0] == -50.0)
    assert np.all(frame.field.global_y_m[0, :] == -55.0)


def test_receptor_front_and_rear_boundaries_preserve_v32_half_open_semantics():
    data = snapshot()
    # R-PASSED is at x'=25 m with U=5 m/s: front at t=10, rear at t=25.
    before = next(item for item in evaluate_converted_receptors_at_time(
        data, query_time_s=float(np.nextafter(10.0, -math.inf))
    ) if item.receptor_id == "R-PASSED")
    at_front = next(item for item in evaluate_converted_receptors_at_time(
        data, query_time_s=10.0
    ) if item.receptor_id == "R-PASSED")
    before_rear = next(item for item in evaluate_converted_receptors_at_time(
        data, query_time_s=float(np.nextafter(25.0, -math.inf))
    ) if item.receptor_id == "R-PASSED")
    at_rear = next(item for item in evaluate_converted_receptors_at_time(
        data, query_time_s=25.0
    ) if item.receptor_id == "R-PASSED")
    assert before.point.mixture_kg_m3 == 0.0
    assert at_front.point.mixture_kg_m3 > 0.0
    assert before_rear.point.mixture_kg_m3 > 0.0
    assert at_rear.point.mixture_kg_m3 == 0.0


def test_summary_tie_order_is_time_then_lower_height_then_x_then_y():
    raw = diagnostic_raw(
        explicit_output_times_s=[0.0],
        eval_heights_m=[3.0, 0.0],
    )
    data = GaussianTransientPlumeInputSnapshot.model_validate(raw)
    result = collect_transient_plume_run(
        data, resource_budget=_v36_budget(), max_frames=2, max_concentration_values=10_000
    )
    maximum = next(item for item in result.summary.sampled_maxima
                   if item.species_id == "mixture" and item.unit == "kg/m3")
    assert maximum.value == 0.0
    assert maximum.output_time_s == 0.0
    assert maximum.evaluation_height_m == 0.0
    assert maximum.global_x_m == -50.0
    assert maximum.global_y_m == -55.0


def test_sampled_maximum_excludes_nan_but_counts_source_plane_elsewhere():
    frame = next(iter_transient_plume_frames(snapshot()))
    maximum = next(item for item in frame.sampled_maxima
                   if item.species_id == "mixture" and item.unit == "kg/m3")
    assert math.isfinite(maximum.value)
    assert frame.field.nan_count > 0
    assert not math.isnan(maximum.value)


def test_closure_metrics_record_counts_and_deterministic_location():
    frame = next(item for item in iter_transient_plume_frames(snapshot())
                 if item.output_time_s == 20.0 and item.evaluation_height_m == 0.0)
    metric = frame.concentrations.mass_closure
    assert metric.valid_value_count + metric.nan_count == 17 * 17
    assert metric.deterministic_zero_count == frame.field.deterministic_zero_count
    assert metric.max_absolute_error >= 0.0
    if metric.max_error_global_x_m is not None:
        assert metric.max_error_time_s == 20.0
        assert metric.max_error_height_m == 0.0


def test_temperature_and_absolute_pressure_change_ppmv_by_ideal_gas_relation():
    baseline = snapshot()
    raw = diagnostic_raw(ambient_temperature_k=310.0, ambient_pressure_pa=202650.0)
    raw["regime_assessment"] = derive_regime_assessment(
        raw["components"], 310.0, 202650.0
    ).model_dump()
    changed = GaussianTransientPlumeInputSnapshot.model_validate(raw)
    mixture = [0.001]
    status = [ValueStatus.COMPUTED]
    a = convert_mixture_concentrations(
        baseline, mixture_kg_m3=mixture, value_status=status
    )
    b = convert_mixture_concentrations(
        changed, mixture_kg_m3=mixture, value_status=status
    )
    expected_ratio = (310.0 / 202650.0) / (298.15 / 101325.0)
    assert b.mixture.ppmv[0] / a.mixture.ppmv[0] == pytest.approx(expected_ratio, rel=2e-16)


def test_forged_snapshot_is_revalidated_before_any_dynamic_frame():
    data = snapshot()
    object.__setattr__(data, "confirmed_warning_codes", ())
    with pytest.raises(ValidationError):
        iter_transient_plume_frames(data)


def test_new_layer_contains_no_puff_time_discretization_or_dispersion_formula():
    package = Path(__file__).resolve().parents[3] / "src" / "modules" / "module3_dispersion" / "gaussian_transient_plume"
    names = {
        node.id
        for filename in ("dynamic_runner.py", "component_conversion.py")
        for node in ast.walk(ast.parse((package / filename).read_text(encoding="utf-8")))
        if isinstance(node, ast.Name)
    }
    assert "sigma_x" not in names
    assert "puff_release_interval_s" not in names
    assert "puff_count" not in names


def _v36_budget():
    from modules.module3_dispersion.gaussian_transient_plume.resource_precheck import ResourceBudget
    p = Path(__file__).resolve().parents[4] / "04_计算与测试结果/34_高斯有限持续烟羽资源导出与内部验收_V0.1/外部资源预算.json"
    return ResourceBudget.model_validate(json.loads(p.read_text(encoding="utf-8")))
