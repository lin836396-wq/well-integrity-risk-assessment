"""03C V0.2 §8.2: one query time, one selected height, mixture kg/m³ only.

V19 validates; V20 owns release discretization; V21 owns every concentration
contribution. This service owns grid organization and deterministic compensated
summation only. It neither copies a physical kernel nor accepts caller puffs.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any
import numpy as np

from common.grid import deterministic_grid_axis
from contracts.gaussian_puff_input import GaussianPuffInputSnapshot, validate_input
from contracts.gaussian_puff_validation import ValidationIssue
from . import time_discretization as time_kernel
from . import single_puff as puff_kernel


class SingleTimeError(ValueError):
    def __init__(self, code: str, field: str, message: str):
        self.issues = (ValidationIssue(code=code, field=field, message=message,
            severity="error", suggested_action="核对合法快照、当前释放段、网格与数值可表示性；不得以裁剪、epsilon或假零修补。"),)
        super().__init__(f"{code}: {field}: {message}")


def _fail(code, field, message):
    raise SingleTimeError(code, field, message)


@dataclass(frozen=True, slots=True)
class PuffContributionSummary:
    parameters: puff_kernel.PuffParameters
    finite_value_count: int
    natural_underflow_count: int
    sampled_minimum_kg_m3: float
    sampled_maximum_kg_m3: float


@dataclass(frozen=True, slots=True)
class SampledMaximum:
    value_kg_m3: float
    grid_i: int
    grid_j: int
    x_global_m: float
    y_global_m: float
    eval_height_m: float


@dataclass(frozen=True, slots=True)
class SingleTimeField:
    """Prototype diagnostic slice, NOT a full dynamic result/export contract."""
    snapshot_id: str
    input_schema_version: str
    model_version: str
    query_time_s: float
    eval_height_m: float
    x_global_m: np.ndarray
    y_global_m: np.ndarray
    mixture_concentration_kg_m3: np.ndarray
    value_status: np.ndarray
    applicability_flags: np.ndarray
    numerical_underflow: np.ndarray
    puff_count: int
    grid_point_count: int
    theoretical_contribution_count: int
    matrix_shape: tuple[int, int]
    finite_value_count: int
    natural_underflow_node_count: int
    contribution_underflow_count: int
    total_released_mass_kg: float
    mass_ledger: time_kernel.MassLedger
    puffs: tuple[PuffContributionSummary, ...]
    sampled_maximum: SampledMaximum
    warnings: tuple[ValidationIssue, ...]
    confirmed_warning_codes: tuple[str, ...]
    resource_budget_status: str


def _add_neumaier(total, correction, values):
    """Streaming Neumaier: (total + correction) approximates the exact sum.

    Fixed increasing segment order. Every expression has O(N) size, never K×N.
    No clipping if finite arithmetic cannot represent the intermediate sum.
    """
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
            new_total = total + values
            residue = np.where(np.abs(total) >= np.abs(values),
                               (total - new_total) + values,
                               (values - new_total) + total)
            correction += residue
    except FloatingPointError as exc:
        _fail("calculation_error", "summation", str(exc))
    if not np.all(np.isfinite(new_total)) or not np.all(np.isfinite(correction)):
        _fail("calculation_error", "summation", "补偿求和中间量非有限")
    return new_total


def evaluate_single_time_field(snapshot: Any, query_time_s: float, *,
                               evaluation_height_index: int) -> SingleTimeField:
    """Evaluate exactly one query in [0,t_end] at a snapshot-listed height.

    Height selection is explicit (no hidden default). There is no caller segment,
    mass, sigma, output time schedule or resource threshold override. Invalid
    input/calculation raises structured errors, without returning a partial field.
    """
    # Use raw input first so V20's integer-to-float time precision guard survives.
    count = time_kernel.released_segment_count(snapshot, query_time_s)
    data = GaussianPuffInputSnapshot.model_validate(snapshot)
    if type(evaluation_height_index) is not int or not 0 <= evaluation_height_index < len(data.eval_heights_m):
        _fail("input_error", "evaluation_height_index", "必须为快照评价高度列表内的原生整数索引")
    height = data.eval_heights_m[evaluation_height_index]
    ledger = time_kernel.mass_ledger_at(data, query_time_s)
    if count != ledger.segment_count or not ledger.closed:
        _fail("mass_balance_error", "mass_ledger", "V20计数或质量账目不一致")
    report = validate_input(data)
    ax = deterministic_grid_axis(data.domain_x_min_m, data.domain_x_max_m, data.grid_dx_m)
    ay = deterministic_grid_axis(data.domain_y_min_m, data.domain_y_max_m, data.grid_dy_m)
    n = ax.count * ay.count
    try:
        X, Y = np.meshgrid(ax.to_float64(), ay.to_float64(), indexing="xy")
        if not np.all(np.isfinite(X)) or not np.all(np.isfinite(Y)):
            _fail("grid_definition_error", "grid", "网格坐标必须有限")
        points = np.column_stack((X.ravel(order="C"), Y.ravel(order="C"), np.full(n, height)))
        total, correction = np.zeros(n), np.zeros(n)
        # Flags are aggregated per node. 'Center not arrived' means ALL puff
        # centers have not passed; OR of per-puff flags would be incorrect.
        near, upwind, residual = np.zeros(n, bool), np.zeros(n, bool), np.zeros(n, bool)
        center_not_arrived = np.ones(n, bool)
        summaries = []
        underflow_contributions = 0
        for expected_index, segment in enumerate(time_kernel.iter_released_segments(data, query_time_s)):
            if expected_index >= count or type(segment) is not time_kernel.ReleasedSegment or segment.segment_index != expected_index:
                _fail("calculation_error", "segments", "段索引非递增、重复、缺失或超过V20计数")
            # The V21 PUBLIC entry revalidates and binds this segment to t/data.
            contribution = puff_kernel.evaluate_single_puff_points(data, segment, query_time_s, points)
            values = contribution.mixture_kg_m3
            under = contribution.numerical_underflow
            if not isinstance(values, np.ndarray) or values.shape != (n,) or values.dtype != np.float64:
                _fail("result_shape_error", "contribution", "V21贡献必须为N个float64")
            if not np.all(np.isfinite(values)) or np.any(values < 0):
                _fail("calculation_error", "contribution", "V21贡献非有限或为负")
            if not isinstance(under, np.ndarray) or under.shape != (n,) or under.dtype != np.bool_ or not np.array_equal(under, values == 0):
                _fail("calculation_error", "numerical_underflow", "V21自然下溢标志不一致")
            if len(contribution.point_flags) != n:
                _fail("result_shape_error", "point_flags", "V21点级标志数量错误")
            total = _add_neumaier(total, correction, values)
            for j, flags in enumerate(contribution.point_flags):
                near[j] |= "near_source_warning" in flags
                upwind[j] |= "global_upwind_tail" in flags
                residual[j] |= "post_release_residual" in flags
                center_not_arrived[j] &= "center_not_arrived" in flags
            zeros = int(np.count_nonzero(under))
            underflow_contributions += zeros
            summaries.append(PuffContributionSummary(contribution.parameters, n, zeros,
                                                       float(values.min()), float(values.max())))
        if len(summaries) != count:
            _fail("calculation_error", "segments", "实际参与段数与V20计数不一致")
        mass = math.fsum(p.parameters.segment.mass_kg for p in summaries)
        if not math.isfinite(mass) or mass != ledger.summed_mass_kg:
            _fail("mass_balance_error", "total_released_mass_kg", "实际参与质量与V20同刻账目不一致")
        with np.errstate(over="raise", invalid="raise", under="ignore"):
            combined = total + correction
        if not np.all(np.isfinite(combined)) or np.any(combined < 0):
            _fail("calculation_error", "mixture_concentration_kg_m3", "合计浓度非有限或为负")
        if count:
            status = "computed"
            natural_underflow = combined == 0
        else:
            status = ("exact_zero_before_release" if query_time_s < data.release_start_time_s
                      else "exact_zero_at_release_start")
            natural_underflow = np.zeros(n, bool)
        flags = np.empty(n, dtype=object)
        for j in range(n):
            active = tuple(name for name, mask in (("near_source_warning", near),
                           ("center_not_arrived", center_not_arrived), ("global_upwind_tail", upwind),
                           ("post_release_residual", residual)) if count and mask[j])
            flags[j] = active if active or not count else ("valid",)
        shape = (ay.count, ax.count)
        C = combined.reshape(shape, order="C")
        status_array = np.full(shape, status)
        flags = flags.reshape(shape)
        natural_underflow = natural_underflow.reshape(shape)
        # Deterministic first row-major tied sample; not a continuous-space maximum.
        index = int(np.argmax(combined))
        i, j = divmod(index, ax.count)
        maximum = SampledMaximum(float(C[i,j]), i, j, float(X[i,j]), float(Y[i,j]), height)
        for array in (X, Y, C, status_array, flags, natural_underflow): array.setflags(write=False)
        return SingleTimeField(data.snapshot_id, data.input_schema_version, data.model_version,
            float(query_time_s), height, X, Y, C, status_array, flags, natural_underflow,
            count, n, count*n, shape, n, int(np.count_nonzero(natural_underflow)),
            underflow_contributions, mass, ledger, tuple(summaries), maximum,
            report.warnings, data.confirmed_warning_codes, report.derived_preview.resource_budget_status)
    except MemoryError as exc:
        _fail("resource_limit", "allocation", f"实际内存分配失败，未设置未经实测的资源阈值：{exc}")
    except (FloatingPointError, OverflowError) as exc:
        _fail("calculation_error", "single_time_field", str(exc))
