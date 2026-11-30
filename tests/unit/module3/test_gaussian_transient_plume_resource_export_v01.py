from __future__ import annotations

import csv
import json
import math
import shutil
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest
from pydantic import ValidationError

from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
from modules.module3_dispersion.gaussian_transient_plume.controlled_export import (
    EXPORT_REQUEST_SCHEMA_VERSION,
    ExportRequest,
    run_controlled_export,
)
from modules.module3_dispersion.gaussian_transient_plume.dynamic_runner import (
    iter_transient_plume_frames,
)
from modules.module3_dispersion.gaussian_transient_plume.resource_precheck import (
    BUDGET_SCHEMA_VERSION,
    ResourceBudget,
    estimate_resources,
    precheck_resources,
)


ROOT = Path(__file__).resolve().parents[4]
V34 = ROOT / "04_计算与测试结果" / "34_高斯有限持续烟羽资源导出与内部验收_V0.1"
SNAPSHOT = V34 / "验收输入快照.json"
PREREG = V34 / "验收预登记.json"
TEST_OUTPUT = ROOT / "04_计算与测试结果/36_高斯有限持续烟羽独立审查阻断修复_V0.1.1/legacy_test_runs"


def snapshot(**updates):
    raw = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    raw.update(updates)
    return GaussianTransientPlumeInputSnapshot.model_validate(raw)


def budget(**updates):
    raw = json.loads(PREREG.read_text(encoding="utf-8"))["budget"]
    raw.update(updates)
    return ResourceBudget.model_validate(raw)


def request(**updates):
    raw = {
        "request_schema_version": EXPORT_REQUEST_SCHEMA_VERSION,
        "run_id": f"test-{uuid4().hex}",
        "output_times_s": [0.0, 20.0, 25.0],
        "evaluation_heights_m": [0.0],
        "species_ids": ["mixture", "H2S"],
        "units": ["kg_m3", "ppmv"],
        "export_concentration_matrices": True,
        "export_state_matrices": True,
        "export_coordinate_matrices": True,
        "export_receptor_time_series": True,
        "export_summary": True,
        "export_long_table": False,
    }
    raw.update(updates)
    return ExportRequest.model_validate(raw)


@pytest.fixture(autouse=True)
def clean_test_output():
    if TEST_OUTPUT.exists():
        shutil.rmtree(TEST_OUTPUT)
    yield
    if TEST_OUTPUT.exists():
        shutil.rmtree(TEST_OUTPUT)


def test_resource_estimate_exact_registered_small_case():
    result = estimate_resources(snapshot(), request())
    assert (result.nx, result.ny, result.grid_points) == (17, 17, 289)
    assert (result.output_times, result.evaluation_heights, result.output_frames) == (8, 2, 16)
    assert (result.components, result.concentration_units, result.fixed_receptors) == (2, 3, 8)
    assert (result.numeric_matrices_per_frame, result.state_masks_per_frame) == (13, 4)
    assert result.full_retention_matrix_count == 272
    assert result.long_table_records == 3 * 289 * 4
    assert result.receptor_records == 3 * 8 * 4
    assert result.selected_output_files == 8 + 12 + 6 + 4 + 1
    assert result.byte_unit_basis == "binary_iec"


def test_unconfigured_budget_is_not_pass_and_returns_estimate():
    result = precheck_resources(snapshot(), request(), None)
    assert result.resource_status == "not_configured"
    assert not result.allowed
    assert result.issue_code == "resource_precheck_error"
    assert result.estimate.grid_points == 289


def test_explicit_registered_budget_passes_with_all_decisions():
    result = precheck_resources(snapshot(), request(), budget())
    assert result.resource_status == "pass"
    assert result.allowed
    assert len(result.decisions) == 16
    assert all(item.passed and 0 <= item.utilization_ratio <= 1 for item in result.decisions)


LIMITS = [
    ("max_grid_points", "grid_points"),
    ("max_output_times", "output_times"),
    ("max_evaluation_heights", "evaluation_heights"),
    ("max_output_frames", "output_frames"),
    ("max_components", "components"),
    ("max_concentration_units", "concentration_units"),
    ("max_fixed_receptors", "fixed_receptors"),
    ("max_numeric_matrices_per_frame", "numeric_matrices_per_frame"),
    ("max_state_masks_per_frame", "state_masks_per_frame"),
    ("max_full_retention_matrix_count", "full_retention_matrix_count"),
    ("max_long_table_records", "long_table_records"),
    ("max_streaming_working_set_bytes", "streaming_working_set_bytes"),
    ("max_full_retention_bytes", "full_retention_bytes"),
    ("max_receptor_records", "receptor_records"),
    ("max_estimated_output_bytes", "estimated_output_bytes"),
    ("max_selected_output_files", "selected_output_files"),
]


@pytest.mark.parametrize("limit,metric", LIMITS)
def test_each_explicit_budget_limit_fails_closed(limit, metric):
    data = snapshot()
    selection = request()
    estimate = estimate_resources(data, selection)
    result = precheck_resources(
        data, selection, budget(**{limit: getattr(estimate, metric) - 1})
    )
    assert result.resource_status == "blocked"
    assert metric in result.blocking_metrics
    assert next(item for item in result.decisions if item.metric == metric).passed is False


