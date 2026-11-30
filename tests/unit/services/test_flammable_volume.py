from __future__ import annotations

import math

import pytest

from contracts.m3_input import GasComponent
from services.flammable_volume import (
    M3VceLinkError,
    VerticalSearchConfig,
    calculate_ch4_h2s_mixture_limits,
    solve_vertical_flammable_intervals,
)


def components(ch4: float = 0.9, h2s: float = 0.1):
    return (
        GasComponent(component_id="CH4", component_name="methane", mole_fraction=ch4, molar_mass_kg_mol=0.016043),
        GasComponent(component_id="H2S", component_name="hydrogen sulfide", mole_fraction=h2s, molar_mass_kg_mol=0.034081),
    )


def test_ch4_h2s_le_chatelier_limits_use_fixed_external_values() -> None:
    result = calculate_ch4_h2s_mixture_limits(components())
    assert result.lfl_vol_percent == pytest.approx(1.0 / (0.9 / 5.0 + 0.1 / 4.0), rel=1e-15)
    assert result.ufl_vol_percent == pytest.approx(1.0 / (0.9 / 15.0 + 0.1 / 44.0), rel=1e-15)
    assert result.status == "engineering_estimate"


def test_composition_is_not_silently_normalized() -> None:
    invalid = (
        GasComponent.model_construct(component_id="CH4", component_name="methane", mole_fraction=0.8, molar_mass_kg_mol=0.016043),
        GasComponent.model_construct(component_id="H2S", component_name="hydrogen sulfide", mole_fraction=0.1, molar_mass_kg_mol=0.034081),
    )
    with pytest.raises(M3VceLinkError) as captured:
        calculate_ch4_h2s_mixture_limits(invalid)
    assert captured.value.code == "composition_error"


def test_only_ch4_and_h2s_are_accepted() -> None:
    invalid = (
        GasComponent(component_id="CH4", component_name="methane", mole_fraction=0.9, molar_mass_kg_mol=0.016043),
        GasComponent(component_id="CO2", component_name="carbon dioxide", mole_fraction=0.1, molar_mass_kg_mol=0.04401),
    )
    with pytest.raises(M3VceLinkError) as captured:
        calculate_ch4_h2s_mixture_limits(invalid)
    assert captured.value.code == "unsupported_composition"


def test_single_lfl_crossing_is_root_solved_not_grid_quantized() -> None:
    result = solve_vertical_flammable_intervals(
        lambda z: 10.0 - z,
        lfl_vol_percent=2.3,
        ufl_vol_percent=20.0,
        effective_source_height_m=0.0,
        sigma_z_m=1.0,
        config=VerticalSearchConfig(coarse_step_m=1.0, initial_upper_m=5.0, maximum_upper_m=20.0),
    )
    assert len(result.intervals) == 1
    assert result.intervals[0].lower_m == 0.0
    assert result.intervals[0].upper_m == pytest.approx(7.7, abs=1.0e-7)
    assert result.intervals[0].upper_m != 8.0


def test_lfl_and_ufl_roots_preserve_two_disjoint_intervals() -> None:
    profile = lambda z: 20.0 * math.exp(-((z - 3.0) ** 2))
    result = solve_vertical_flammable_intervals(
        profile,
        lfl_vol_percent=2.0,
        ufl_vol_percent=10.0,
        effective_source_height_m=3.0,
        sigma_z_m=1.0,
        config=VerticalSearchConfig(coarse_step_m=0.2, initial_upper_m=4.0, maximum_upper_m=20.0),
    )
    expected = (
        3.0 - math.sqrt(math.log(10.0)),
        3.0 - math.sqrt(math.log(2.0)),
        3.0 + math.sqrt(math.log(2.0)),
        3.0 + math.sqrt(math.log(10.0)),
    )
    assert len(result.intervals) == 2
    assert result.intervals[0].lower_m == pytest.approx(expected[0], abs=1.0e-7)
    assert result.intervals[0].upper_m == pytest.approx(expected[1], abs=1.0e-7)
    assert result.intervals[1].lower_m == pytest.approx(expected[2], abs=1.0e-7)
    assert result.intervals[1].upper_m == pytest.approx(expected[3], abs=1.0e-7)
    assert result.total_thickness_m == pytest.approx(
        (expected[1] - expected[0]) + (expected[3] - expected[2]), abs=2.0e-7
    )
    assert result.total_thickness_m < result.intervals[-1].upper_m - result.intervals[0].lower_m


def test_multiple_separate_peaks_remain_separate() -> None:
    def profile(z: float) -> float:
        return 8.0 * math.exp(-((z - 2.0) / 0.5) ** 2) + 8.0 * math.exp(-((z - 7.0) / 0.5) ** 2)

    result = solve_vertical_flammable_intervals(
        profile,
        lfl_vol_percent=2.0,
        ufl_vol_percent=20.0,
        effective_source_height_m=2.0,
        sigma_z_m=2.0,
        config=VerticalSearchConfig(coarse_step_m=0.1, initial_upper_m=5.0, maximum_upper_m=20.0),
    )
    assert len(result.intervals) == 2
    assert result.intervals[0].upper_m < result.intervals[1].lower_m


def test_coarse_scan_is_automatically_refined_for_narrow_sigma() -> None:
    result = solve_vertical_flammable_intervals(
        lambda z: 8.0 * math.exp(-((z - 3.05) / 0.05) ** 2),
        lfl_vol_percent=2.0,
        ufl_vol_percent=20.0,
        effective_source_height_m=3.05,
        sigma_z_m=0.05,
        config=VerticalSearchConfig(coarse_step_m=1.0, initial_upper_m=4.0, maximum_upper_m=20.0),
    )
    assert len(result.intervals) == 1
    assert result.intervals[0].lower_m < 3.05 < result.intervals[0].upper_m


def test_vertical_search_extends_until_tail_is_below_lfl() -> None:
    result = solve_vertical_flammable_intervals(
        lambda z: 10.0 * math.exp(-z / 100.0),
        lfl_vol_percent=1.0,
        ufl_vol_percent=20.0,
        effective_source_height_m=0.0,
        sigma_z_m=1.0,
        config=VerticalSearchConfig(coarse_step_m=5.0, initial_upper_m=10.0, maximum_upper_m=1000.0),
    )
    assert result.searched_upper_m > 100.0
    assert result.intervals[0].upper_m == pytest.approx(100.0 * math.log(10.0), abs=1.0e-7)


def test_vertical_search_fails_closed_at_safety_limit() -> None:
    with pytest.raises(M3VceLinkError) as captured:
        solve_vertical_flammable_intervals(
            lambda z: 5.0,
            lfl_vol_percent=1.0,
            ufl_vol_percent=10.0,
            effective_source_height_m=0.0,
            sigma_z_m=1.0,
            config=VerticalSearchConfig(coarse_step_m=1.0, initial_upper_m=5.0, maximum_upper_m=20.0),
        )
    assert captured.value.code == "vertical_search_limit_reached"


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, True, "1"])
def test_vertical_profile_and_configuration_reject_invalid_numbers(bad) -> None:
    if bad is True or isinstance(bad, str):
        with pytest.raises(M3VceLinkError):
            VerticalSearchConfig(coarse_step_m=bad)
    else:
        with pytest.raises(M3VceLinkError):
            solve_vertical_flammable_intervals(
                lambda z, bad=bad: bad,
                lfl_vol_percent=1.0,
                ufl_vol_percent=2.0,
                effective_source_height_m=0.0,
                sigma_z_m=1.0,
            )
