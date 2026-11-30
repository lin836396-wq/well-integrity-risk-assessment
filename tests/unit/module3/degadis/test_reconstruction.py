from __future__ import annotations

import math
from dataclasses import replace

import numpy as np

from modules.module3_dispersion.degadis.reconstruction import (
    BELOW_OUTPUT_THRESHOLD,
    BEYOND_LAST_STATION,
    INVALID_PROFILE,
    NO_DOWNWIND,
    RECONSTRUCTED,
    SOURCE_AREA,
    UNKNOWN,
    UNSOLVED_GAP,
    ProfileStation,
    ReconstructionProfile,
    global_to_downwind_crosswind,
    interpolate_profile,
    reconstruct_grid,
    reconstruct_point,
)


def _station(x: float, cc: float, b: float, sz: float, sy: float) -> ProfileStation:
    return ProfileStation(x, 0.2, cc, 1.2, 0.1, 300.0, b, sz, sy)


def _profile() -> ReconstructionProfile:
    return ReconstructionProfile(
        stations=(
            _station(10.0, 8.0, 2.0, 5.0, 3.0),
            _station(40.0, 4.0, 4.0, 10.0, 6.0),
            _station(100.0, 2.0, 6.0, 15.0, 9.0),
        ),
        alpha1=2.0,
        source_radius_m=2.0,
        ambient_air_density_kg_m3=10.0,
        humidity_kg_water_per_kg_dry_air=0.01,
        gas_molecular_weight_kg_kmol=30.0,
        solver_stop_mole_fraction=0.0,
    )


def test_non_equidistant_interpolation_and_formula_are_independent() -> None:
    profile = _profile()
    values = interpolate_profile(profile, 25.0)
    assert values is not None
    assert values.fraction == 0.5
    assert values.centerline_mass_concentration_kg_m3 == 6.0
    assert values.core_half_width_m == 3.0
    assert values.sz_m == 7.5
    assert values.sy_m == 4.5
    point = reconstruct_point(profile, 25.0, 7.0, 2.0)
    expected = 6.0 * math.exp(-((2.0 / 7.5) ** 2 + ((7.0 - 3.0) / 4.5) ** 2))
    assert point.status == RECONSTRUCTED
    assert math.isclose(point.concentration_kg_m3, expected, rel_tol=0.0, abs_tol=1e-15)


def test_original_stations_and_y_zero_reproduce_centerline_at_ground() -> None:
    profile = _profile()
    for station in profile.stations:
        point = reconstruct_point(profile, station.distance_m, 0.0, 0.0)
        assert point.status == RECONSTRUCTED
        assert point.concentration_kg_m3 == station.centerline_mass_concentration_kg_m3


def test_crosswind_symmetry_and_single_sided_half_width() -> None:
    profile = _profile()
    positive = reconstruct_point(profile, 40.0, 10.0, 0.0)
    negative = reconstruct_point(profile, 40.0, -10.0, 0.0)
    at_core_edge = reconstruct_point(profile, 40.0, 4.0, 0.0)
    assert positive.concentration_kg_m3 == negative.concentration_kg_m3
    assert at_core_edge.concentration_kg_m3 == 4.0
    assert math.isclose(positive.concentration_kg_m3, 4.0 / math.e, rel_tol=0.0, abs_tol=1e-15)


def test_nonzero_evaluation_height_uses_vertical_power_profile() -> None:
    profile = _profile()
    ground = reconstruct_point(profile, 40.0, 0.0, 0.0)
    elevated = reconstruct_point(profile, 40.0, 0.0, 5.0)
    expected = 4.0 * math.exp(-0.25)
    assert elevated.concentration_kg_m3 != ground.concentration_kg_m3
    assert math.isclose(elevated.concentration_kg_m3, expected, rel_tol=0.0, abs_tol=1e-15)


