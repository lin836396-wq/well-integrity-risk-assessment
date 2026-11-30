"""Pure V24 resource estimation and explicit policy evaluation.

No concentration function is imported or called here. Counts use V20's exact
Fraction plans and Python integers. Byte figures are deterministic numeric-array
estimates, not claims about Python object overhead or an approved resource limit.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Literal

from pydantic import BeforeValidator, Field, model_validator

from common.grid import deterministic_grid_axis
from contracts.gaussian_puff_input import GaussianPuffInputSnapshot
from contracts.gaussian_puff_validation import (
    Codes, NonNegativeInteger, Number, PositiveInteger, StrictBoolean,
    StrictInputModel, Text, ValidationIssue, immutable_array,
)
from typing import Annotated
from . import time_discretization as time_kernel


RESOURCE_ESTIMATE_VERSION = "gaussian_puff_resource_estimate_v0.1"
RESOURCE_POLICY_SCHEMA_VERSION = "gaussian_puff_resource_policy_v0.1"
FLOAT64_BYTES = 8
BOOL_BYTES = 1
CSV_FLOAT64_MAX_BYTES_PER_VALUE = 25  # %.17g plus comma/newline delimiter


class ResourcePrecheckError(ValueError):
    def __init__(self, field: str, message: str, code: str = "resource_precheck_error"):
        self.issues = (ValidationIssue(
            code=code, field=field, message=message, severity="error",
            suggested_action="核对快照、输出选择或显式资源策略；不得用隐藏默认值或捕获内存异常代替预检。",
        ),)
        super().__init__(f"{code}: {field}: {message}")


def _fail(field, message, code="resource_precheck_error"):
    raise ResourcePrecheckError(field, message, code)


class ResourceSelection(StrictInputModel):
    """Validated run/output shape passed from a non-snapshot export request."""
    all_output_times: StrictBoolean = False
    selected_output_times_s: Annotated[tuple[Number, ...], BeforeValidator(immutable_array)]
    selected_evaluation_height_count: NonNegativeInteger
    selected_matrix_variable_count: NonNegativeInteger
    coordinate_matrix_count: NonNegativeInteger
    export_receptors: StrictBoolean
    selected_receptor_variable_count: NonNegativeInteger
    export_frame_summary: StrictBoolean

    @model_validator(mode="after")
    def logical_shape(self):
        if self.all_output_times == bool(self.selected_output_times_s):
            raise ValueError("必须且只能选择全部输出时刻或显式时刻列表之一")
        if len(set(self.selected_output_times_s)) != len(self.selected_output_times_s):
            raise ValueError("selected_output_times_s不得重复")
        if self.coordinate_matrix_count not in (0, 2):
            raise ValueError("coordinate_matrix_count只能是0或2")
        if (self.selected_matrix_variable_count or self.export_frame_summary) \
                and self.selected_evaluation_height_count == 0:
            raise ValueError("矩阵或帧摘要选择至少需要一个评价高度")
        if self.selected_matrix_variable_count == 0 and self.coordinate_matrix_count:
            raise ValueError("没有矩阵时不得估算坐标矩阵")
        if not self.export_receptors and self.selected_receptor_variable_count:
            raise ValueError("未导出受体时受体变量数必须为0")
        return self


ResourceDimension = Literal[
    "spatial_points_per_height", "evaluation_height_count", "puff_count",
    "output_frame_count", "puff_grid_contribution_count",
    "puff_receptor_contribution_count", "streaming_working_set_bytes",
    "theoretical_full_retention_bytes", "estimated_output_bytes",
    "long_table_record_count",
]


class ResourceLimit(StrictInputModel):
    dimension: ResourceDimension
    warning_value: PositiveInteger
    blocking_value: PositiveInteger

    @model_validator(mode="after")
    def ordered(self):
        if self.warning_value >= self.blocking_value:
            raise ValueError("warning_value必须小于blocking_value")
        return self


class ResourceBudget(StrictInputModel):
    policy_schema_version: Literal["gaussian_puff_resource_policy_v0.1"]
    policy_version: Text
    limits: Annotated[tuple[ResourceLimit, ...], Field(min_length=1),
                      BeforeValidator(immutable_array)]

    @model_validator(mode="after")
    def unique_dimensions(self):
        dimensions = [limit.dimension for limit in self.limits]
        if len(dimensions) != len(set(dimensions)):
            raise ValueError("资源预算维度不得重复")
        return self


@dataclass(frozen=True, slots=True)
class PuffCountSummary:
    output_time_count: int
    first_output_time_s: float
    last_output_time_s: float
    maximum_puff_count: int
    cumulative_puff_count: int
    representation: str


@dataclass(frozen=True, slots=True)
class ResourceEstimate:
    estimate_version: str
    snapshot_id: str
    input_schema_version: str
    model_version: str
    grid_nx: int
    grid_ny: int
    grid_points_per_height: int
    evaluation_height_count: int
    output_time_count: int
    frame_count: int
    fixed_receptor_count: int
    component_count: int
    total_release_segment_count: int
    puff_counts: PuffCountSummary
    maximum_simultaneous_puff_count: int
    cumulative_puff_count_all_output_times: int
    maximum_single_time_puff_grid_contributions: int
    full_time_puff_grid_contributions: int
    full_time_puff_receptor_contributions: int
    full_result_matrix_variable_count_per_frame: int
    full_result_matrix_count: int
    full_long_table_record_count: int
    single_height_frame_core_numeric_bytes: int
    streaming_estimated_working_set_bytes: int
    theoretical_full_retention_numeric_bytes: int
    selected_output_time_count: int
    selected_height_count: int
    selected_puff_count_sum: int
    selected_puff_grid_contributions: int
    selected_puff_receptor_contributions: int
    selected_matrix_count: int
    selected_matrix_value_count: int
    selected_coordinate_matrix_count: int
    selected_long_table_record_count: int
    selected_numeric_binary_bytes: int
    selected_matrix_csv_upper_bound_bytes: int
    estimated_output_bytes: int
    byte_estimate_scope: str
    resource_policy_version: None
    resource_budget_status: Literal["not_configured"]


@dataclass(frozen=True, slots=True)
class ResourceTrigger:
    dimension: str
    estimate_value: int
    warning_value: int
    blocking_value: int
    level: Literal["warning", "block"]
    code: str


@dataclass(frozen=True, slots=True)
class ResourceDecision:
    decision: Literal["allow", "warning", "block", "not_configured"]
    resource_budget_status: Literal["pass", "block", "not_configured"]
    resource_policy_version: str | None
    triggers: tuple[ResourceTrigger, ...]
    warnings: tuple[ValidationIssue, ...]
    errors: tuple[ValidationIssue, ...]
    requires_confirmation: bool


def _floor_sum_unsigned(n: int, m: int, a: int, b: int) -> int:
    answer = 0
    while True:
        if a >= m:
            answer += (n - 1) * n * (a // m) // 2
            a %= m
        if b >= m:
            answer += n * (b // m)
            b %= m
        y_max = a * n + b
        if y_max < m:
            return answer
        n, b = y_max // m, y_max % m
        a, m = m, a


def _floor_sum_signed(n: int, m: int, a: int, b: int) -> int:
    aq, a = divmod(a, m)
    bq, b = divmod(b, m)
    return aq * n * (n - 1) // 2 + bq * n + _floor_sum_unsigned(n, m, a, b)


def _sum_ceil_linear(first: int, stop: int, step: Fraction,
                     start: Fraction, puff_step: Fraction) -> int:
    """Sum ceil((i*step-start)/puff_step), first <= i < stop."""
    n = stop - first
    if n <= 0:
        return 0
    a_fraction = step / puff_step
    b_fraction = (first * step - start) / puff_step
    m = __import__("math").lcm(a_fraction.denominator, b_fraction.denominator)
    a = a_fraction.numerator * (m // a_fraction.denominator)
    b = b_fraction.numerator * (m // b_fraction.denominator)
    # ceil(x) = -floor(-x)
    return -_floor_sum_signed(n, m, -a, -b)


def _puff_summary(data: GaussianPuffInputSnapshot) -> PuffCountSummary:
    output = time_kernel._output_plan(data)
    release = time_kernel._release_plan(data)
    first = output.at(0)
    last = output.at(output.count - 1)
    total = release.total_count
    if output.explicit is not None:
        counts = [release.count_at(value) for value in output.explicit]
        return PuffCountSummary(output.count, first, last, max(counts, default=0),
                                sum(counts), "explicit_axis_exact_count")
    regular_count = output.regular_last_index + 1
    step = output.step
    first_active = int(release.start // step) + 1
    plateau_start = -(-release.stop // step)
    ramp_stop = min(regular_count, plateau_start)
    ramp_first = min(max(first_active, 0), ramp_stop)
    cumulative = _sum_ceil_linear(ramp_first, ramp_stop, step,
                                  release.start, release.step)
    cumulative += max(0, regular_count - plateau_start) * total
    if output.count > regular_count:
        cumulative += release.count_at(output.end)
    maximum = release.count_at(output.exact_at(output.count - 1))
    return PuffCountSummary(output.count, first, last, maximum, cumulative,
                            "regular_axis_closed_form_plus_exact_end")


def iter_output_puff_counts(snapshot: Any):
    """Yield (output_index, exact output time, V20 puff count); no matrices."""
    data = GaussianPuffInputSnapshot.model_validate(snapshot)
    plan = time_kernel._output_plan(data)
    release = time_kernel._release_plan(data)
    for index in range(plan.count):
        exact_time = plan.exact_at(index)
        yield index, plan.at(index), release.count_at(exact_time)


def _selection(data, selection):
    if selection is None:
        return None
    checked = ResourceSelection.model_validate(selection)
    plan = time_kernel._output_plan(data)
    def present(value):
        exact = Fraction(str(value))
        if plan.explicit is not None:
            return exact in plan.explicit
        quotient = exact / plan.step
        return ((quotient.denominator == 1 and 0 <= quotient <= plan.regular_last_index)
                or (plan.count > plan.regular_last_index + 1 and exact == plan.end))
    if (not checked.all_output_times
            and any(not present(time) for time in checked.selected_output_times_s)):
        _fail("selected_output_times_s", "选择时刻必须真实存在于V20输出轴", "export_index_error")
    return checked


def estimate_resources(snapshot: Any, selection: Any = None) -> ResourceEstimate:
    """Estimate without allocating a grid, concentration matrix or puff object."""
    data = GaussianPuffInputSnapshot.model_validate(snapshot)
    sx = deterministic_grid_axis(data.domain_x_min_m, data.domain_x_max_m, data.grid_dx_m)
    sy = deterministic_grid_axis(data.domain_y_min_m, data.domain_y_max_m, data.grid_dy_m)
    nx, ny = sx.count, sy.count
    ng, nz, nr, nc = nx * ny, len(data.eval_heights_m), len(data.fixed_receptors), len(data.components)
    puff = _puff_summary(data)
    npuff = time_kernel.release_segment_count(data)
    frames = puff.output_time_count * nz
    full_variables = 3 * (1 + nc)
    full_matrix_count = frames * full_variables
    full_records = full_matrix_count * ng
    # Per one-height V23 result: X/Y, three mixture units and three units per
    # component, plus a boolean underflow mask.
    core = ng * (FLOAT64_BYTES * (5 + 3 * nc) + BOOL_BYTES)
    # Known transient numeric buffers: Nx3 points, total/correction, one puff
    # contribution, four conversion/sum arrays, and six boolean masks.
    working = core + ng * (FLOAT64_BYTES * (3 + 2 + 1 + 4) + BOOL_BYTES * 6)
    full_retention = core * frames
    chosen = _selection(data, selection)
    release_plan = time_kernel._release_plan(data)
    if chosen is None:
        selected_time_count = puff.output_time_count
        selected_height_count = nz
        selected_puffs = puff.cumulative_puff_count
        selected_matrix_variables = full_variables
        coordinate_matrix_count = 2
        export_receptors = bool(nr)
        selected_receptor_variables = full_variables
    else:
        selected_time_count = (puff.output_time_count if chosen.all_output_times
                               else len(chosen.selected_output_times_s))
        selected_height_count = chosen.selected_evaluation_height_count
        selected_puffs = (puff.cumulative_puff_count if chosen.all_output_times else
                          sum(release_plan.count_at(Fraction(str(t)))
                              for t in chosen.selected_output_times_s))
        selected_matrix_variables = chosen.selected_matrix_variable_count
        coordinate_matrix_count = chosen.coordinate_matrix_count
        export_receptors = chosen.export_receptors
        selected_receptor_variables = chosen.selected_receptor_variable_count
    selected_frames = selected_time_count * selected_height_count
    matrix_count = selected_frames * selected_matrix_variables
    matrix_values = matrix_count * ng
    coordinate_values = coordinate_matrix_count * ng
    receptor_contrib = selected_puffs * nr if export_receptors else 0
    receptor_values = (selected_time_count * nr * selected_receptor_variables
                       if export_receptors else 0)
    binary = FLOAT64_BYTES * (matrix_values + coordinate_values + receptor_values)
    csv_bound = CSV_FLOAT64_MAX_BYTES_PER_VALUE * (matrix_values + coordinate_values + receptor_values)
    return ResourceEstimate(
        RESOURCE_ESTIMATE_VERSION, data.snapshot_id, data.input_schema_version, data.model_version,
        nx, ny, ng, nz, puff.output_time_count, frames, nr, nc, npuff, puff,
        puff.maximum_puff_count, puff.cumulative_puff_count,
        puff.maximum_puff_count * ng * nz,
        puff.cumulative_puff_count * ng * nz,
        puff.cumulative_puff_count * nr,
        full_variables, full_matrix_count, full_records, core, working, full_retention,
        selected_time_count, selected_height_count, selected_puffs,
        selected_puffs * ng * selected_height_count,
        receptor_contrib, matrix_count, matrix_values, coordinate_matrix_count,
        matrix_values, binary, csv_bound, csv_bound,
        "CSV numeric payload upper bound: each finite %.17g token plus one delimiter <=25 UTF-8 bytes; "
        "JSON/CSV headers, object/string state and filesystem allocation excluded and measured after export.",
        None, "not_configured",
    )


_VALUE_FIELDS = {
    "spatial_points_per_height": "grid_points_per_height",
    "evaluation_height_count": "evaluation_height_count",
    "puff_count": "total_release_segment_count",
    "output_frame_count": "frame_count",
    "puff_grid_contribution_count": "selected_puff_grid_contributions",
    "puff_receptor_contribution_count": "selected_puff_receptor_contributions",
    "streaming_working_set_bytes": "streaming_estimated_working_set_bytes",
    "theoretical_full_retention_bytes": "theoretical_full_retention_numeric_bytes",
    "estimated_output_bytes": "estimated_output_bytes",
    "long_table_record_count": "selected_long_table_record_count",
}
_CODES = {
    "spatial_points_per_height": "grid_size_limit",
    "evaluation_height_count": "grid_size_limit",
    "puff_count": "puff_count_limit",
    "output_frame_count": "output_frame_limit",
    "puff_grid_contribution_count": "workload_limit",
    "puff_receptor_contribution_count": "workload_limit",
    "streaming_working_set_bytes": "workload_limit",
    "theoretical_full_retention_bytes": "workload_limit",
    "estimated_output_bytes": "output_size_limit",
    "long_table_record_count": "output_size_limit",
}


def evaluate_resource_budget(estimate: ResourceEstimate, budget: Any = None) -> ResourceDecision:
    if not isinstance(estimate, ResourceEstimate):
        _fail("estimate", "必须传入当前资源估算结果")
    if budget is None:
        issue = ValidationIssue(code="resource_policy_not_configured",
            field="resource_budget", message="未配置批准的资源预算；仅返回规模估算，不能宣称资源安全已验证。",
            severity="warning", suggested_action="由调用者显式提供经过批准且版本化的各维度预算，或仅将本次运行作为受控测量。")
        return ResourceDecision("not_configured", "not_configured", None, (), (issue,), (), False)
    checked = ResourceBudget.model_validate(budget)
    triggers, warnings, errors = [], [], []
    for limit in checked.limits:
        value = getattr(estimate, _VALUE_FIELDS[limit.dimension])
        if value > limit.blocking_value:
            level = "block"
        elif value >= limit.warning_value:
            level = "warning"
        else:
            continue
        code = _CODES[limit.dimension]
        trigger = ResourceTrigger(limit.dimension, value, limit.warning_value,
                                  limit.blocking_value, level, code)
        triggers.append(trigger)
        message = (f"{limit.dimension}估算值{value}超过显式阻断值{limit.blocking_value}"
                   if level == "block"
                   else f"{limit.dimension}估算值{value}达到显式警告值{limit.warning_value}")
        issue = ValidationIssue(code=code, field=f"resource_budget.{limit.dimension}",
            message=message, severity="error" if level == "block" else "warning",
            suggested_action="显式调整输入或输出选择，或由负责人批准新的版本化资源策略；不得自动粗化、裁剪或降为float32。")
        (errors if level == "block" else warnings).append(issue)
    if errors:
        return ResourceDecision("block", "block", checked.policy_version,
                                tuple(triggers), tuple(warnings), tuple(errors), False)
    if warnings:
        # 03C V0.2 requires confirmation only for low wind and light-gas
        # applicability warnings; resource warnings have no confirmation code.
        return ResourceDecision("warning", "pass", checked.policy_version,
                                tuple(triggers), tuple(warnings), (), False)
    return ResourceDecision("allow", "pass", checked.policy_version, (), (), (), False)
