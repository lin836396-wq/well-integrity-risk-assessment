"""Fail-closed resource-gated export for transient-plume prototype results."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
import io
from dataclasses import asdict, dataclass, is_dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import uuid4

import numpy as np
from pydantic import BeforeValidator, Field, field_validator, model_validator

from contracts.gaussian_transient_plume_input import (
    GaussianTransientPlumeInputSnapshot,
    derive_output_times,
    validate_input,
)
from contracts.gaussian_transient_plume_validation import (
    Number,
    StrictBoolean,
    StrictInputModel,
    Text,
    immutable_array,
)

from .dynamic_runner import (
    iter_transient_plume_frames,
    iter_transient_receptor_time_series,
)
from .resource_precheck import ResourceBudget, ResourcePrecheckResult, precheck_resources, is_output_time, iter_output_times
from .dynamic_results import NumericalResultError, IMPLEMENTATION_VERSION
from .result_validation import validated_frame, validated_receptor, validate_serialized_value


EXPORT_REQUEST_SCHEMA_VERSION = "gaussian_transient_plume_export_request_v0.1"
RESULT_SCHEMA_VERSION = "gaussian_transient_plume_result_v0.1"
_PROJECT_ROOT = Path(__file__).resolve().parents[5]
_ALLOWED_OUTPUT_PARENT = (_PROJECT_ROOT / "04_计算与测试结果").resolve()
_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

Numbers = Annotated[tuple[Number, ...], Field(min_length=1), BeforeValidator(immutable_array)]
Texts = Annotated[tuple[Text, ...], Field(min_length=1), BeforeValidator(immutable_array)]
Units = Annotated[
    tuple[Literal["kg_m3", "mg_m3", "ppmv"], ...],
    Field(min_length=1),
    BeforeValidator(immutable_array),
]


class ExportRequest(StrictInputModel):
    request_schema_version: Literal[EXPORT_REQUEST_SCHEMA_VERSION]
    run_id: Text
    output_times_s: Numbers
    evaluation_heights_m: Numbers
    species_ids: Texts
    units: Units
    export_concentration_matrices: StrictBoolean
    export_state_matrices: StrictBoolean
    export_coordinate_matrices: StrictBoolean
    export_receptor_time_series: StrictBoolean
    export_summary: StrictBoolean
    export_long_table: StrictBoolean

    @field_validator("run_id")
    @classmethod
    def safe_run_id(cls, value: str) -> str:
        if not _RUN_ID.fullmatch(value):
            raise ValueError("run_id只允许ASCII字母、数字、下划线和连字符")
        return value

    @model_validator(mode="after")
    def unique_nonempty_selection(self):
        for name in ("output_times_s", "evaluation_heights_m", "species_ids", "units"):
            values = getattr(self, name)
            if len(values) != len(set(values)):
                raise ValueError(f"{name}不得重复")
        if any(b <= a for a, b in zip(self.output_times_s, self.output_times_s[1:])):
            raise ValueError("output_times_s必须严格递增")
        if not any((
            self.export_concentration_matrices,
            self.export_state_matrices,
            self.export_coordinate_matrices,
            self.export_receptor_time_series,
            self.export_summary,
            self.export_long_table,
        )):
            raise ValueError("至少选择一种输出")
        return self


@dataclass(frozen=True, slots=True)
class ExportOutcome:
    run_status: Literal["success", "blocked", "failed"]
    run_id: str
    success_directory: str | None
    failed_directory: str | None
    resource_precheck: ResourcePrecheckResult
    issue_code: str | None
    message: str
    concentration_calculation_calls: int
    result_directories_created: int
    error: dict | None = None


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump") and callable(value.model_dump):
        return _jsonable(value.model_dump())
    if is_dataclass(value):
        return _jsonable(asdict(value))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, np.ndarray):
        return _jsonable(value.tolist())
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        if math.isinf(value):
            raise NumericalResultError("json", "Infinity不允许进入导出JSON")
        raise NumericalResultError("json", "摘要或元数据不得含NaN；已定义未知值应为None")
    if isinstance(value, np.generic):
        return _jsonable(value.item())
    return value


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(_jsonable(value), ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def _float_text(value: float) -> str:
    if math.isnan(value):
        return ""
    if not math.isfinite(value):
        raise ValueError("infinite values cannot be exported")
    return format(value, ".17g")


def _write_numeric_matrix(path: Path, values: np.ndarray) -> None:
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 2:
        raise ValueError("matrix export requires [Ny,Nx]")
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        for row in array:
            writer.writerow([_float_text(float(value)) for value in row])
    loaded = _read_numeric_matrix(path)
    if not np.array_equal(array, loaded, equal_nan=True):
        raise IOError(f"numeric matrix round-trip mismatch: {path.name}")


def _read_numeric_matrix(path: Path) -> np.ndarray:
    rows: list[list[float]] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.reader(handle):
            rows.append([math.nan if value == "" else float(value) for value in row])
    if not rows or len({len(row) for row in rows}) != 1:
        raise IOError(f"invalid matrix CSV: {path.name}")
    return np.asarray(rows, dtype=np.float64)


def _write_text_matrix(path: Path, values: np.ndarray) -> None:
    array = np.asarray(values, dtype=object)
    if array.ndim != 2:
        raise ValueError("state export requires [Ny,Nx]")
    expected = [[item.value if isinstance(item, Enum) else str(item) for item in row]
                for row in array]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerows(expected)
    with path.open("r", encoding="utf-8", newline="") as handle:
        if list(csv.reader(handle)) != expected:
            raise IOError(f"state matrix round-trip mismatch: {path.name}")


def _write_bool_matrix(path: Path, values: np.ndarray) -> None:
    array = np.asarray(values, dtype=bool)
    expected = [["true" if item else "false" for item in row] for row in array]
    with path.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle, lineterminator="\n").writerows(expected)
    with path.open("r", encoding="utf-8", newline="") as handle:
        if list(csv.reader(handle)) != expected:
            raise IOError(f"boolean matrix round-trip mismatch: {path.name}")


def _validated_request(
    snapshot: GaussianTransientPlumeInputSnapshot,
    request: ExportRequest,
) -> tuple[GaussianTransientPlumeInputSnapshot, ExportRequest]:
    data = GaussianTransientPlumeInputSnapshot.model_validate(snapshot)
    report = validate_input(data)
    if report.errors:
        raise ValueError("snapshot validation failed")
    selection = ExportRequest.model_validate(request)
    allowed_heights = set(data.eval_heights_m)
    allowed_species = {"mixture", *(item.component_id for item in data.components)}
    if not all(is_output_time(data, t) for t in selection.output_times_s):
        raise ValueError("export request contains a time outside the output-time set")
    if not set(selection.evaluation_heights_m) <= allowed_heights:
        raise ValueError("export request contains an undefined evaluation height")
    if not set(selection.species_ids) <= allowed_species:
        raise ValueError("export request contains an undefined species")
    return data, selection


def _safe_output_root(output_root: str | Path) -> Path:
    if type(output_root) is not str and not isinstance(output_root, Path):
        raise TypeError("output_root must be a literal str or Path")
    raw = str(output_root)
    if any(token in raw for token in ("%", "$", "~", "*", "?")):
        raise ValueError("output_root cannot contain variables, home aliases, or wildcards")
    resolved = Path(raw).resolve()
    try:
        resolved.relative_to(_ALLOWED_OUTPUT_PARENT)
    except ValueError as exc:
        raise ValueError("output_root must stay under project 04_计算与测试结果") from exc
    return resolved


def _concentration_array(frame, species_id: str, unit: str) -> np.ndarray:
    if species_id == "mixture":
        values = frame.concentrations.mixture
    else:
        values = next(
            item.concentration for item in frame.concentrations.components
            if item.component_id == species_id
        )
    return np.asarray(getattr(values, unit), dtype=np.float64)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_manifest(staging: Path) -> None:
    files = sorted(path for path in staging.iterdir()
                   if path.is_file() and path.name != "sha256_manifest.txt")
    lines = ["# SHA-256  relative_path  size_bytes"]
    lines.extend(f"{_sha256(path)}  {path.name}  {path.stat().st_size}" for path in files)
    (staging / "sha256_manifest.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _verify_manifest(staging: Path) -> None:
    manifest = staging / "sha256_manifest.txt"
    if not manifest.is_file():
        raise IOError("missing sha256 manifest")
    count = 0
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or not line:
            continue
        digest, name, size = line.split("  ")
        target = staging / name
        if not target.is_file() or _sha256(target) != digest or target.stat().st_size != int(size):
            raise IOError(f"manifest mismatch: {name}")
        count += 1
    if count == 0:
        raise IOError("empty sha256 manifest")


def _failure_directory(root: Path, run_id: str) -> Path:
    primary = root / f"{run_id}.failed"
    return primary if not primary.exists() else root / f"{run_id}.{uuid4().hex}.failed"


def _expected_plan(data, request):
    plan = [(n, ("common", n)) for n in (
        "input_snapshot.json", "resource_precheck.json", "export_request.json",
        "warnings.json", "run_summary.json", "result_files.json",
        "expected_artifacts.json", "sha256_manifest.txt")]
    if request.export_coordinate_matrices:
        plan += [(f"coordinate_{n}.csv", ("coordinate",n)) for n in
                 ("global_x_m","global_y_m","downwind_x_m","crosswind_y_m")]
    for ti,t in enumerate(request.output_times_s):
        for h in request.evaluation_heights_m:
            hi=data.eval_heights_m.index(h)
            prefix=f"t{ti:04d}_h{hi:03d}"
            if request.export_state_matrices:
                plan += [(f"{kind}_{prefix}.csv",(kind,t,hi)) for kind in ("state","near_source")]
            if request.export_concentration_matrices:
                plan += [(f"concentration_{prefix}_s{si:03d}_u{ui:02d}.csv",("concentration",t,hi,s,u))
                    for si,s in enumerate(request.species_ids) for ui,u in enumerate(request.units)]
    if request.export_receptor_time_series:plan.append(("receptor_time_series.csv",("receptors",)))
    if request.export_long_table:plan.append(("long_table.csv",("long_table",)))
    if len({n for n,k in plan})!=len(plan) or len({k for n,k in plan})!=len(plan):
        raise ValueError("duplicate artifact logical key")
    return tuple(plan)


def _verify_expected(staging, plan, *, manifest_present):
    expected={n for n,k in plan if manifest_present or n!="sha256_manifest.txt"}
    actual={p.name for p in staging.iterdir() if p.is_file()}
    if actual!=expected or any(not p.is_file() for p in staging.iterdir()):
        raise IOError(f"artifact plan mismatch; missing={sorted(expected-actual)}, extra={sorted(actual-expected)}")
    recorded=json.loads((staging/"expected_artifacts.json").read_text(encoding="utf-8"))
    if recorded!=[[n,list(k)] for n,k in plan]:
        raise IOError("artifact plan content mismatch")


def _verify_size(staging, approved_bytes):
    total=sum(p.stat().st_size for p in staging.iterdir() if p.is_file())
    if total>approved_bytes:
        raise IOError("actual output bytes exceed approved resource bound")


def _csv_row(row):
    buffer=io.StringIO(newline="")
    csv.writer(buffer,lineterminator="\n").writerow(row)
    return buffer.getvalue().encode("utf-8")


def _fingerprint(value):
    """Compact binding of validated payload, not a caller-supplied trust token."""
    h=hashlib.sha256()
    def feed(v):
        if isinstance(v,np.ndarray):
            h.update(str((v.shape,str(v.dtype))).encode())
            if v.dtype.hasobject:
                for item in v.flat:feed(item)
            else:h.update(v.tobytes())
        elif is_dataclass(v):
            from dataclasses import fields
            for f in fields(v):h.update(f.name.encode());feed(getattr(v,f.name))
        elif isinstance(v,dict):
            for k in sorted(v):feed(k);feed(v[k])
        elif isinstance(v,(list,tuple)):
            for item in v:feed(item)
        else:h.update(repr(v).encode("utf-8"));h.update(b"\0")
    feed(value)
    return h.hexdigest()


def _checked_frames(data,on_frame=None):
    stream=iter(iter_transient_plume_frames(data))
    for t in iter_output_times(data):
        for hi in range(len(data.eval_heights_m)):
            raw=next(stream,None)
            if raw is None:raise NumericalResultError("frames","缺少预期帧",time=t,height=data.eval_heights_m[hi])
            if on_frame is not None:on_frame()
            yield validated_frame(data,raw,t,hi)
    if next(stream,None) is not None:raise NumericalResultError("frames","出现额外帧")


def _checked_receptors(data):
    stream=iter(iter_transient_receptor_time_series(data))
    for t in iter_output_times(data):
        for receptor in data.fixed_receptors:
            raw=next(stream,None)
            if raw is None:raise NumericalResultError("receptors","缺少预期受体记录",time=t,height=receptor.evaluation_height_m)
            yield validated_receptor(data,raw,t,receptor)
    if next(stream,None) is not None:raise NumericalResultError("receptors","出现额外受体记录")


def _verify_receipts(staging, receipts):
    """Read committed bytes again, bound to semantic-validated serialization.

    Unlike a manifest generated from whatever files exist, these receipts were
    derived from validated rows/metadata BEFORE invoking any writer. Equality
    preserves exact zero/source NaN, coordinates, status and summary semantics.
    """
    for name,expected in receipts.items():
        path=staging/name
        if not path.is_file() or _sha256(path)!=expected:
            raise NumericalResultError("serialized_result",f"磁盘结果与已验证语义载荷不一致: {name}")
        if path.suffix=='.json':
            def invalid(v):raise NumericalResultError('json',f'非法JSON常数: {v}')
            json.loads(path.read_text(encoding='utf-8'),parse_constant=invalid)


def _verify_written_semantics(staging,data,plan):
    """Stream actual CSV again. No all-time payload retained or re-solved."""
    from common.grid import deterministic_grid_axis
    from .propagation import exact_downwind
    xs=deterministic_grid_axis(data.domain_x_min_m,data.domain_x_max_m,data.grid_dx_m).to_float64()
    ys=deterministic_grid_axis(data.domain_y_min_m,data.domain_y_max_m,data.grid_dy_m).to_float64()
    for name,key in plan:
        path=staging/name
        if key[0]=='concentration':
            values=_read_numeric_matrix(path)
            if values.shape!=(len(ys),len(xs)):raise NumericalResultError('shape','回读矩阵形状错误')
            for i,j in np.ndindex(values.shape):
                validate_serialized_value(data,key[1],float(xs[j]),float(ys[i]),float(values[i,j]))
        elif key[0]=='state':
            with path.open(encoding='utf-8',newline='') as handle:
                rows=csv.reader(handle)
                for i,y in enumerate(ys):
                    row=next(rows,None)
                    if row is None or len(row)!=len(xs):raise NumericalResultError('shape','回读状态形状错误')
                    for j,x in enumerate(xs):
                        # Probe only validates state geometry, not concentration.
                        value=math.nan if exact_downwind(data,float(x),float(y))==0 else 0.
                        validate_serialized_value(data,key[1],float(x),float(y),value,row[j])
                if next(rows,None) is not None:raise NumericalResultError('shape','回读状态包含额外行')
        elif key[0] in ('long_table','receptors'):
            with path.open(encoding='utf-8',newline='') as handle:
                for row in csv.DictReader(handle):
                    validate_serialized_value(data,float(row['output_time_s']),float(row['global_x_m']),
                        float(row['global_y_m']),math.nan if row['value']=='' else float(row['value']),
                        row['propagation_state'],row['value_status'])


def run_controlled_export(
    snapshot: GaussianTransientPlumeInputSnapshot,
    *,
    export_request: ExportRequest,
    resource_budget: ResourceBudget | None,
    output_root: str | Path,
) -> ExportOutcome:
    """Precheck, stream selected outputs to staging, verify, then atomically commit."""
    root = _safe_output_root(output_root)
    precheck = precheck_resources(snapshot, export_request, resource_budget)
    if not precheck.allowed:
        return ExportOutcome(
            run_status="blocked", run_id=export_request.run_id,
            success_directory=None, failed_directory=None,
            resource_precheck=precheck, issue_code=precheck.issue_code,
            message=precheck.message, concentration_calculation_calls=0,
            result_directories_created=0,
        )
    data, request = _validated_request(snapshot, export_request)
    precheck = precheck_resources(data, request, resource_budget)
    if not precheck.allowed:
        raise ValueError("validated execution selection no longer fits resource budget")
    success = root / request.run_id
    if success.exists() or (root / f"{request.run_id}.failed").exists():
        return ExportOutcome(
            run_status="blocked", run_id=request.run_id,
            success_directory=None, failed_directory=None,
            resource_precheck=precheck, issue_code="run_id_conflict",
            message="run_id对应目录已经存在；禁止覆盖。",
            concentration_calculation_calls=0, result_directories_created=0,
        )

    plan = _expected_plan(data, request)
    checked_budget = ResourceBudget.model_validate(resource_budget)
    approved_bytes = min(precheck.estimate.estimated_output_bytes, checked_budget.max_estimated_output_bytes)
    # Validate all payloads before the first directory/file creation. Only
    # compact digests are retained; selected frames are streamed again below.
    frame_bindings={}
    receptor_bindings={}
    calculation_calls=0
    def count_frame():
        nonlocal calculation_calls
        calculation_calls+=1
    try:
        for frame in _checked_frames(data,count_frame):
            frame_bindings[(frame.output_time_s,frame.evaluation_height_index)]=_fingerprint(frame)
        if request.export_receptor_time_series:
            for record in _checked_receptors(data):
                receptor_bindings[(record.output_time_s,record.receptor_id)]=_fingerprint(record)
    except Exception as exc:
        return ExportOutcome("failed",request.run_id,None,None,precheck,"numerical_error",str(exc),calculation_calls,0,
            getattr(exc,'issue',dict(code='numerical_error',field='preflight',message=str(exc))))

    receipts={}
    def write_json(path,value):
        expected=(json.dumps(_jsonable(value),ensure_ascii=False,indent=2,allow_nan=False)+'\n').replace('\n',os.linesep).encode('utf-8')
        receipts[path.name]=hashlib.sha256(expected).hexdigest()
        _write_json(path,value)
        if _sha256(path)!=receipts[path.name]:raise NumericalResultError('json','JSON写入与已验证摘要不一致')
    def write_matrix(path,value,kind):
        h=hashlib.sha256()
        for row in value:
            if kind=='number':encoded=[_float_text(float(v)) for v in row]
            elif kind=='state':encoded=[v.value for v in row]
            else:encoded=['true' if v else 'false' for v in row]
            h.update(_csv_row(encoded))
        receipts[path.name]=h.hexdigest()
        {'number':_write_numeric_matrix,'state':_write_text_matrix,'bool':_write_bool_matrix}[kind](path,value)
        if _sha256(path)!=receipts[path.name]:raise NumericalResultError('matrix',f'写盘矩阵与已验证载荷不一致: {path.name}')
    root.mkdir(parents=True, exist_ok=True)
    staging = root / f".{request.run_id}.staging.{uuid4().hex}"
    staging.mkdir()
    created = 1
    try:
        write_json(staging / "expected_artifacts.json", plan)
        write_json(staging / "input_snapshot.json", data.model_dump())
        write_json(staging / "resource_precheck.json", precheck.to_dict())
        write_json(staging / "export_request.json", request.model_dump())
        report = validate_input(data)
        write_json(staging / "warnings.json", {
            "warnings": report.warnings,
            "confirmed_warning_codes": report.confirmed_warning_codes,
        })

        selected_times = set(request.output_times_s)
        selected_heights = set(request.evaluation_heights_m)
        long_handle = None
        long_writer = None
        long_hash=hashlib.sha256()
        long_path = staging / "long_table.csv"
        if request.export_long_table:
            long_handle = long_path.open("w", encoding="utf-8", newline="")
            long_writer = csv.writer(long_handle, lineterminator="\n")
            header=[
                "output_time_s", "height_index", "evaluation_height_m", "grid_i", "grid_j",
                "global_x_m", "global_y_m", "downwind_x_m", "crosswind_y_m",
                "species_id", "unit", "value", "propagation_state", "value_status",
                "near_source",
            ]
            long_hash.update(_csv_row(header));long_writer.writerow(header)
        exported_frames: list[dict[str, Any]] = []
        coordinate_written = False
        long_rows = 0
        for frame in _checked_frames(data,count_frame):
            if _fingerprint(frame)!=frame_bindings[(frame.output_time_s,frame.evaluation_height_index)]:
                raise NumericalResultError('payload','写盘帧与预检已验证载荷不一致',time=frame.output_time_s,height=frame.evaluation_height_m)
            if frame.output_time_s not in selected_times \
                    or frame.evaluation_height_m not in selected_heights:
                continue
            time_index = request.output_times_s.index(frame.output_time_s)
            height_index = frame.evaluation_height_index
            prefix = f"t{time_index:04d}_h{height_index:03d}"
            if request.export_coordinate_matrices and not coordinate_written:
                for name, values in (
                    ("global_x_m", frame.field.global_x_m),
                    ("global_y_m", frame.field.global_y_m),
                    ("downwind_x_m", frame.field.downwind_x_m),
                    ("crosswind_y_m", frame.field.crosswind_y_m),
                ):
                    write_matrix(staging / f"coordinate_{name}.csv", values,'number')
                coordinate_written = True
            if request.export_state_matrices:
                write_matrix(
                    staging / f"state_{prefix}.csv", frame.field.propagation_state,'state'
                )
                write_matrix(
                    staging / f"near_source_{prefix}.csv", frame.field.near_source_warning,'bool'
                )
            for species_index, species_id in enumerate(request.species_ids):
                for unit_index, unit in enumerate(request.units):
                    values = _concentration_array(frame, species_id, unit)
                    if request.export_concentration_matrices:
                        write_matrix(
                            staging / f"concentration_{prefix}_s{species_index:03d}_u{unit_index:02d}.csv",
                            values,'number',
                        )
                    if long_writer is not None:
                        for i, j in np.ndindex(values.shape):
                            row=[
                                _float_text(frame.output_time_s), height_index,
                                _float_text(frame.evaluation_height_m), i, j,
                                _float_text(float(frame.field.global_x_m[i, j])),
                                _float_text(float(frame.field.global_y_m[i, j])),
                                _float_text(float(frame.field.downwind_x_m[i, j])),
                                _float_text(float(frame.field.crosswind_y_m[i, j])),
                                species_id, unit, _float_text(float(values[i, j])),
                                frame.field.propagation_state[i, j].value,
                                frame.field.value_status[i, j].value,
                                "true" if frame.field.near_source_warning[i, j] else "false",
                            ]
                            long_hash.update(_csv_row(row));long_writer.writerow(row)
                            long_rows += 1
            exported_frames.append({
                "output_time_s": frame.output_time_s,
                "evaluation_height_index": height_index,
                "evaluation_height_m": frame.evaluation_height_m,
                "matrix_shape": list(frame.field.mixture_kg_m3.shape),
                "state_counts": frame.field.state_counts,
                "nan_count": frame.field.nan_count,
                "deterministic_zero_count": frame.field.deterministic_zero_count,
                "natural_underflow_count": frame.field.natural_underflow_count,
                "released_mass_kg": frame.field.envelope.released_mass_kg,
                "leading_edge_downwind_m": frame.field.envelope.leading_edge_downwind_m,
                "trailing_edge_downwind_m": frame.field.envelope.trailing_edge_downwind_m,
                "active_region_empty": frame.field.envelope.active_region_empty,
                "evaluation_statistics": frame.evaluation_statistics,
            })
            _verify_size(staging, approved_bytes)
        if long_handle is not None:
            long_handle.close()
            long_handle = None
            with long_path.open("r", encoding="utf-8", newline="") as handle:
                read_count = sum(1 for _ in csv.reader(handle)) - 1
            if read_count != long_rows:
                raise IOError("long-table record count mismatch")
            receipts[long_path.name]=long_hash.hexdigest()

        receptor_rows = 0
        if request.export_receptor_time_series:
            receptor_path = staging / "receptor_time_series.csv"
            with receptor_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle, lineterminator="\n")
                receptor_hash=hashlib.sha256()
                header=[
                    "output_time_s", "receptor_id", "receptor_name", "global_x_m",
                    "global_y_m", "evaluation_height_m", "species_id", "unit", "value",
                    "propagation_state", "value_status", "near_source",
                ]
                receptor_hash.update(_csv_row(header));writer.writerow(header)
                for record in _checked_receptors(data):
                    if _fingerprint(record)!=receptor_bindings[(record.output_time_s,record.receptor_id)]:
                        raise NumericalResultError('receptor','受体写盘载荷与预检不一致',time=record.output_time_s,height=record.point.evaluation_height_m)
                    if record.output_time_s not in selected_times:
                        continue
                    species_values = {"mixture": record.concentrations.mixture}
                    species_values.update({
                        item.component_id: item.concentration
                        for item in record.concentrations.components
                    })
                    for species_id in request.species_ids:
                        for unit in request.units:
                            row=[
                                _float_text(record.output_time_s), record.receptor_id,
                                record.receptor_name or "", _float_text(record.point.global_x_m),
                                _float_text(record.point.global_y_m),
                                _float_text(record.point.evaluation_height_m), species_id, unit,
                                _float_text(float(np.asarray(getattr(species_values[species_id], unit)))),
                                record.point.propagation_state.value, record.point.value_status.value,
                                "true" if record.point.near_source_warning else "false",
                            ]
                            receptor_hash.update(_csv_row(row));writer.writerow(row)
                            receptor_rows += 1
            receipts[receptor_path.name]=receptor_hash.hexdigest()

        summary = {
            "run_id": request.run_id,
            "snapshot_id": data.snapshot_id,
            "model_id": data.model_version,
            "input_schema_version": data.input_schema_version,
            "result_schema_version": RESULT_SCHEMA_VERSION,
            "implementation_version": IMPLEMENTATION_VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "run_status": "success",
            "query_times_s": list(request.output_times_s),
            "evaluation_heights_m": list(request.evaluation_heights_m),
            "species_ids": list(request.species_ids),
            "units": list(request.units),
            "nx": precheck.estimate.nx,
            "ny": precheck.estimate.ny,
            "matrix_direction": "[Ny,Nx]",
            "input_snapshot_sha256": _sha256(staging / "input_snapshot.json"),
            "exported_frames": exported_frames,
            "long_table_records": long_rows,
            "receptor_records": receptor_rows,
            "warning_codes": [item.code for item in report.warnings],
            "confirmed_warning_codes": list(report.confirmed_warning_codes),
        }
        # A minimal run summary is mandatory for every committed result.
        write_json(staging / "run_summary.json", summary)
        files_before_listing = sorted(path.name for path in staging.iterdir() if path.is_file())
        write_json(staging / "result_files.json", {
            "files": [
                {"path": name, "sha256": _sha256(staging / name),
                 "size_bytes": (staging / name).stat().st_size}
                for name in files_before_listing
            ],
            "manifest_excludes_itself": True,
        })
        _verify_expected(staging, plan, manifest_present=False)
        _write_manifest(staging)
        # Also after manifest hook: a file disappearing during hashing must fail.
        _verify_expected(staging, plan, manifest_present=True)
        _verify_manifest(staging)
        _verify_written_semantics(staging,data,plan)
        _verify_receipts(staging,receipts)
        _verify_size(staging, approved_bytes)
        if success.exists():
            raise FileExistsError("success directory appeared during staging")
        staging.rename(success)
        return ExportOutcome(
            run_status="success", run_id=request.run_id,
            success_directory=str(success), failed_directory=None,
            resource_precheck=precheck, issue_code=None,
            message="受控导出写入、往返检查、Manifest核验及原子提交完成。",
            concentration_calculation_calls=calculation_calls,
            result_directories_created=created,
        )
    except Exception as exc:
        try:
            if 'long_handle' in locals() and long_handle is not None:
                long_handle.close()
            _write_json(staging / "failure.json", {
                "run_id": request.run_id, "run_status": "failed",
                "error_type": type(exc).__name__, "message": str(exc),
                "issue": getattr(exc, "issue", None),
            })
        except Exception:
            pass
        if (staging/'sha256_manifest.txt').exists():
            (staging/'sha256_manifest.txt').rename(staging/'uncommitted_manifest.txt')
        failed = _failure_directory(root, request.run_id)
        if staging.exists():
            staging.rename(failed)
        return ExportOutcome(
            run_status="failed", run_id=request.run_id,
            success_directory=None, failed_directory=str(failed),
            resource_precheck=precheck, issue_code="export_failed",
            message=str(exc), concentration_calculation_calls=calculation_calls,
            result_directories_created=created,
            error=getattr(exc,'issue',None),
        )


__all__ = [
    "EXPORT_REQUEST_SCHEMA_VERSION",
    "RESULT_SCHEMA_VERSION",
    "ExportOutcome",
    "ExportRequest",
    "run_controlled_export",
]
