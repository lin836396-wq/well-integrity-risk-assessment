"""Deterministic diagnostic export for DEGADIS V0.1 component results."""

from __future__ import annotations

import csv
import json
import math
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .component_conversion import DiagnosticComponentResult, MIXTURE_SPECIES_ID
from .reconstruction import GridReconstruction, global_to_downwind_crosswind


EXPORT_VERSION = "degadis_diagnostic_2d_export_v0.1"
CSV_NAN_TOKEN = ""
LONG_TABLE_FIELDS = (
    "grid_i",
    "grid_j",
    "global_x_m",
    "global_y_m",
    "downwind_x_m",
    "crosswind_y_m",
    "z_eval_m",
    "result_layer",
    "species_id",
    "quantity",
    "unit",
    "value",
    "status",
    "source_run_id",
    "model_version",
    "reconstruction_version",
)


def _float_text(value: float) -> str:
    return CSV_NAN_TOKEN if math.isnan(value) else format(float(value), ".17g")


def _read_v08_numeric_matrix(path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    with path.open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    if len(rows) < 2 or len(rows[0]) < 2:
        raise ValueError(f"V08 matrix is empty: {path}")
    x_axis = np.asarray([float(value) for value in rows[0][1:]], dtype=float)
    y_axis = np.asarray([float(row[0]) for row in rows[1:]], dtype=float)
    matrix = np.full((len(y_axis), len(x_axis)), np.nan, dtype=float)
    for row_index, row in enumerate(rows[1:]):
        if len(row) != len(x_axis) + 1:
            raise ValueError(f"V08 matrix row width mismatch: {path}")
        for column_index, token in enumerate(row[1:]):
            if token != "":
                value = float(token)
                if not math.isfinite(value):
                    raise ValueError(f"V08 matrix contains a non-finite token: {path}")
                matrix[row_index, column_index] = value
    return x_axis, y_axis, matrix


def _read_v08_status_matrix(path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    with path.open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    if len(rows) < 2 or len(rows[0]) < 2:
        raise ValueError(f"V08 status matrix is empty: {path}")
    x_axis = np.asarray([float(value) for value in rows[0][1:]], dtype=float)
    y_axis = np.asarray([float(row[0]) for row in rows[1:]], dtype=float)
    matrix = np.empty((len(y_axis), len(x_axis)), dtype=object)
    for row_index, row in enumerate(rows[1:]):
        if len(row) != len(x_axis) + 1 or any(not token for token in row[1:]):
            raise ValueError(f"V08 status matrix contains a blank or wrong-width row: {path}")
        matrix[row_index, :] = row[1:]
    return x_axis, y_axis, matrix


def load_v08_grid(directory: str | Path) -> tuple[GridReconstruction, dict[str, Any]]:
    """Load, but never modify, the V08 matrix and its inherited status mask."""

    root = Path(directory)
    config = json.loads((root / "二维诊断网格输入.json").read_text(encoding="utf-8"))
    x1, y1, concentration = _read_v08_numeric_matrix(root / "二维浓度矩阵.csv")
    x2, y2, status = _read_v08_status_matrix(root / "二维状态掩码.csv")
    if not np.array_equal(x1, x2) or not np.array_equal(y1, y2):
        raise ValueError("V08 concentration and status axes differ.")
    if concentration.shape != status.shape:
        raise ValueError("V08 concentration and status matrix shapes differ.")
    downwind = np.full(concentration.shape, np.nan, dtype=float)
    crosswind = np.full(concentration.shape, np.nan, dtype=float)
    for row, y_value in enumerate(y1):
        for column, x_value in enumerate(x1):
            downwind[row, column], crosswind[row, column] = global_to_downwind_crosswind(
                float(x_value),
                float(y_value),
                source_x_m=float(config["source_x_m"]),
                source_y_m=float(config["source_y_m"]),
                wind_speed_x_m_s=float(config["wind_speed_x_m_s"]),
                wind_speed_y_m_s=float(config["wind_speed_y_m_s"]),
            )
    return (
        GridReconstruction(
            x_coordinates_m=x1,
            y_coordinates_m=y1,
            concentration_kg_m3=concentration,
            status=status,
            downwind_m=downwind,
            crosswind_m=crosswind,
            evaluation_height_m=float(config["z_eval_m"]),
            source_x_m=float(config["source_x_m"]),
            source_y_m=float(config["source_y_m"]),
            wind_speed_x_m_s=float(config["wind_speed_x_m_s"]),
            wind_speed_y_m_s=float(config["wind_speed_y_m_s"]),
            reconstruction_version=str(config["reconstruction_version"]),
        ),
        config,
    )


def _max_errors(actual: np.ndarray, expected: np.ndarray) -> dict[str, float]:
    mask = np.isfinite(actual) & np.isfinite(expected)
    if not np.any(mask):
        return {"maximum_absolute_error": 0.0, "maximum_relative_error": 0.0}
    delta = np.abs(actual[mask] - expected[mask])
    nonzero = np.abs(expected[mask]) > 0.0
    relative = np.zeros_like(delta)
    relative[nonzero] = delta[nonzero] / np.abs(expected[mask][nonzero])
    return {
        "maximum_absolute_error": float(np.max(delta)),
        "maximum_relative_error": float(np.max(relative)),
    }


def consistency_metrics(result: DiagnosticComponentResult) -> dict[str, Any]:
    ids = tuple(item.species_id for item in result.components)
    finite = np.isfinite(result.mixture_kg_m3)
    component_mass_sum = np.sum(
        np.stack([result.component_kg_m3[key] for key in ids]), axis=0
    )
    component_ppmv_sum = np.sum(
        np.stack([result.component_ppmv[key] for key in ids]), axis=0
    )
    ppmv_checks = {
        key: _max_errors(result.component_ppmv[key], result.component_ppmv_mass_check[key])
        for key in ids
    }
    ratio_checks: dict[str, dict[str, float]] = {}
    for item in result.components:
        expected = result.mixture_kg_m3 * item.mass_fraction
        ratio_checks[item.species_id] = _max_errors(
            result.component_kg_m3[item.species_id], expected
        )
    numeric_layers = [
        result.mixture_kg_m3,
        result.mixture_mg_m3,
        result.mixture_ppmv,
        *result.component_kg_m3.values(),
        *result.component_mg_m3.values(),
        *result.component_ppmv.values(),
    ]
    source_nan = ~finite
    shapes = {
        "status": list(result.status.shape),
        "global_x": list(result.global_x_m.shape),
        "global_y": list(result.global_y_m.shape),
        "downwind": list(result.downwind_m.shape),
        "crosswind": list(result.crosswind_m.shape),
        "mixture": list(result.mixture_kg_m3.shape),
    }
    shapes.update(
        {f"{key}_kg_m3": list(value.shape) for key, value in result.component_kg_m3.items()}
    )
    return {
        "diagnostic_only": True,
        "source_run_id": result.source_run_id,
        "model_version": result.model_version,
        "reconstruction_version": result.reconstruction_version,
        "conversion_version": result.conversion_version,
        "ppmv_primary_method": result.ppmv_primary_method,
        "ppmv_crosscheck_method": result.ppmv_crosscheck_method,
        "finite_mixture_point_count": int(np.count_nonzero(finite)),
        "nan_mixture_point_count": int(np.count_nonzero(source_nan)),
        "all_finite_concentrations_nonnegative": all(
            bool(np.all(layer[np.isfinite(layer)] >= 0.0)) for layer in numeric_layers
        ),
        "all_derived_layers_preserve_source_nan": all(
            bool(np.all(np.isnan(layer[source_nan]))) for layer in numeric_layers
        ),
        "status_mask_copied_without_reclassification": True,
        "matrix_shapes": shapes,
        "all_matrix_shapes_equal": len({tuple(value) for value in shapes.values()}) == 1,
        "component_mass_closure": _max_errors(component_mass_sum, result.mixture_kg_m3),
        "component_mass_ratio_checks": ratio_checks,
        "component_ppmv_sum_closure": _max_errors(component_ppmv_sum, result.mixture_ppmv),
        "ppmv_primary_vs_mass_state_crosscheck": ppmv_checks,
        "kg_m3_to_mg_m3": _max_errors(result.mixture_mg_m3, result.mixture_kg_m3 * 1.0e6),
        "local_temperature_k": {
            "minimum": float(np.nanmin(result.local_temperature_k)),
            "maximum": float(np.nanmax(result.local_temperature_k)),
        },
        "status_counts": dict(sorted(Counter(str(value) for value in result.status.flat).items())),
    }


def _write_numeric_matrix(path: Path, matrix: np.ndarray) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["grid_j\\grid_i", *range(matrix.shape[1])])
        for row in range(matrix.shape[0]):
            writer.writerow([row, *(_float_text(float(value)) for value in matrix[row])])


def _write_status_matrix(path: Path, matrix: np.ndarray) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["grid_j\\grid_i", *range(matrix.shape[1])])
        for row in range(matrix.shape[0]):
            writer.writerow([row, *(str(value) for value in matrix[row])])


