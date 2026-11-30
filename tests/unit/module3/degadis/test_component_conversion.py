from __future__ import annotations

import math

import numpy as np
import pytest

from modules.module3_dispersion.degadis.component_conversion import (
    component_definitions,
    convert_diagnostic_components,
)
from modules.module3_dispersion.degadis.properties import R_DEGADIS_SI
from modules.module3_dispersion.degadis.reconstruction import (
    BELOW_OUTPUT_THRESHOLD,
    RECONSTRUCTED,
    GridReconstruction,
    ProfileStation,
    ReconstructionProfile,
)


CH4_MW = 0.0160425
H2S_MW = 0.034081


def _profile() -> ReconstructionProfile:
    stations = (
        ProfileStation(10.0, 0.2, 0.25, 1.16, 0.24, 303.0, 4.0, 3.0, 5.0),
        ProfileStation(20.0, 0.1, 0.12, 1.13, 0.24, 307.0, 6.0, 5.0, 7.0),
    )
    return ReconstructionProfile(
        stations=stations,
        alpha1=1.1,
        source_radius_m=2.0,
        ambient_air_density_kg_m3=1.1,
        humidity_kg_water_per_kg_dry_air=0.01,
        gas_molecular_weight_kg_kmol=30.4733,
        solver_stop_mole_fraction=0.01,
    )


def _grid() -> GridReconstruction:
    concentration = np.asarray([[0.1, np.nan], [0.04, 0.02]], dtype=float)
    status = np.asarray(
        [[RECONSTRUCTED, "unsolved_gap"], [RECONSTRUCTED, BELOW_OUTPUT_THRESHOLD]],
        dtype=object,
    )
    downwind = np.asarray([[15.0, 5.0], [15.0, 15.0]], dtype=float)
    crosswind = np.asarray([[0.0, 0.0], [3.0, -3.0]], dtype=float)
    return GridReconstruction(
        x_coordinates_m=np.asarray([100.0, 110.0]),
        y_coordinates_m=np.asarray([200.0, 210.0]),
        concentration_kg_m3=concentration,
        status=status,
        downwind_m=downwind,
        crosswind_m=crosswind,
        evaluation_height_m=0.5,
        source_x_m=0.0,
        source_y_m=0.0,
        wind_speed_x_m_s=1.0,
        wind_speed_y_m_s=0.0,
    )


def _result():
    return convert_diagnostic_components(
        _grid(),
        _profile(),
        mole_fractions={"CH4": 0.2, "H2S": 0.8},
        molar_masses_kg_mol={"CH4": CH4_MW, "H2S": H2S_MW},
        ambient_pressure_pa_a=101325.0,
        source_run_id="unit-run",
    )


def test_mole_to_mass_fraction_is_independently_calculated() -> None:
    definitions = component_definitions(
        {"CH4": 0.2, "H2S": 0.8},
        {"CH4": CH4_MW, "H2S": H2S_MW},
    )
    expected_mixture_mw = 0.2 * CH4_MW + 0.8 * H2S_MW
    expected = {
        "CH4": 0.2 * CH4_MW / expected_mixture_mw,
        "H2S": 0.8 * H2S_MW / expected_mixture_mw,
    }
    assert {item.species_id: item.mass_fraction for item in definitions} == pytest.approx(expected)
    assert math.fsum(item.mass_fraction for item in definitions) == pytest.approx(1.0)


def test_component_mass_closes_and_spatial_ratios_are_fixed() -> None:
    result = _result()
    total = result.component_kg_m3["CH4"] + result.component_kg_m3["H2S"]
    assert np.allclose(total, result.mixture_kg_m3, equal_nan=True, rtol=1e-15, atol=0.0)
    finite = np.isfinite(result.mixture_kg_m3)
    fractions = {item.species_id: item.mass_fraction for item in result.components}
    assert np.allclose(
        result.component_kg_m3["CH4"][finite] / result.mixture_kg_m3[finite],
        fractions["CH4"],
        rtol=1e-15,
        atol=0.0,
    )
    assert np.allclose(
        result.component_kg_m3["H2S"][finite] / result.mixture_kg_m3[finite],
        fractions["H2S"],
        rtol=1e-15,
        atol=0.0,
    )


