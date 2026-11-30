from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import numpy as np

from contracts import M3InputSnapshot, write_snapshot_json
from modules.module3_dispersion.results import DispersionResult


def _safe_component_name(component_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", component_id).strip("_") or "component"


def _write_matrix(path: Path, values: np.ndarray, fmt: str = "%.17g") -> None:
    np.savetxt(path, values, delimiter=",", fmt=fmt)


def _summary_payload(result: DispersionResult) -> dict[str, object]:
    return {
        "run_id": result.run_id,
        "snapshot_id": result.snapshot_id,
        "scenario_id": result.scenario_id,
        "input_schema_version": result.input_schema_version,
        "model_version": result.model_version,
        "run_status": result.run_status,
        "started_at": result.started_at,
        "finished_at": result.finished_at,
        "component_ids": list(result.component_ids),
        "warnings": [item.as_dict() for item in result.warnings],
        "result_summary": result.result_summary,
    }


def export_result(
    result: DispersionResult,
    snapshot: M3InputSnapshot,
    output_dir: str | Path,
) -> tuple[Path, ...]:
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []

    snapshot_path = write_snapshot_json(snapshot, target / "m3_input_snapshot.json")
    paths.append(snapshot_path)

    summary_path = target / "run_summary.json"
    summary_path.write_text(
        json.dumps(_summary_payload(result), ensure_ascii=False, allow_nan=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    paths.append(summary_path)

    matrices: tuple[tuple[str, np.ndarray, str], ...] = (
        ("x_global_m.csv", result.x_global_m, "%.17g"),
        ("y_global_m.csv", result.y_global_m, "%.17g"),
        ("x_downwind_m.csv", result.x_downwind_m, "%.17g"),
        ("y_crosswind_m.csv", result.y_crosswind_m, "%.17g"),
        ("mixture_concentration_kg_m3.csv", result.mixture_concentration_kg_m3, "%.17g"),
        ("applicability_flag.csv", result.applicability_flag, "%s"),
    )
    for filename, matrix, fmt in matrices:
        path = target / filename
        _write_matrix(path, matrix, fmt)
        paths.append(path)

    for index, component_id in enumerate(result.component_ids):
        safe_id = _safe_component_name(component_id)
        component_matrices: tuple[tuple[str, np.ndarray], ...] = (
            (f"component_{safe_id}_kg_m3.csv", result.component_concentration_kg_m3[index]),
            (f"component_{safe_id}_mg_m3.csv", result.component_concentration_mg_m3[index]),
            (f"component_{safe_id}_ppmv.csv", result.component_concentration_ppmv[index]),
        )
        for filename, matrix in component_matrices:
            path = target / filename
            _write_matrix(path, matrix)
            paths.append(path)

    long_table_path = target / "long_results.csv"
    with long_table_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "scenario_id",
                "grid_i",
                "grid_j",
                "X",
                "Y",
                "z",
                "component_id",
                "concentration_value",
                "concentration_unit",
                "applicability_flag",
            ]
        )
        for i in range(result.ny):
            for j in range(result.nx):
                common = [
                    result.scenario_id,
                    i,
                    j,
                    float(result.x_global_m[i, j]),
                    float(result.y_global_m[i, j]),
                    snapshot.eval_height_m,
                ]
                flag = str(result.applicability_flag[i, j])
                writer.writerow(
                    common
                    + ["MIXTURE", float(result.mixture_concentration_kg_m3[i, j]), "kg/m3", flag]
                )
                for component_index, component_id in enumerate(result.component_ids):
                    writer.writerow(
                        common
                        + [
                            component_id,
                            float(result.component_concentration_kg_m3[component_index, i, j]),
                            "kg/m3",
                            flag,
                        ]
                    )
                    writer.writerow(
                        common
                        + [
                            component_id,
                            float(result.component_concentration_mg_m3[component_index, i, j]),
                            "mg/m3",
                            flag,
                        ]
                    )
                    writer.writerow(
                        common
                        + [
                            component_id,
                            float(result.component_concentration_ppmv[component_index, i, j]),
                            "ppmv",
                            flag,
                        ]
                    )
    paths.append(long_table_path)
    return tuple(paths)