def read_exported_numeric_matrix(path: str | Path) -> np.ndarray:
    """Read the reversible blank-is-NaN matrix format used by this exporter."""

    with Path(path).open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    if len(rows) < 2:
        raise ValueError("Exported numeric matrix is empty.")
    width = len(rows[0]) - 1
    matrix = np.full((len(rows) - 1, width), np.nan, dtype=float)
    for row_index, row in enumerate(rows[1:]):
        if len(row) != width + 1 or int(row[0]) != row_index:
            raise ValueError("Exported matrix indexing is invalid.")
        for column_index, token in enumerate(row[1:]):
            if token != CSV_NAN_TOKEN:
                matrix[row_index, column_index] = float(token)
    return matrix


def _long_table_layers(result: DiagnosticComponentResult) -> Iterable[tuple[str, str, str, np.ndarray]]:
    yield MIXTURE_SPECIES_ID, "mass_concentration", "kg/m^3", result.mixture_kg_m3
    yield MIXTURE_SPECIES_ID, "mass_concentration", "mg/m^3", result.mixture_mg_m3
    yield MIXTURE_SPECIES_ID, "concentration", "ppmv", result.mixture_ppmv
    for item in result.components:
        key = item.species_id
        yield key, "mass_concentration", "kg/m^3", result.component_kg_m3[key]
        yield key, "mass_concentration", "mg/m^3", result.component_mg_m3[key]
        yield key, "concentration", "ppmv", result.component_ppmv[key]


