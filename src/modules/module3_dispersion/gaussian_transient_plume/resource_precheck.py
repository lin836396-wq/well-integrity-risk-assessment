"""Explicit, versioned resource estimation before transient-plume execution."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal
import json
import math
from fractions import Fraction
from types import SimpleNamespace

from common.grid import deterministic_grid_axis
from contracts.gaussian_transient_plume_input import (
    GaussianTransientPlumeInputSnapshot,
    derive_output_times,
)
from contracts.gaussian_transient_plume_validation import (
    PositiveInteger,
    StrictInputModel,
)


BUDGET_SCHEMA_VERSION = "gaussian_transient_plume_resource_budget_v0.1"
ESTIMATOR_VERSION = "gaussian_transient_plume_resource_estimator_v0.1.2"
# Explicit engineering safety model, not hardware limits. Reflected in reports.
MEMORY_SAFETY_FACTOR = 4
TEXT_SAFETY_FACTOR = 2
FIXED_WORKSPACE_BYTES = 1048576


def _time_axis(data):
    end = Fraction(str(data.calculation_end_time_s))
    step = Fraction(str(data.output_interval_s))
    if end < 0 or step <= 0:
        raise ValueError("invalid time range")
    n = end // step
    return n, step, end, n*step != end


def output_time_count(data):
    if data.explicit_output_times_s is not None:
        return len(data.explicit_output_times_s)
    n, step, end, append = _time_axis(data)
    return n+1+int(append)


def iter_output_times(data):
    """Low-level lazy times; controlled callers must first pass precheck."""
    if data.explicit_output_times_s is not None:
        yield from data.explicit_output_times_s
        return
    n, step, end, append = _time_axis(data)
    previous = -1.0
    for i in range(n+1):
        t = float(i*step)
        if not math.isfinite(t) or t <= previous:
            raise ValueError("time axis not strictly representable")
        yield t
        previous = t
    if append:
        if float(end) <= previous:
            raise ValueError("final time not strictly representable")
        yield float(end)


def is_output_time(data, t):
    if data.explicit_output_times_s is not None:
        # Read existing tuple without copying it into a set.
        from bisect import bisect_left
        i = bisect_left(data.explicit_output_times_s, t)
        return i < len(data.explicit_output_times_s) and data.explicit_output_times_s[i] == t
    n, step, end, append = _time_axis(data)
    if t == float(end):
        return True
    k = Fraction(t)//step
    return any(0 <= i <= n and float(i*step) == t for i in (k-1,k,k+1))


def full_collection_selection(data):
    # No huge range (len(range) overflows Py_ssize_t); count-only protocol.
    class CountOnly:
        def __len__(self):
            return output_time_count(data)
    return SimpleNamespace(output_times_s=CountOnly(), evaluation_heights_m=data.eval_heights_m,
        species_ids=("mixture",)+tuple(c.component_id for c in data.components),
        units=("kg_m3","mg_m3","ppmv"), export_concentration_matrices=False,
        export_state_matrices=False, export_coordinate_matrices=False,
        export_receptor_time_series=True, export_summary=True, export_long_table=False)


def _json_size_bound(value):
    """Escaped-JSON byte upper bound without materializing JSON or time tuples."""
    if hasattr(type(value), "model_fields"):
        return 2+sum(12*len(name)+4+(
            33*len(getattr(value,name)) if name=="explicit_output_times_s" and getattr(value,name) is not None
            else _json_size_bound(getattr(value,name))) for name in type(value).model_fields)
    if isinstance(value,str):return 12*len(value)+2
    if isinstance(value,(tuple,list)):return 2+sum(_json_size_bound(v)+1 for v in value)
    if value is None or type(value) is bool:return 5
    if type(value) in (int,float):return max(32,len(str(value)))
    raise TypeError("unsupported value in resource size bound")


class ResourceBudget(StrictInputModel):
    budget_schema_version: Literal[BUDGET_SCHEMA_VERSION]
    byte_unit_basis: Literal["binary_iec"]
    max_grid_points: PositiveInteger
    max_output_times: PositiveInteger
    max_evaluation_heights: PositiveInteger
    max_output_frames: PositiveInteger
    max_components: PositiveInteger
    max_concentration_units: PositiveInteger
    max_fixed_receptors: PositiveInteger
    max_numeric_matrices_per_frame: PositiveInteger
    max_state_masks_per_frame: PositiveInteger
    max_full_retention_matrix_count: PositiveInteger
    max_long_table_records: PositiveInteger
    max_streaming_working_set_bytes: PositiveInteger
    max_full_retention_bytes: PositiveInteger
    max_receptor_records: PositiveInteger
    max_estimated_output_bytes: PositiveInteger
    max_selected_output_files: PositiveInteger


@dataclass(frozen=True, slots=True)
class ResourceEstimate:
    estimator_version: str
    byte_unit_basis: str
    nx: int
    ny: int
    grid_points: int
    output_times: int
    evaluation_heights: int
    output_frames: int
    components: int
    concentration_units: int
    fixed_receptors: int
    numeric_matrices_per_frame: int
    state_masks_per_frame: int
    full_retention_matrix_count: int
    long_table_records: int
    streaming_working_set_bytes: int
    full_retention_bytes: int
    receptor_records: int
    estimated_output_bytes: int
    selected_output_files: int
    memory_safety_factor: int = MEMORY_SAFETY_FACTOR
    text_safety_factor: int = TEXT_SAFETY_FACTOR
    fixed_workspace_bytes: int = FIXED_WORKSPACE_BYTES

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class BudgetDecision:
    metric: str
    estimated: int
    budget: int
    utilization_ratio: float
    passed: bool


@dataclass(frozen=True, slots=True)
class ResourcePrecheckResult:
    resource_status: Literal["not_configured", "pass", "blocked"]
    estimate: ResourceEstimate
    budget_schema_version: str | None
    decisions: tuple[BudgetDecision, ...]
    blocking_metrics: tuple[str, ...]
    issue_code: str | None
    message: str

    @property
    def allowed(self) -> bool:
        return self.resource_status == "pass"

    def to_dict(self) -> dict:
        return {
            "resource_status": self.resource_status,
            "estimate": self.estimate.to_dict(),
            "budget_schema_version": self.budget_schema_version,
            "decisions": [asdict(item) for item in self.decisions],
            "blocking_metrics": list(self.blocking_metrics),
            "issue_code": self.issue_code,
            "message": self.message,
        }


def estimate_resources(
    snapshot: GaussianTransientPlumeInputSnapshot,
    export_request,
) -> ResourceEstimate:
    """Estimate the actual full run and the explicitly selected export."""
    if not isinstance(snapshot, GaussianTransientPlumeInputSnapshot):
        raise TypeError("resource precheck requires a snapshot")
    data = snapshot
    nx = deterministic_grid_axis(
        data.domain_x_min_m, data.domain_x_max_m, data.grid_dx_m
    ).count
    ny = deterministic_grid_axis(
        data.domain_y_min_m, data.domain_y_max_m, data.grid_dy_m
    ).count
    grid_points = nx * ny
    output_times = output_time_count(data)
    heights = len(data.eval_heights_m)
    frames = output_times * heights
    components = len(data.components)
    concentration_units = 3
    receptors = len(data.fixed_receptors)

    # V33 retains mixture plus all components in three units for the current frame.
    numeric_per_frame = 4 + 3 * (1 + components)
    # propagation state, reason, value status and near-source flag.
    state_per_frame = 4
    full_matrix_count = frames * (numeric_per_frame + state_per_frame)
    # Conservative object/status accounting: 8 bytes per object reference/mask slot.
    # Live V32 arrays (including sigma/age/z), V33 converted arrays, masks,
    # Python index tuples/lists, temporary stack/error arrays and CSV readback.
    text_bytes = _json_size_bound(data)
    point_workspace = 2048 + 1024*(components+1)
    frame_retained = grid_points*(512 + 128*(components+1)) + 32768
    metadata_memory = 16*text_bytes + 4096*(components+receptors+heights+1)
    streaming_bytes = MEMORY_SAFETY_FACTOR*(FIXED_WORKSPACE_BYTES + metadata_memory
        + grid_points*point_workspace + output_times*128 + frames*4096)
    full_bytes = streaming_bytes + MEMORY_SAFETY_FACTOR*(frames*frame_retained
        + output_times*receptors*(8192+1024*(components+1)))
    # B02 only: one controlled frame copy + deterministic conversion recompute,
    # one CSV readback, and compact per-frame fingerprints/file receipts. Never
    # retain a second full history. Explicit extra upper-bound allowance.
    validation_bytes = MEMORY_SAFETY_FACTOR*(grid_points*(1024+256*(components+1))
        + frames*(512+512*3*(components+1)) + output_times*receptors*256)
    streaming_bytes += validation_bytes
    full_bytes += validation_bytes

    selected_frames = len(export_request.output_times_s) * len(
        export_request.evaluation_heights_m
    )
    selected_variables = len(export_request.species_ids) * len(export_request.units)
    long_records = selected_frames * grid_points * selected_variables
    receptor_records = (
        len(export_request.output_times_s) * receptors * selected_variables
    )
    concentration_files = (
        selected_frames * selected_variables
        if export_request.export_concentration_matrices else 0
    )
    state_files = selected_frames * 2 if export_request.export_state_matrices else 0
    coordinate_files = 4 if export_request.export_coordinate_matrices else 0
    selected_files = (
        8
        + concentration_files
        + state_files
        + coordinate_files
        + int(export_request.export_receptor_time_series)
        + int(export_request.export_long_table)
    )

    # Versioned conservative text-size model. It does not claim exact CSV bytes.
    numeric_matrix_bytes = concentration_files * ny * (nx * 25 + max(nx - 1, 0) + 2)
    state_matrix_bytes = state_files * ny * (nx * 40 + max(nx - 1, 0) + 2)
    coordinate_matrix_bytes = coordinate_files * ny * (nx * 25 + max(nx - 1, 0) + 2)
    # Each JSON escaped text byte is >= its UTF-8 CSV contribution; quoting
    # may double quote characters. Use maximum supplied label plus fixed columns.
    label_bytes = max([len(json.dumps(s,ensure_ascii=True)) for s in
        [c.component_id for c in data.components]+[r.receptor_id for r in data.fixed_receptors]
        +[r.receptor_name or "" for r in data.fixed_receptors]]+[0])
    long_table_bytes = long_records * (1024+2*label_bytes) if export_request.export_long_table else 0
    receptor_bytes = receptor_records * (1024+4*label_bytes) if export_request.export_receptor_time_series else 0
    metadata_bytes = 131072 + 8*text_bytes + 4096*selected_frames + 4096*selected_files
    estimated_output_bytes = TEXT_SAFETY_FACTOR*(
        numeric_matrix_bytes + state_matrix_bytes + coordinate_matrix_bytes
        + long_table_bytes + receptor_bytes + metadata_bytes
    )
    values = (
        grid_points, output_times, heights, frames, components,
        concentration_units, receptors, numeric_per_frame, state_per_frame,
        full_matrix_count, long_records, streaming_bytes, full_bytes,
        receptor_records, estimated_output_bytes, selected_files,
    )
    if any(type(value) is not int or value < 0 for value in values):
        raise ArithmeticError("resource estimate must contain finite non-negative integers")
    return ResourceEstimate(
        estimator_version=ESTIMATOR_VERSION,
        byte_unit_basis="binary_iec",
        nx=nx,
        ny=ny,
        grid_points=grid_points,
        output_times=output_times,
        evaluation_heights=heights,
        output_frames=frames,
        components=components,
        concentration_units=concentration_units,
        fixed_receptors=receptors,
        numeric_matrices_per_frame=numeric_per_frame,
        state_masks_per_frame=state_per_frame,
        full_retention_matrix_count=full_matrix_count,
        long_table_records=long_records,
        streaming_working_set_bytes=streaming_bytes,
        full_retention_bytes=full_bytes,
        receptor_records=receptor_records,
        estimated_output_bytes=estimated_output_bytes,
        selected_output_files=selected_files,
    )


_BUDGET_MAP = (
    ("grid_points", "max_grid_points"),
    ("output_times", "max_output_times"),
    ("evaluation_heights", "max_evaluation_heights"),
    ("output_frames", "max_output_frames"),
    ("components", "max_components"),
    ("concentration_units", "max_concentration_units"),
    ("fixed_receptors", "max_fixed_receptors"),
    ("numeric_matrices_per_frame", "max_numeric_matrices_per_frame"),
    ("state_masks_per_frame", "max_state_masks_per_frame"),
    ("full_retention_matrix_count", "max_full_retention_matrix_count"),
    ("long_table_records", "max_long_table_records"),
    ("streaming_working_set_bytes", "max_streaming_working_set_bytes"),
    ("full_retention_bytes", "max_full_retention_bytes"),
    ("receptor_records", "max_receptor_records"),
    ("estimated_output_bytes", "max_estimated_output_bytes"),
    ("selected_output_files", "max_selected_output_files"),
)


def precheck_resources(
    snapshot: GaussianTransientPlumeInputSnapshot,
    export_request,
    budget: ResourceBudget | None,
) -> ResourcePrecheckResult:
    estimate = estimate_resources(snapshot, export_request)
    if budget is None:
        return ResourcePrecheckResult(
            resource_status="not_configured",
            estimate=estimate,
            budget_schema_version=None,
            decisions=(),
            blocking_metrics=(),
            issue_code="resource_precheck_error",
            message="资源预算未配置；按03C V0.3禁止受控运行和导出。",
        )
    checked = ResourceBudget.model_validate(budget)
    decisions = tuple(
        BudgetDecision(
            metric=metric,
            estimated=getattr(estimate, metric),
            budget=getattr(checked, limit),
            utilization_ratio=min(getattr(estimate, metric), getattr(checked, limit)*10**300) / getattr(checked, limit),
            passed=getattr(estimate, metric) <= getattr(checked, limit),
        )
        for metric, limit in _BUDGET_MAP
    )
    blocked = tuple(item.metric for item in decisions if not item.passed)
    if not blocked:
        # Full recursive contract validation only after cheap count/size gating.
        GaussianTransientPlumeInputSnapshot.model_validate(snapshot)
    return ResourcePrecheckResult(
        resource_status="blocked" if blocked else "pass",
        estimate=estimate,
        budget_schema_version=checked.budget_schema_version,
        decisions=decisions,
        blocking_metrics=blocked,
        issue_code="resource_limit" if blocked else None,
        message=(
            "资源估算超过一项或多项显式预算。"
            if blocked else "全部资源估算均在显式预算内。"
        ),
    )


__all__ = [
    "BUDGET_SCHEMA_VERSION",
    "ESTIMATOR_VERSION",
    "BudgetDecision",
    "ResourceBudget",
    "ResourceEstimate",
    "ResourcePrecheckResult",
    "estimate_resources",
    "precheck_resources",
]
