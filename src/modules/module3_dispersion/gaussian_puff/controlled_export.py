"""V24 non-snapshot export request, preflight and failure-safe CSV export.

This is a diagnostic V0.1 storage choice, not a frozen public result contract.
No physical equation is implemented here; selected frames and receptors use V23.
"""
from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime, timezone
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time
from typing import Annotated, Any, Literal
from uuid import uuid4

import numpy as np
from pydantic import BeforeValidator, Field, model_validator

from contracts.gaussian_puff_input import GaussianPuffInputSnapshot, validate_input
from contracts.gaussian_puff_validation import (
    Codes, Number, StrictBoolean, StrictInputModel, Text, immutable_array,
)
from . import dynamic_runner
from . import time_discretization as time_kernel
from .dynamic_results import DynamicRunError, SampledPeak, peak_order
from .resource_precheck import (
    ResourceBudget, ResourceDecision, ResourceEstimate, ResourceSelection,
    estimate_resources, evaluate_resource_budget, iter_output_puff_counts,
)


EXPORT_REQUEST_VERSION = "gaussian_puff_export_request_v0.1"
EXPORT_IMPLEMENTATION_VERSION = "gaussian_puff_controlled_export_v0.1"
Units = Annotated[tuple[Literal["kg/m3", "mg/m3", "ppmv"], ...],
                  BeforeValidator(immutable_array)]
Numbers = Annotated[tuple[Number, ...], BeforeValidator(immutable_array)]
Texts = Annotated[tuple[Text, ...], BeforeValidator(immutable_array)]


class DisplayMetadata(StrictInputModel):
    color_scale: Literal["linear", "log"] | None = None
    display_min: Number | None = None
    display_max: Number | None = None

    @model_validator(mode="after")
    def range_order(self):
        if (self.display_min is None) != (self.display_max is None):
            raise ValueError("显示上下限必须同时给出或同时省略")
        if self.display_min is not None and self.display_min >= self.display_max:
            raise ValueError("display_min必须小于display_max")
        return self


class ExportRequest(StrictInputModel):
    request_version: Literal["gaussian_puff_export_request_v0.1"]
    matrix_mode: Literal["none", "selected", "all"]
    output_times_s: Numbers
    evaluation_heights_m: Numbers
    species_ids: Texts
    units: Units
    export_mixture: StrictBoolean
    export_fixed_receptors: StrictBoolean
    export_frame_summary: StrictBoolean
    display_metadata: DisplayMetadata | None = None

    @model_validator(mode="after")
    def no_duplicates_or_ambiguity(self):
        for field in ("output_times_s", "evaluation_heights_m", "species_ids", "units"):
            values = getattr(self, field)
            if len(values) != len(set(values)):
                raise ValueError(f"{field}不得重复")
        if any(b <= a for a, b in zip(self.output_times_s, self.output_times_s[1:])):
            raise ValueError("output_times_s必须严格递增")
        if self.matrix_mode == "all":
            if any((self.output_times_s, self.evaluation_heights_m,
                    self.species_ids, self.units)) or not self.export_mixture:
                raise ValueError("matrix_mode=all已明确选择全部；各选择数组须为空且export_mixture必须为true")
        elif not self.output_times_s:
            raise ValueError("selected/none模式必须显式选择至少一个输出时刻")
        if self.matrix_mode == "selected":
            if not self.evaluation_heights_m or not self.units:
                raise ValueError("selected矩阵必须显式选择高度和单位")
            if not self.export_mixture and not self.species_ids:
                raise ValueError("selected矩阵必须选择混合物或至少一个组分")
        if self.matrix_mode == "none" and self.evaluation_heights_m and not self.export_frame_summary:
            raise ValueError("不导出矩阵或帧摘要时不得提供评价高度")
        if self.export_frame_summary and not self.evaluation_heights_m and self.matrix_mode != "all":
            raise ValueError("帧级摘要必须显式选择评价高度")
        if self.export_fixed_receptors and (not self.units or
                                             (not self.export_mixture and not self.species_ids)):
            raise ValueError("受体导出必须显式选择单位以及混合物或组分")
        return self