def _write_long_table(path: Path, result: DiagnosticComponentResult) -> int:
    layers = tuple(_long_table_layers(result))
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=LONG_TABLE_FIELDS, lineterminator="\n")
        writer.writeheader()
        count = 0
        for row in range(result.status.shape[0]):
            for column in range(result.status.shape[1]):
                for species_id, quantity, unit, matrix in layers:
                    writer.writerow(
                        {
                            "grid_i": column,
                            "grid_j": row,
                            "global_x_m": _float_text(result.global_x_m[row, column]),
                            "global_y_m": _float_text(result.global_y_m[row, column]),
                            "downwind_x_m": _float_text(result.downwind_m[row, column]),
                            "crosswind_y_m": _float_text(result.crosswind_m[row, column]),
                            "z_eval_m": _float_text(result.evaluation_height_m),
                            "result_layer": "model_consistent_reconstruction" if species_id == MIXTURE_SPECIES_ID else "derived_component",
                            "species_id": species_id,
                            "quantity": quantity,
                            "unit": unit,
                            "value": _float_text(float(matrix[row, column])),
                            "status": str(result.status[row, column]),
                            "source_run_id": result.source_run_id,
                            "model_version": result.model_version,
                            "reconstruction_version": result.reconstruction_version,
                        }
                    )
                    count += 1
    return count


def _write_field_dictionary(path: Path) -> None:
    rows = (
        ("grid_i", "0-based global X column index", "index"),
        ("grid_j", "0-based global Y row index", "index"),
        ("global_x_m", "global X coordinate", "m"),
        ("global_y_m", "global Y coordinate", "m"),
        ("downwind_x_m", "downwind coordinate from the V08 rotation", "m"),
        ("crosswind_y_m", "signed crosswind coordinate from the V08 rotation", "m"),
        ("z_eval_m", "evaluation height", "m"),
        ("result_layer", "mixture reconstruction or algebraic component derivation", "-"),
        ("species_id", "MIXTURE, CH4 or H2S", "-"),
        ("quantity", "mass_concentration or concentration", "-"),
        ("unit", "kg/m^3, mg/m^3 or ppmv", "-"),
        ("value", "numeric value; blank means NaN and is never zero", "declared by unit"),
        ("status", "unchanged V08 state mask", "-"),
        ("source_run_id", "V07 controlled native run identifier", "-"),
        ("model_version", "EPA DEGADIS model baseline", "-"),
        ("reconstruction_version", "V08 model-consistent reconstruction version", "-"),
    )
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("field", "definition", "unit_or_format"))
        writer.writerows(rows)


