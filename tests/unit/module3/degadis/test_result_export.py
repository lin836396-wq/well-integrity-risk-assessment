from __future__ import annotations

import csv
import json
import math

import numpy as np

from modules.module3_dispersion.degadis.component_conversion import convert_diagnostic_components
from modules.module3_dispersion.degadis.result_export import (
    export_diagnostic_result,
    read_exported_numeric_matrix,
)
from modules.module3_dispersion.degadis.reconstruction import (
    RECONSTRUCTED,
    GridReconstruction,
    ProfileStation,
    ReconstructionProfile,
)


def _result():
    profile = ReconstructionProfile(
        stations=(
            ProfileStation(10.0, 0.2, 0.25, 1.16, 0.24, 303.0, 4.0, 3.0, 5.0),
            ProfileStation(20.0, 0.1, 0.12, 1.13, 0.24, 307.0, 6.0, 5.0, 7.0),
        ),
        alpha1=1.1,
        source_radius_m=2.0,
        ambient_air_density_kg_m3=1.1,
        humidity_kg_water_per_kg_dry_air=0.01,
        gas_molecular_weight_kg_kmol=30.4733,
        solver_stop_mole_fraction=0.01,
    )
    grid = GridReconstruction(
        x_coordinates_m=np.asarray([100.0, 110.0]),
        y_coordinates_m=np.asarray([200.0, 210.0]),
        concentration_kg_m3=np.asarray([[0.1, np.nan], [0.04, 0.02]]),
        status=np.asarray(
            [[RECONSTRUCTED, "unsolved_gap"], [RECONSTRUCTED, "below_output_threshold"]],
            dtype=object,
        ),
        downwind_m=np.asarray([[15.0, 5.0], [15.0, 15.0]]),
        crosswind_m=np.asarray([[0.0, 0.0], [3.0, -3.0]]),
        evaluation_height_m=0.5,
        source_x_m=0.0,
        source_y_m=0.0,
        wind_speed_x_m_s=1.0,
        wind_speed_y_m_s=0.0,
    )
    return convert_diagnostic_components(
        grid,
        profile,
        mole_fractions={"CH4": 0.2, "H2S": 0.8},
        molar_masses_kg_mol={"CH4": 0.0160425, "H2S": 0.034081},
        ambient_pressure_pa_a=101325.0,
        source_run_id="unit-run",
    )


def test_matrix_csv_round_trip_preserves_numbers_and_nan(tmp_path) -> None:
    result = _result()
    export_diagnostic_result(result, tmp_path / "export")
    restored = read_exported_numeric_matrix(tmp_path / "export" / "二维矩阵" / "H2S_ppmv.csv")
    assert np.array_equal(restored, result.component_ppmv["H2S"], equal_nan=True)
    assert math.isnan(restored[0, 1])
    text = (tmp_path / "export" / "二维矩阵" / "H2S_ppmv.csv").read_text(encoding="utf-8")
    assert "nan" not in text.lower()


def test_long_table_indices_coordinates_and_layers_match_matrices(tmp_path) -> None:
    result = _result()
    exported = export_diagnostic_result(result, tmp_path / "export")
    with (tmp_path / "export" / "二维长表.csv").open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 4 * 9
    assert exported["summary"]["long_table_record_count"] == 36
    selected = next(
        row
        for row in rows
        if row["grid_i"] == "0"
        and row["grid_j"] == "1"
        and row["species_id"] == "H2S"
        and row["unit"] == "kg/m^3"
    )
    assert float(selected["global_x_m"]) == result.global_x_m[1, 0]
    assert float(selected["global_y_m"]) == result.global_y_m[1, 0]
    assert float(selected["downwind_x_m"]) == result.downwind_m[1, 0]
    assert float(selected["crosswind_y_m"]) == result.crosswind_m[1, 0]
    assert float(selected["value"]) == result.component_kg_m3["H2S"][1, 0]
    assert selected["status"] == result.status[1, 0]
    assert selected["result_layer"] == "derived_component"


def test_long_table_blank_value_is_reversible_nan_not_zero(tmp_path) -> None:
    export_diagnostic_result(_result(), tmp_path / "export")
    with (tmp_path / "export" / "二维长表.csv").open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    unknown_rows = [row for row in rows if row["grid_i"] == "1" and row["grid_j"] == "0"]
    assert len(unknown_rows) == 9
    assert all(row["value"] == "" for row in unknown_rows)
    assert all(row["status"] == "unsolved_gap" for row in unknown_rows)


def test_export_metadata_never_calls_components_independent_solves(tmp_path) -> None:
    export_diagnostic_result(_result(), tmp_path / "export")
    summary = json.loads((tmp_path / "export" / "运行摘要.json").read_text(encoding="utf-8"))
    assert "components are algebraically partitioned from one pseudo-component solve" in summary["limitations"]
    with (tmp_path / "export" / "二维长表.csv").open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert {row["result_layer"] for row in rows if row["species_id"] != "MIXTURE"} == {"derived_component"}


def test_export_refuses_to_overwrite_existing_matrix_directory(tmp_path) -> None:
    target = tmp_path / "export"
    export_diagnostic_result(_result(), target)
    try:
        export_diagnostic_result(_result(), target)
    except FileExistsError:
        pass
    else:
        raise AssertionError("Exporter overwrote an existing diagnostic result directory.")