def test_region_masks_keep_unknown_concentrations_as_nan() -> None:
    profile = _profile()
    cases = (
        (reconstruct_point(profile, -5.0, 3.0, 0.0), NO_DOWNWIND),
        (reconstruct_point(profile, 0.0, 0.0, 0.0), SOURCE_AREA),
        (reconstruct_point(profile, 5.0, 3.0, 0.0), UNSOLVED_GAP),
        (reconstruct_point(profile, 101.0, 0.0, 0.0), BEYOND_LAST_STATION),
        (reconstruct_point(profile, 40.0, 0.0, -1.0), UNKNOWN),
    )
    for point, expected_status in cases:
        assert point.status == expected_status
        assert math.isnan(point.concentration_kg_m3)
        assert point.concentration_kg_m3 != 0.0


def test_invalid_profile_parameter_is_not_replaced_by_epsilon() -> None:
    profile = replace(_profile(), stations=(_station(10.0, 8.0, 2.0, 5.0, -1.0),))
    point = reconstruct_point(profile, 10.0, 3.0, 0.0)
    assert point.status == INVALID_PROFILE
    assert math.isnan(point.concentration_kg_m3)


def test_below_output_threshold_keeps_positive_computed_value() -> None:
    profile = replace(
        _profile(),
        stations=(_station(10.0, 1.0e-4, 0.0, 5.0, 3.0),),
        solver_stop_mole_fraction=0.01,
    )
    point = reconstruct_point(profile, 10.0, 1.0, 0.0)
    expected = 1.0e-4 * math.exp(-(1.0 / 3.0) ** 2)
    assert point.status == BELOW_OUTPUT_THRESHOLD
    assert math.isclose(point.concentration_kg_m3, expected, rel_tol=0.0, abs_tol=1e-18)
    assert point.concentration_kg_m3 > 0.0


def test_numeric_tail_underflow_is_not_exported_as_false_zero() -> None:
    profile = replace(
        _profile(),
        stations=(_station(10.0, 1.0e-4, 0.0, 5.0, 3.0),),
        solver_stop_mole_fraction=0.01,
    )
    point = reconstruct_point(profile, 10.0, 1.0e6, 0.0)
    assert point.status == BELOW_OUTPUT_THRESHOLD
    assert math.isnan(point.concentration_kg_m3)
    assert point.concentration_kg_m3 != 0.0
    assert math.isclose(point.ln_concentration_kg_m3, math.log(1e-4) - (1e6 / 3)**2)


def test_coordinate_rotation_uses_non_degenerate_positive_and_negative_crosswind() -> None:
    positive = global_to_downwind_crosswind(2.0, 11.0, source_x_m=0.0, source_y_m=0.0, wind_speed_x_m_s=3.0, wind_speed_y_m_s=4.0)
    negative = global_to_downwind_crosswind(10.0, 5.0, source_x_m=0.0, source_y_m=0.0, wind_speed_x_m_s=3.0, wind_speed_y_m_s=4.0)
    assert positive == (10.0, 5.0)
    assert negative == (10.0, -5.0)


def test_same_input_reconstructs_bitwise_identical_grid() -> None:
    profile = _profile()
    kwargs = dict(
        evaluation_height_m=0.5,
        source_x_m=0.0,
        source_y_m=0.0,
        wind_speed_x_m_s=3.0,
        wind_speed_y_m_s=4.0,
    )
    first = reconstruct_grid(profile, [-5.0, 0.0, 5.0, 10.0], [-5.0, 0.0, 5.0], **kwargs)
    second = reconstruct_grid(profile, [-5.0, 0.0, 5.0, 10.0], [-5.0, 0.0, 5.0], **kwargs)
    assert np.array_equal(first.concentration_kg_m3, second.concentration_kg_m3, equal_nan=True)
    assert np.array_equal(first.status, second.status)
    assert np.array_equal(first.downwind_m, second.downwind_m)
    assert np.array_equal(first.crosswind_m, second.crosswind_m)