@dataclass(frozen=True, slots=True)
class ResolvedExportRequest:
    request: ExportRequest
    # None means the complete V20 axis.  Keeping this symbolic is essential:
    # preflight must not materialize a potentially enormous time tuple.
    output_times_s: tuple[float, ...] | None
    evaluation_heights_m: tuple[float, ...]
    evaluation_height_indices: tuple[int, ...]
    species_ids: tuple[str, ...]
    units: tuple[str, ...]
    export_mixture: bool
    export_fixed_receptors: bool
    export_frame_summary: bool
    matrix_mode: str


@dataclass(frozen=True, slots=True)
class ExportPreflight:
    snapshot: GaussianPuffInputSnapshot
    request: ResolvedExportRequest
    estimate: ResourceEstimate
    decision: ResourceDecision


@dataclass(frozen=True, slots=True)
class ExportRunResult:
    run_id: str
    execution_status: Literal["succeeded", "failed"]
    output_directory: str | None
    resource_precheck: ResourceDecision
    errors: tuple
    completed_frames: int
    artifact_count: int
    run_summary_sha256: str | None


def _jsonable(value):
    if is_dataclass(value):
        return {field.name: _jsonable(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, StrictInputModel):
        return _jsonable(value.model_dump(mode="json"))
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, np.generic):
        return value.item()
    return value


def _json_bytes(value):
    return (json.dumps(_jsonable(value), ensure_ascii=False, allow_nan=False,
                       sort_keys=True, indent=2) + "\n").encode("utf-8")


def _write_json(path, value):
    with path.open("xb") as stream:
        stream.write(_json_bytes(value))