@pytest.mark.parametrize("bad", [True, 0, -1, 1.0, "100", math.nan, math.inf])
def test_budget_values_are_strict_positive_integers(bad):
    with pytest.raises(ValidationError):
        budget(max_grid_points=bad)


def test_budget_unknown_field_and_wrong_schema_fail():
    raw = json.loads(PREREG.read_text(encoding="utf-8"))["budget"]
    raw["puff_count"] = 1
    with pytest.raises(ValidationError):
        ResourceBudget.model_validate(raw)
    raw.pop("puff_count")
    raw["budget_schema_version"] = "wrong"
    with pytest.raises(ValidationError):
        ResourceBudget.model_validate(raw)


@pytest.mark.parametrize("field,bad", [
    ("output_times_s", []),
    ("evaluation_heights_m", []),
    ("species_ids", []),
    ("units", []),
    ("output_times_s", [20.0, 20.0]),
    ("evaluation_heights_m", [0.0, 0.0]),
    ("species_ids", ["mixture", "mixture"]),
    ("units", ["kg_m3", "kg_m3"]),
])
def test_export_selection_empty_or_duplicate_fails(field, bad):
    with pytest.raises(ValidationError):
        request(**{field: bad})


@pytest.mark.parametrize("field,bad", [
    ("export_summary", "true"), ("export_long_table", 1),
    ("output_times_s", ["20"]), ("evaluation_heights_m", [True]),
])
def test_export_request_strict_types(field, bad):
    with pytest.raises(ValidationError):
        request(**{field: bad})


@pytest.mark.parametrize("run_id", ["../evil", "a/b", "a\\b", ".", "含硫", "x" * 65])
def test_run_id_path_traversal_and_non_ascii_rejected(run_id):
    with pytest.raises(ValidationError):
        request(run_id=run_id)


def test_request_unknown_field_and_illegal_unit_rejected():
    raw = request().model_dump()
    raw["unknown"] = 1
    with pytest.raises(ValidationError):
        ExportRequest.model_validate(raw)
    with pytest.raises(ValidationError):
        request(units=["g_m3"])


@pytest.mark.parametrize("field,value", [
    ("output_times_s", [1.0]),
    ("evaluation_heights_m", [1.0]),
    ("species_ids", ["SO2"]),
])
def test_selection_not_defined_by_snapshot_fails_before_directory(field, value):
    selection = request(**{field: value})
    with pytest.raises(ValueError):
        run_controlled_export(
            snapshot(), export_request=selection, resource_budget=budget(),
            output_root=TEST_OUTPUT,
        )
    assert not TEST_OUTPUT.exists()


def test_unconfigured_and_overlimit_block_before_directory_and_calculation(monkeypatch):
    calls = 0
    def forbidden(*args, **kwargs):
        nonlocal calls
        calls += 1
        raise AssertionError("calculation must not start")
    monkeypatch.setattr(
        "modules.module3_dispersion.gaussian_transient_plume.controlled_export."
        "iter_transient_plume_frames", forbidden,
    )
    first = run_controlled_export(
        snapshot(), export_request=request(), resource_budget=None, output_root=TEST_OUTPUT
    )
    second = run_controlled_export(
        snapshot(), export_request=request(), resource_budget=budget(max_grid_points=1),
        output_root=TEST_OUTPUT,
    )
    assert first.run_status == second.run_status == "blocked"
    assert first.result_directories_created == second.result_directories_created == 0
    assert first.concentration_calculation_calls == second.concentration_calculation_calls == 0
    assert calls == 0
    assert not TEST_OUTPUT.exists()


def test_output_root_must_be_literal_project_results_path():
    with pytest.raises(ValueError):
        run_controlled_export(
            snapshot(), export_request=request(), resource_budget=budget(),
            output_root=ROOT / "02_软件源代码" / "bad",
        )
    with pytest.raises(ValueError):
        run_controlled_export(
            snapshot(), export_request=request(), resource_budget=budget(),
            output_root="%TEMP%/bad",
        )


def test_small_controlled_export_success_roundtrip_and_no_overwrite():
    selection = request(run_id="small-controlled-test")
    first = run_controlled_export(
        snapshot(), export_request=selection, resource_budget=budget(),
        output_root=TEST_OUTPUT,
    )
    assert first.run_status == "success", first.message
    directory = Path(first.success_directory)
    assert directory.name == "small-controlled-test"
    required = {
        "input_snapshot.json", "run_summary.json", "resource_precheck.json",
        "export_request.json", "warnings.json", "result_files.json",
        "sha256_manifest.txt", "receptor_time_series.csv",
    }
    assert required <= {item.name for item in directory.iterdir()}
    summary = json.loads((directory / "run_summary.json").read_text(encoding="utf-8"))
    assert summary["run_status"] == "success"
    assert summary["matrix_direction"] == "[Ny,Nx]"
    assert summary["nx"] == summary["ny"] == 17
    second = run_controlled_export(
        snapshot(), export_request=selection, resource_budget=budget(),
        output_root=TEST_OUTPUT,
    )
    assert second.run_status == "blocked"
    assert second.concentration_calculation_calls == 0
    assert second.result_directories_created == 0