def test_ppmv_primary_and_absolute_pressure_local_temperature_path_agree() -> None:
    result = _result()
    row, column = 0, 0
    concentration = 0.1
    gamma = 0.24
    density = 1.1 + gamma * concentration
    wc = concentration / density
    wa = (1.0 - wc) / 1.01
    ww = 1.0 - wc - wa
    mixture_mw = 1.0 / (wc / 0.0304733 + wa / 0.02896 + ww / 0.01802)
    expected_yc = mixture_mw / 0.0304733 * wc
    expected_temperature = 101325.0 * mixture_mw / (R_DEGADIS_SI * density)
    expected_h2s_ppmv = expected_yc * 0.8 * 1.0e6
    h2s_mass = concentration * (0.8 * H2S_MW / 0.0304733)
    expected_mass_path = (
        (h2s_mass / H2S_MW)
        / (101325.0 / (R_DEGADIS_SI * expected_temperature))
        * 1.0e6
    )
    assert result.local_temperature_k[row, column] == pytest.approx(expected_temperature)
    assert result.local_temperature_k[row, column] != pytest.approx(310.0)
    assert result.component_ppmv["H2S"][row, column] == pytest.approx(expected_h2s_ppmv)
    assert result.component_ppmv_mass_check["H2S"][row, column] == pytest.approx(expected_mass_path)
    assert expected_mass_path == pytest.approx(expected_h2s_ppmv, rel=1e-15)


def test_component_ppmv_sum_equals_source_gas_total_ppmv() -> None:
    result = _result()
    total = result.component_ppmv["CH4"] + result.component_ppmv["H2S"]
    assert np.allclose(total, result.mixture_ppmv, equal_nan=True, rtol=1e-15, atol=0.0)


def test_nan_and_status_are_propagated_without_zero_fill() -> None:
    grid = _grid()
    result = _result()
    assert np.array_equal(result.status, grid.status)
    assert math.isnan(result.mixture_ppmv[0, 1])
    assert math.isnan(result.component_kg_m3["CH4"][0, 1])
    assert math.isnan(result.component_mg_m3["H2S"][0, 1])
    assert math.isnan(result.component_ppmv["H2S"][0, 1])
    assert not np.any(result.component_kg_m3["CH4"][np.isfinite(result.mixture_kg_m3)] == 0.0)


def test_all_coordinate_and_concentration_shapes_match() -> None:
    result = _result()
    expected = (2, 2)
    arrays = (
        result.global_x_m,
        result.global_y_m,
        result.downwind_m,
        result.crosswind_m,
        result.status,
        result.mixture_kg_m3,
        result.mixture_mg_m3,
        result.mixture_ppmv,
        *result.component_kg_m3.values(),
        *result.component_mg_m3.values(),
        *result.component_ppmv.values(),
    )
    assert all(array.shape == expected for array in arrays)


def test_absolute_pressure_is_required() -> None:
    with pytest.raises(ValueError, match="absolute pressure"):
        convert_diagnostic_components(
            _grid(),
            _profile(),
            mole_fractions={"CH4": 0.2, "H2S": 0.8},
            molar_masses_kg_mol={"CH4": CH4_MW, "H2S": H2S_MW},
            ambient_pressure_pa_a=0.0,
            source_run_id="unit-run",
        )


def test_repeat_conversion_is_identical() -> None:
    first = _result()
    second = _result()
    assert np.array_equal(first.status, second.status)
    assert np.array_equal(first.mixture_ppmv, second.mixture_ppmv, equal_nan=True)
    for key in first.component_kg_m3:
        assert np.array_equal(first.component_kg_m3[key], second.component_kg_m3[key], equal_nan=True)
        assert np.array_equal(first.component_ppmv[key], second.component_ppmv[key], equal_nan=True)