def _write_csv(path, fieldnames, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            if any(isinstance(v, float) and not math.isfinite(v) for v in row.values()):
                raise DynamicRunError("csv", "JSON/CSV不得写入NaN或Infinity", "export_index_error")
            writer.writerow(row)


def _write_matrix(path, values):
    if not isinstance(values, np.ndarray) or values.dtype != np.float64 or values.ndim != 2:
        raise DynamicRunError("matrix", "导出矩阵必须为二维float64", "result_shape_error")
    if not np.all(np.isfinite(values)):
        raise DynamicRunError("matrix", "导出矩阵不得含NaN或Infinity", "result_shape_error")
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        np.savetxt(stream, values, delimiter=",", fmt="%.17g")


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _artifact(path, root):
    return {"relative_path": path.relative_to(root).as_posix(),
            "size_bytes": path.stat().st_size, "sha256": _sha256(path)}


def _resolve(snapshot, request) -> ResolvedExportRequest:
    data = GaussianPuffInputSnapshot.model_validate(snapshot)
    item = ExportRequest.model_validate(request)
    components = {component.component_id for component in data.components}
    if item.matrix_mode == "all":
        return ResolvedExportRequest(item, None, data.eval_heights_m,
            tuple(range(len(data.eval_heights_m))),
            tuple(component.component_id for component in data.components),
            ("kg/m3", "mg/m3", "ppmv"), True, item.export_fixed_receptors,
            item.export_frame_summary, item.matrix_mode)
    output_plan = time_kernel._output_plan(data)
    def output_time_exists(value):
        from fractions import Fraction
        exact = Fraction(str(value))
        if output_plan.explicit is not None:
            return exact in output_plan.explicit
        quotient = exact / output_plan.step
        return ((quotient.denominator == 1 and 0 <= quotient <= output_plan.regular_last_index)
                or (output_plan.count > output_plan.regular_last_index + 1
                    and exact == output_plan.end))
    if any(not output_time_exists(value) for value in item.output_times_s):
        raise DynamicRunError("output_times_s", "导出时刻必须真实存在于V20输出轴",
                              "export_index_error")
    height_indices = []
    for value in item.evaluation_heights_m:
        matches = [index for index, height in enumerate(data.eval_heights_m) if height == value]
        if len(matches) != 1:
            raise DynamicRunError("evaluation_heights_m", "高度必须与快照评价高度唯一精确对应",
                                  "export_index_error")
        height_indices.append(matches[0])
    if any(component not in components for component in item.species_ids):
        raise DynamicRunError("species_ids", "导出组分必须存在于快照气质",
                              "export_index_error")
    if item.export_fixed_receptors and not data.fixed_receptors:
        raise DynamicRunError("export_fixed_receptors", "快照没有固定受体",
                              "export_index_error")
    return ResolvedExportRequest(item, item.output_times_s, item.evaluation_heights_m,
        tuple(height_indices), item.species_ids, item.units, item.export_mixture,
        item.export_fixed_receptors, item.export_frame_summary, item.matrix_mode)


def _selection(resolved):
    variables = len(resolved.units) * (int(resolved.export_mixture) + len(resolved.species_ids))
    matrix_variables = variables if resolved.matrix_mode != "none" else 0
    return ResourceSelection(
        all_output_times=resolved.output_times_s is None,
        selected_output_times_s=resolved.output_times_s or (),
        selected_evaluation_height_count=len(resolved.evaluation_height_indices),
        selected_matrix_variable_count=matrix_variables,
        coordinate_matrix_count=2 if matrix_variables else 0,
        export_receptors=resolved.export_fixed_receptors,
        selected_receptor_variable_count=variables if resolved.export_fixed_receptors else 0,
        export_frame_summary=resolved.export_frame_summary,
    )


def preflight_export(snapshot: Any, request: Any, budget: Any = None) -> ExportPreflight:
    """Strict validation + pure estimation + policy decision; no output path."""
    data = GaussianPuffInputSnapshot.model_validate(snapshot)
    resolved = _resolve(data, request)
    estimate = estimate_resources(data, _selection(resolved))
    decision = evaluate_resource_budget(estimate, budget)
    return ExportPreflight(data, resolved, estimate, decision)


def _safe_run_id(value):
    if value is None:
        return "gprun_" + uuid4().hex
    if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", value):
        raise DynamicRunError("run_id", "run_id必须为1至96位纯ASCII安全标识", "input_error")
    return value


def _protected_destination(path):
    blocked = {"01_项目技术文档", "02_软件源代码", "03_基础与测试数据"}
    return any(part in blocked or "冻结" in part for part in path.parts)


def _value_group(frame_or_slice, scope, species_id):
    values = frame_or_slice.concentrations
    if scope == "mixture":
        return values.mixture
    return next(component.values for component in values.components
                if component.component_id == species_id)


def _unit_array(group, unit):
    return {"kg/m3": group.kg_m3, "mg/m3": group.mg_m3, "ppmv": group.ppmv}[unit]


def _issue_list(issues):
    return [_jsonable(issue) for issue in issues]


def _snapshot_hash(data):
    return hashlib.sha256(data.to_json(indent=2).encode("utf-8")).hexdigest()


def _iter_resolved_times(snapshot, resolved):
    if resolved.output_times_s is None:
        for selected_index, (_, output_time, _) in enumerate(iter_output_puff_counts(snapshot)):
            yield selected_index, output_time
    else:
        yield from enumerate(resolved.output_times_s)


def _verify_payload_manifest(root, expected_manifest_hash=None):
    lines = (root / "sha256_manifest.txt").read_text(encoding="utf-8").splitlines()
    listed = {}
    for line in lines:
        match = re.fullmatch(r"([a-f0-9]{64})  (.+)  (\d+)", line)
        if not match:
            raise DynamicRunError("sha256_manifest", "清单行格式无效", "export_index_error")
        path = root / Path(match[2])
        if not path.is_file() or path.stat().st_size != int(match[3]) or _sha256(path) != match[1]:
            raise DynamicRunError("sha256_manifest", f"文件缺失、大小或哈希不匹配：{match[2]}",
                                  "export_index_error")
        listed[match[2]] = match[1]
    actual = {path.relative_to(root).as_posix() for path in root.rglob("*")
              if path.is_file() and path.name not in {"sha256_manifest.txt", "run_summary.json"}}
    if actual != set(listed):
        raise DynamicRunError("sha256_manifest", "清单文件集合不完整", "export_index_error")
    manifest_hash = _sha256(root / "sha256_manifest.txt")
    if expected_manifest_hash is not None and manifest_hash != expected_manifest_hash:
        raise DynamicRunError("sha256_manifest", "摘要记录的清单哈希不匹配", "export_index_error")
    return listed


def verify_export_directory(directory):
    root = Path(directory)
    summary = json.loads((root / "run_summary.json").read_text(encoding="utf-8"))
    if summary["execution_status"] != "succeeded":
        raise DynamicRunError("run_summary", "运行未标记成功", "export_index_error")
    listed = _verify_payload_manifest(root, summary["manifest_sha256"])
    return {"execution_status": "succeeded", "listed_files": len(listed),
            "matched_files": len(listed), "differences": [],
            "run_summary_sha256": _sha256(root / "run_summary.json")}


def run_controlled_export(snapshot: Any, request: Any, output_parent: str | Path,
                          *, budget: Any = None, run_id: str | None = None) -> ExportRunResult:
    """Preflight before directory creation, then stream selected results to CSV."""
    preflight_started = time.perf_counter()
    preflight = preflight_export(snapshot, request, budget)
    preflight_seconds = time.perf_counter() - preflight_started
    identifier = _safe_run_id(run_id)
    if preflight.decision.decision == "block":
        return ExportRunResult(identifier, "failed", None, preflight.decision,
                               preflight.decision.errors, 0, 0, None)
    parent = Path(output_parent)
    if _protected_destination(parent.resolve(strict=False)):
        raise DynamicRunError("output_parent", "不得向技术文档、源码或输入数据目录写运行结果",
                              "export_index_error")
    incomplete = parent / (identifier + ".incomplete")
    succeeded = parent / identifier
    failed = parent / (identifier + ".failed")
    if any(path.exists() for path in (incomplete, succeeded, failed)):
        raise FileExistsError(f"run directory already exists for {identifier}")
    parent.mkdir(parents=True, exist_ok=True)
    incomplete.mkdir()
    started_at = datetime.now(timezone.utc).isoformat()
    compute_seconds = 0.0
    export_seconds = 0.0
    completed_frames = 0
    frame_rows, receptor_rows, matrix_rows = [], [], []
    global_peak: SampledPeak | None = None
    mass_error_max = 0.0
    try:
        export_started = time.perf_counter()
        (incomplete / "matrices").mkdir() if preflight.estimate.selected_matrix_count else None
        with (incomplete / "input_snapshot.json").open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(preflight.snapshot.to_json(indent=2))
        _write_json(incomplete / "resource_precheck.json", {
            "estimate": preflight.estimate, "decision": preflight.decision})
        selected_times = (None if preflight.request.output_times_s is None
                          else set(preflight.request.output_times_s))
        _write_csv(incomplete / "output_time_index.csv",
            ["output_index", "output_time_s", "puff_count", "selected"],
            ({"output_index": index, "output_time_s": output_time,
              "puff_count": puff_count,
              "selected": str(selected_times is None or output_time in selected_times).lower()}
             for index, output_time, puff_count in iter_output_puff_counts(preflight.snapshot)))
        export_seconds += time.perf_counter() - export_started
        coordinate_written = False
        for time_index, output_time in _iter_resolved_times(preflight.snapshot, preflight.request):
            for height, height_index in zip(preflight.request.evaluation_heights_m,
                                            preflight.request.evaluation_height_indices):
                calculation_started = time.perf_counter()
                frame = dynamic_runner._frame(preflight.snapshot, output_time, height_index)
                compute_seconds += time.perf_counter() - calculation_started
                completed_frames += 1
                expected_mass = preflight.snapshot.release_rate_kg_s * max(
                    0.0, min(output_time, preflight.snapshot.release_stop_time_s)
                    - preflight.snapshot.release_start_time_s)
                mass_error_max = max(mass_error_max, abs(frame.total_released_mass_kg - expected_mass))
                mix_peak = next(peak for peak in frame.sampled_peaks
                                if peak.scope == "mixture" and peak.unit == "kg/m3")
                if global_peak is None or peak_order(mix_peak) < peak_order(global_peak):
                    global_peak = mix_peak
                if preflight.request.export_frame_summary:
                    frame_rows.append({
                        "selected_time_index": time_index, "output_time_s": output_time,
                        "height_index": height_index, "evaluation_height_m": height,
                        "puff_count": frame.puff_count,
                        "cumulative_released_mass_kg": frame.total_released_mass_kg,
                        "mixture_sampled_max_kg_m3": mix_peak.value,
                        "max_global_x_m": mix_peak.global_x_m,
                        "max_global_y_m": mix_peak.global_y_m,
                        "natural_underflow_node_count": frame.natural_underflow_node_count,
                    })
                if preflight.request.matrix_mode == "none":
                    continue
                write_started = time.perf_counter()
                if not coordinate_written:
                    _write_matrix(incomplete / "matrices/X_global_m.csv", frame.x_global_m)
                    _write_matrix(incomplete / "matrices/Y_global_m.csv", frame.y_global_m)
                    coordinate_written = True
                groups = []
                if preflight.request.export_mixture:
                    groups.append(("mixture", None, frame.concentrations.mixture))
                groups.extend(("component", component_id,
                    next(component.values for component in frame.concentrations.components
                         if component.component_id == component_id))
                    for component_id in preflight.request.species_ids)
                for scope, species_id, values in groups:
                    species_token = ("mixture" if scope == "mixture" else
                                     "component_" + hashlib.sha256(species_id.encode("utf-8")).hexdigest()[:12])
                    for unit in preflight.request.units:
                        unit_token = unit.replace("/", "_")
                        name = f"t{time_index:06d}_h{height_index:04d}_{species_token}_{unit_token}.csv"
                        target = incomplete / "matrices" / name
                        array = _unit_array(values, unit)
                        _write_matrix(target, array)
                        matrix_rows.append({
                            "relative_path": target.relative_to(incomplete).as_posix(),
                            "selected_time_index": time_index, "output_time_s": output_time,
                            "height_index": height_index, "evaluation_height_m": height,
                            "scope": scope, "species_id": species_id or "",
                            "quantity": "mass_concentration" if unit != "ppmv" else "volume_fraction",
                            "unit": unit, "ny": array.shape[0], "nx": array.shape[1],
                        })
                export_seconds += time.perf_counter() - write_started
        if preflight.request.export_frame_summary:
            write_started = time.perf_counter()
            _write_csv(incomplete / "frame_summary.csv",
                ["selected_time_index", "output_time_s", "height_index", "evaluation_height_m",
                 "puff_count", "cumulative_released_mass_kg", "mixture_sampled_max_kg_m3",
                 "max_global_x_m", "max_global_y_m", "natural_underflow_node_count"], frame_rows)
            export_seconds += time.perf_counter() - write_started
        if matrix_rows:
            write_started = time.perf_counter()
            _write_csv(incomplete / "matrix_index.csv",
                ["relative_path", "selected_time_index", "output_time_s", "height_index",
                 "evaluation_height_m", "scope", "species_id", "quantity", "unit", "ny", "nx"],
                matrix_rows)
            export_seconds += time.perf_counter() - write_started
        if preflight.request.export_fixed_receptors:
            for time_index, output_time in _iter_resolved_times(preflight.snapshot, preflight.request):
                calculation_started = time.perf_counter()
                receptor_slice = dynamic_runner.evaluate_receptors_at_time(preflight.snapshot, output_time)
                compute_seconds += time.perf_counter() - calculation_started
                for receptor_index, receptor in enumerate(receptor_slice.receptors):
                    groups = []
                    if preflight.request.export_mixture:
                        groups.append(("mixture", None, receptor_slice.concentrations.mixture))
                    groups.extend(("component", component_id,
                        next(component.values for component in receptor_slice.concentrations.components
                             if component.component_id == component_id))
                        for component_id in preflight.request.species_ids)
                    for scope, species_id, values in groups:
                        for unit in preflight.request.units:
                            receptor_rows.append({
                                "selected_time_index": time_index, "output_time_s": output_time,
                                "receptor_id": receptor.receptor_id,
                                "receptor_name": receptor.receptor_name or "",
                                "global_x_m": receptor.global_x_m, "global_y_m": receptor.global_y_m,
                                "evaluation_height_m": receptor.evaluation_height_m,
                                "result_layer": "exact_fixed_receptor", "scope": scope,
                                "species_id": species_id or "", "unit": unit,
                                "value": float(_unit_array(values, unit)[receptor_index]),
                                "value_status": receptor_slice.value_status[receptor_index],
                                "applicability_flags": "|".join(receptor_slice.applicability_flags[receptor_index]),
                                "puff_count": receptor_slice.puff_count,
                            })
            write_started = time.perf_counter()
            _write_csv(incomplete / "fixed_receptor_time_series.csv",
                ["selected_time_index", "output_time_s", "receptor_id", "receptor_name",
                 "global_x_m", "global_y_m", "evaluation_height_m", "result_layer",
                 "scope", "species_id", "unit", "value", "value_status",
                 "applicability_flags", "puff_count"], receptor_rows)
            export_seconds += time.perf_counter() - write_started
        export_started = time.perf_counter()
        _write_json(incomplete / "selected_period_maximum.json",
            {"scope": "selected output times, heights and computed grid frames",
             "status": "computed" if global_peak is not None else "not_requested",
             "mixture_kg_m3": global_peak})
        validation = validate_input(preflight.snapshot)
        artifacts = [_artifact(path, incomplete) for path in sorted(incomplete.rglob("*"))
                     if path.is_file()]
        with (incomplete / "sha256_manifest.txt").open("x", encoding="utf-8", newline="\n") as stream:
            for item in artifacts:
                stream.write(f"{item['sha256']}  {item['relative_path']}  {item['size_bytes']}\n")
        # Verify payload before the final succeeded summary exists.
        for item in artifacts:
            path = incomplete / item["relative_path"]
            if _artifact(path, incomplete) != item:
                raise DynamicRunError("sha256_manifest", "写盘后文件哈希变化", "export_index_error")
        manifest_hash = _sha256(incomplete / "sha256_manifest.txt")
        artifacts.append(_artifact(incomplete / "sha256_manifest.txt", incomplete))
        finished_at = datetime.now(timezone.utc).isoformat()
        summary = {
            "run_id": identifier, "snapshot_id": preflight.snapshot.snapshot_id,
            "input_schema_version": preflight.snapshot.input_schema_version,
            "model_version": preflight.snapshot.model_version,
            "property_model_version": preflight.snapshot.regime_assessment.property_model_version,
            "export_implementation_version": EXPORT_IMPLEMENTATION_VERSION,
            "execution_status": "succeeded", "started_at": started_at, "finished_at": finished_at,
            "input_hash": _snapshot_hash(preflight.snapshot),
            "output_selection": preflight.request,
            "axes": {"x": {"count": preflight.estimate.grid_nx, "unit": "m"},
                     "y": {"count": preflight.estimate.grid_ny, "unit": "m"},
                     "z_values_m": preflight.request.evaluation_heights_m,
                     "output_times": ({"selection": "all_v20_output_times",
                                       "count": preflight.estimate.selected_output_time_count}
                                      if preflight.request.output_times_s is None else
                                      {"selection": "explicit",
                                       "values_s": preflight.request.output_times_s}),
                     "logical_matrix_shape": "[Ny,Nx]"},
            "resource_summary": {"estimate": preflight.estimate, "decision": preflight.decision,
                                 "actual_completed_frames": completed_frames},
            "mass_balance_summary": {"maximum_absolute_error_kg": mass_error_max},
            "warnings": _issue_list(validation.warnings) + _issue_list(preflight.decision.warnings),
            "confirmed_warning_codes": preflight.snapshot.confirmed_warning_codes,
            "errors": [], "artifacts": artifacts, "manifest_sha256": manifest_hash,
            "timings_seconds": {"preflight": preflight_seconds,
                "calculation": compute_seconds, "export": export_seconds,
                "total_before_summary": time.perf_counter() - preflight_started},
            "display_metadata": preflight.request.request.display_metadata,
            "formal_result_contract_frozen": False,
        }
        # Validate the complete payload before any succeeded summary exists.
        _verify_payload_manifest(incomplete, manifest_hash)
        # Succeeded is written last; it is intentionally not self-listed.
        _write_json(incomplete / "run_summary.json", summary)
        export_seconds += time.perf_counter() - export_started
        summary_hash = _sha256(incomplete / "run_summary.json")
        incomplete.rename(succeeded)
        return ExportRunResult(identifier, "succeeded", str(succeeded), preflight.decision,
            (), completed_frames, len(artifacts) + 1, summary_hash)
    except Exception as exc:
        issue = getattr(exc, "issues", ())
        errors = _issue_list(issue) if issue else [{
            "code": "export_failed", "field": "controlled_export",
            "message": f"{type(exc).__name__}: {exc}", "severity": "error",
            "suggested_action": "保留失败目录并核对错误；不得将部分文件标记为成功。",
        }]
        if incomplete.exists():
            failed_summary = {
                "run_id": identifier, "snapshot_id": preflight.snapshot.snapshot_id,
                "input_schema_version": preflight.snapshot.input_schema_version,
                "model_version": preflight.snapshot.model_version,
                "export_implementation_version": EXPORT_IMPLEMENTATION_VERSION,
                "execution_status": "failed", "started_at": started_at,
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "resource_summary": {"estimate": preflight.estimate, "decision": preflight.decision},
                "completed_frames": completed_frames, "errors": errors,
                "partial_files_are_not_formal_results": True,
            }
            _write_json(incomplete / "run_summary.json", failed_summary)
            incomplete.rename(failed)
        return ExportRunResult(identifier, "failed", str(failed) if failed.exists() else None,
            preflight.decision, tuple(errors), completed_frames, 0, None)