def test_csv_blank_nan_zero_state_and_ny_nx_roundtrip():
    outcome = run_controlled_export(
        snapshot(), export_request=request(run_id="roundtrip-test"),
        resource_budget=budget(), output_root=TEST_OUTPUT,
    )
    assert outcome.run_status == "success", outcome.message
    directory = Path(outcome.success_directory)
    matrix = directory / "concentration_t0000_h000_s000_u00.csv"
    rows = list(csv.reader(matrix.open("r", encoding="utf-8", newline="")))
    assert len(rows) == 17 and all(len(row) == 17 for row in rows)
    assert any(value == "" for row in rows for value in row)
    assert any(value == "0" for row in rows for value in row)
    states = list(csv.reader((directory / "state_t0000_h000.csv").open(
        "r", encoding="utf-8", newline=""
    )))
    assert len(states) == 17 and all(len(row) == 17 for row in states)
    assert "upwind_or_source_zone" in {value for row in states for value in row}
    x = np.asarray([[float(value) for value in row] for row in csv.reader(
        (directory / "coordinate_global_x_m.csv").open("r", encoding="utf-8")
    )])
    y = np.asarray([[float(value) for value in row] for row in csv.reader(
        (directory / "coordinate_global_y_m.csv").open("r", encoding="utf-8")
    )])
    np.testing.assert_array_equal(x[0], np.arange(-50.0, 111.0, 10.0))
    np.testing.assert_array_equal(y[:, 0], np.arange(-55.0, 106.0, 10.0))


def test_write_failure_and_integrity_failure_never_commit_success(monkeypatch):
    import modules.module3_dispersion.gaussian_transient_plume.controlled_export as module
    original = module._write_json
    calls = 0
    def fail_first(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("injected write failure")
        return original(*args, **kwargs)
    monkeypatch.setattr(module, "_write_json", fail_first)
    first = run_controlled_export(
        snapshot(), export_request=request(run_id="write-fail"),
        resource_budget=budget(), output_root=TEST_OUTPUT,
    )
    assert first.run_status == "failed"
    assert first.success_directory is None
    assert Path(first.failed_directory).name.endswith(".failed")
    monkeypatch.setattr(module, "_write_json", original)
    monkeypatch.setattr(module, "_verify_manifest", lambda path: (_ for _ in ()).throw(
        IOError("injected integrity failure")
    ))
    second = run_controlled_export(
        snapshot(), export_request=request(run_id="integrity-fail"),
        resource_budget=budget(), output_root=TEST_OUTPUT,
    )
    assert second.run_status == "failed"
    assert second.success_directory is None
    assert Path(second.failed_directory).name.endswith(".failed")


def test_coarse_and_fine_common_nodes_are_identical_all_variables_and_states():
    fine = snapshot()
    coarse = fine.model_copy(update={"grid_dx_m": 20.0, "grid_dy_m": 20.0})
    fine_frame = next(item for item in iter_transient_plume_frames(fine)
                      if item.output_time_s == 20.0 and item.evaluation_height_m == 0.0)
    coarse_frame = next(item for item in iter_transient_plume_frames(coarse)
                        if item.output_time_s == 20.0 and item.evaluation_height_m == 0.0)
    fine_index = {
        (float(fine_frame.field.global_x_m[i, j]), float(fine_frame.field.global_y_m[i, j])): (i, j)
        for i, j in np.ndindex(fine_frame.field.mixture_kg_m3.shape)
    }
    for i, j in np.ndindex(coarse_frame.field.mixture_kg_m3.shape):
        key = (float(coarse_frame.field.global_x_m[i, j]), float(coarse_frame.field.global_y_m[i, j]))
        fi, fj = fine_index[key]
        assert coarse_frame.field.mixture_kg_m3[i, j] == fine_frame.field.mixture_kg_m3[fi, fj] or (
            math.isnan(coarse_frame.field.mixture_kg_m3[i, j]) and math.isnan(fine_frame.field.mixture_kg_m3[fi, fj])
        )
        assert coarse_frame.field.propagation_state[i, j] is fine_frame.field.propagation_state[fi, fj]
        assert coarse_frame.field.value_status[i, j] is fine_frame.field.value_status[fi, fj]
        assert coarse_frame.field.near_source_warning[i, j] == fine_frame.field.near_source_warning[fi, fj]
        for c, f in zip(coarse_frame.concentrations.components, fine_frame.concentrations.components):
            for unit in ("kg_m3", "mg_m3", "ppmv"):
                cv = getattr(c.concentration, unit)[i, j]
                fv = getattr(f.concentration, unit)[fi, fj]
                assert cv == fv or (math.isnan(cv) and math.isnan(fv))


def test_resource_model_has_no_old_puff_or_sigma_x_metrics():
    fields = set(estimate_resources(snapshot(), request()).to_dict())
    assert not fields & {"puff_count", "active_puff_count", "puff_grid_contribution_count", "sigma_x"}