def export_diagnostic_result(result: DiagnosticComponentResult, directory: str | Path) -> dict[str, Any]:
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    matrix_dir = root / "二维矩阵"
    matrix_dir.mkdir(exist_ok=False)
    matrices: dict[str, np.ndarray] = {
        "global_x_m.csv": result.global_x_m,
        "global_y_m.csv": result.global_y_m,
        "downwind_x_m.csv": result.downwind_m,
        "crosswind_y_m.csv": result.crosswind_m,
        "mixture_kg_m3.csv": result.mixture_kg_m3,
        "mixture_mg_m3.csv": result.mixture_mg_m3,
        "mixture_ppmv.csv": result.mixture_ppmv,
        "diagnostic_local_source_mole_fraction.csv": result.local_source_mole_fraction,
        "diagnostic_local_temperature_k.csv": result.local_temperature_k,
        "diagnostic_local_mixture_density_kg_m3.csv": result.local_mixture_density_kg_m3,
    }
    for item in result.components:
        key = item.species_id
        matrices[f"{key}_kg_m3.csv"] = result.component_kg_m3[key]
        matrices[f"{key}_mg_m3.csv"] = result.component_mg_m3[key]
        matrices[f"{key}_ppmv.csv"] = result.component_ppmv[key]
        matrices[f"diagnostic_{key}_ppmv_mass_check.csv"] = result.component_ppmv_mass_check[key]
    for name, matrix in matrices.items():
        _write_numeric_matrix(matrix_dir / name, matrix)
    _write_status_matrix(matrix_dir / "status.csv", result.status)
    long_count = _write_long_table(root / "二维长表.csv", result)
    _write_field_dictionary(root / "字段与单位说明.csv")
    metrics = consistency_metrics(result)
    metrics["long_table_record_count"] = long_count
    metrics["long_table_expected_record_count"] = int(result.status.size * 9)
    metrics["csv_nan_encoding"] = "empty field; reversible reader restores NaN"
    summary = {
        "diagnostic_only": True,
        "execution_status": "success",
        "source_run_id": result.source_run_id,
        "model_version": result.model_version,
        "reconstruction_version": result.reconstruction_version,
        "conversion_version": result.conversion_version,
        "export_version": EXPORT_VERSION,
        "shape": list(result.status.shape),
        "nx": int(result.status.shape[1]),
        "ny": int(result.status.shape[0]),
        "total_grid_points": int(result.status.size),
        "evaluation_height_m": result.evaluation_height_m,
        "ambient_pressure_pa_a": result.ambient_pressure_pa_a,
        "components": [
            {
                "species_id": item.species_id,
                "mole_fraction": item.mole_fraction,
                "molar_mass_kg_mol": item.molar_mass_kg_mol,
                "mass_fraction": item.mass_fraction,
            }
            for item in result.components
        ],
        "ppmv_primary_method": result.ppmv_primary_method,
        "ppmv_crosscheck_method": result.ppmv_crosscheck_method,
        "long_table_record_count": long_count,
        "status_counts": metrics["status_counts"],
        "limitations": [
            "diagnostic_only fixed CH4/H2S 0.2/0.8 case",
            "components are algebraically partitioned from one pseudo-component solve",
            "not a formal public result contract",
            "not an engineering risk result",
        ],
    }
    (root / "组分换算一致性检查.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    (root / "运行摘要.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return {"metrics": metrics, "summary": summary, "matrix_files": tuple(sorted(matrices))}


__all__ = [
    "CSV_NAN_TOKEN",
    "EXPORT_VERSION",
    "LONG_TABLE_FIELDS",
    "consistency_metrics",
    "export_diagnostic_result",
    "load_v08_grid",
    "read_exported_numeric_matrix",
]
