from __future__ import annotations

import csv
import json
from datetime import datetime

from contracts import load_snapshot_json, write_snapshot_json
from modules.module2_scenario import build_snapshot
from modules.module3_dispersion import MODEL_VERSION, run_dispersion
from services import export_result


def test_module2_snapshot_to_independent_module3_run(
    standard_data: dict[str, object], tmp_path: object
) -> None:
    snapshot, report = build_snapshot(
        standard_data,
        snapshot_id="SNAP-TEST-0001",
        validated_at=datetime.fromisoformat("2026-09-08T09:00:00+08:00"),
    )
    assert report.can_snapshot
    snapshot_path = write_snapshot_json(snapshot, tmp_path / "input.json")

    loaded = load_snapshot_json(snapshot_path)
    result = run_dispersion(loaded)
    output_paths = export_result(result, loaded, tmp_path / "output")

    assert result.snapshot_id == "SNAP-TEST-0001"
    assert result.input_schema_version == "m3_input_v1.0"
    assert result.model_version == MODEL_VERSION
    assert result.run_status == "succeeded"
    assert result.result_summary["matrix_shape"] == [21, 41]
    assert len(output_paths) == 15

    summary = json.loads((tmp_path / "output" / "run_summary.json").read_text(encoding="utf-8"))
    assert summary["snapshot_id"] == "SNAP-TEST-0001"
    assert summary["run_status"] == "succeeded"

    with (tmp_path / "output" / "long_results.csv").open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        assert reader.fieldnames == [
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
        rows = list(reader)
    assert len(rows) == 861 * 7
    assert {row["concentration_unit"] for row in rows} == {"kg/m3", "mg/m3", "ppmv"}
