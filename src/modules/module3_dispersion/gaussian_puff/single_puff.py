"""Single-puff mixture mass concentration, 03C V0.2 §§6–8, 14.

Independent dynamic implementation: no frozen steady-kernel import (§7.1).
Briggs/rotation expressions are verified against that read-only implementation
in tests. No steady-plume formula, superposition, components or time stepping.
Every evaluation revalidates V19 and binds the segment to V20's current state.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
import math
from typing import Any

import numpy as np

from contracts.gaussian_puff_input import GaussianPuffInputSnapshot, validate_input
from contracts.gaussian_puff_validation import ValidationIssue
from .time_discretization import ReleasedSegment, released_segment_at


class SinglePuffError(ValueError):
    def __init__(self, code: str, field: str, message: str):
        self.issues = (ValidationIssue(
            code=code, field=field, message=message, severity="error",
            suggested_action="核对快照、V20当前释放段及有限数值；不得用epsilon、裁剪或假零修补。",
        ),)
        super().__init__(f"{code}: {field}: {message}")


def _fail(code, field, message):
    raise SinglePuffError(code, field, message)


def _number(value, field, *, positive=False, value_code="input_error"):
    if type(value) not in (int, float):
        _fail("input_error", field, "只接受原生实数，不转换布尔或字符串")
    try:
        result = float(value)
    except (OverflowError, ValueError):
        _fail(value_code, field, "数值不能表示为有限双精度")
    if not math.isfinite(result) or (positive and result <= 0):
        _fail(value_code, field, "必须有限，且规定的正数量必须严格大于0")
    if type(value) is int and value != result:
        _fail("input_error", field, "整数转换双精度丢失数值信息")
    return result


def dispersion_parameters(distance_m: float, surface_category: str,
                          stability_class: str) -> tuple[float, float, float]:
    """03C tables 7–8; distance is U*age, NEVER receptor distance.

    This standalone diagnostic entry validates its own inputs. Its return is not
    accepted as trusted solver input by either concentration entry.
    """
    x = np.asarray(_number(distance_m, "distance_m", positive=True), dtype=np.float64)
    if type(surface_category) is not str or surface_category not in ("open_country", "urban"):
        _fail("enum_error", "surface_category", "只允许open_country或urban")
    if type(stability_class) is not str or stability_class not in tuple("ABCDEF"):
        _fail("enum_error", "stability_class", "只允许A～F")
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
            if surface_category == "open_country":
                ay = dict(A=.22, B=.16, C=.11, D=.08, E=.06, F=.04)[stability_class]
                sy = ay * x * np.power(1.0 + .0001 * x, -.5)
                if stability_class == "A": sz = .20 * x
                elif stability_class == "B": sz = .12 * x
                elif stability_class == "C": sz = .08 * x * np.power(1.0 + .0002 * x, -.5)
                elif stability_class == "D": sz = .06 * x * np.power(1.0 + .0015 * x, -.5)
                elif stability_class == "E": sz = .03 * x * np.power(1.0 + .0003 * x, -1.0)
                else: sz = .016 * x * np.power(1.0 + .0003 * x, -1.0)
            else:
                ay = dict(A=.32, B=.32, C=.22, D=.16, E=.11, F=.11)[stability_class]
                sy = ay * x * np.power(1.0 + .0004 * x, -.5)
                if stability_class in ("A", "B"): sz = .24 * x * np.power(1.0 + .001 * x, .5)
                elif stability_class == "C": sz = .20 * x
                elif stability_class == "D": sz = .14 * x * np.power(1.0 + .0003 * x, -.5)
                else: sz = .08 * x * np.power(1.0 + .0015 * x, -.5)
    except FloatingPointError as exc:
        _fail("dispersion_parameter_error", "sigma", str(exc))
    if not (np.isfinite(sy) and np.isfinite(sz) and sy > 0 and sz > 0):
        _fail("dispersion_parameter_error", "sigma", "σ必须有限且严格为正")
    return float(sy), float(sy), float(sz)


@dataclass(frozen=True, slots=True)
class PuffParameters:
    """Diagnostic output only; never a trusted substitute for snapshot/segment."""
    snapshot_id: str
    input_schema_version: str
    model_version: str
    segment: ReleasedSegment
    query_time_s: float
    wind_speed_m_s: float
    transport_distance_m: float
    center_x_m: float
    center_y_m: float
    center_z_m: float
    sigma_x_m: float
    sigma_y_m: float
    sigma_z_m: float
    warnings: tuple[ValidationIssue, ...]
    confirmed_warning_codes: tuple[str, ...]


def _prepare(snapshot, segment, query_time_s):
    if type(segment) is not ReleasedSegment:
        _fail("input_error", "segment", "必须传入V20 ReleasedSegment")
    if type(segment.segment_index) is not int or segment.segment_index < 0:
        _fail("input_error", "segment_index", "段索引必须为非负原生整数")
    if type(segment.is_complete) is not bool:
        _fail("input_error", "is_complete", "必须为原生bool")
    for field in fields(ReleasedSegment):
        if field.name not in ("segment_index", "is_complete"):
            _number(getattr(segment, field.name), field.name,
                    positive=field.name in ("duration_s", "mass_kg", "age_s"),
                    value_code={"mass_kg": "mass_balance_error", "age_s": "puff_age_error"}.get(field.name, "input_error"))
    # Pass ORIGINAL input through V20, retaining its integer precision guard.
    canonical = released_segment_at(snapshot, query_time_s, segment.segment_index)
    if segment != canonical:
        _fail("calculation_error", "segment", "释放段与当前快照/查询时刻不一致或已被篡改；重新向V20取段")
    data = GaussianPuffInputSnapshot.model_validate(snapshot)
    u = math.hypot(data.wind_x_m_s, data.wind_y_m_s)
    age = canonical.age_s  # V20 exact decimal time difference, rounded once.
    distance = u * age
    cx = data.source_x_m + data.wind_x_m_s * age
    cy = data.source_y_m + data.wind_y_m_s * age
    if not all(math.isfinite(v) for v in (u, distance, cx, cy)) or u <= 0 or distance <= 0:
        _fail("calculation_error", "puff_center", "平流中心或传播距离非有限/非正")
    sx, sy, sz = dispersion_parameters(distance, data.surface_category, data.stability_class)
    return data, PuffParameters(
        data.snapshot_id, data.input_schema_version, data.model_version,
        canonical, float(query_time_s), u, distance, cx, cy, data.source_height_m,
        sx, sy, sz, validate_input(data).warnings, data.confirmed_warning_codes,
    )


def prepare_single_puff(snapshot: Any, segment: ReleasedSegment,
                        query_time_s: float) -> PuffParameters:
    """Revalidate inputs, bind V20 state, compute center and dispersion diagnostics."""
    return _prepare(snapshot, segment, query_time_s)[1]


def _points(points):
    if isinstance(points, np.ndarray):
        if points.dtype.kind not in "iuf" or points.ndim != 2 or points.shape[1] != 3:
            _fail("input_error", "points", "数组须为(N,3)实数坐标，不允许bool、object或字符串dtype")
        if points.dtype.kind in "iu":
            for value in points.flat:
                _number(int(value), "points")
        with np.errstate(over="raise", invalid="raise"):
            try: result = np.array(points, dtype=np.float64, copy=True)
            except FloatingPointError as exc: _fail("input_error", "points", str(exc))
    elif type(points) in (list, tuple):
        for row in points:
            if type(row) not in (list, tuple) or len(row) != 3:
                _fail("input_error", "points", "每个评价点必须为[X,Y,z]三个实数")
            for value in row: _number(value, "points")
        result = np.array(points, dtype=np.float64)
    else:
        _fail("input_error", "points", "只接收实数数组或点列表/元组")
    if result.size == 0 or not np.all(np.isfinite(result)):
        _fail("input_error", "points", "点集不得为空，所有坐标必须有限")
    if np.any(result[:, 2] < 0):
        _fail("range_error", "points.z", "评价高度不得低于地面0m")
    return result


@dataclass(frozen=True, slots=True)
class SinglePuffBatch:
    parameters: PuffParameters
    points_xyz_m: np.ndarray
    x_downwind_m: np.ndarray
    y_crosswind_m: np.ndarray
    x_relative_center_m: np.ndarray
    mixture_kg_m3: np.ndarray
    numerical_underflow: np.ndarray
    point_flags: tuple[tuple[str, ...], ...]


@dataclass(frozen=True, slots=True)
class SinglePuffPoint:
    parameters: PuffParameters
    point_xyz_m: tuple[float, float, float]
    x_downwind_m: float
    y_crosswind_m: float
    x_relative_center_m: float
    mixture_kg_m3: float
    numerical_underflow: bool
    point_flags: tuple[str, ...]


def evaluate_single_puff_points(snapshot: Any, segment: ReleasedSegment,
                                query_time_s: float, points_xyz_m) -> SinglePuffBatch:
    """Evaluate one bound puff at N global [X,Y,z] points. Output units kg/m³.

    Formula (12) evaluated in log space avoids intermediate normalization
    overflow and premature underflow in the mirror sum. Only final IEEE exp
    underflow may give zero; it is reported separately from mathematical tails.
    Arithmetic overflow/invalid derived coordinates fail, never become fake zero.
    All allocations are O(N); callers may provide bounded point chunks.
    """
    data, puff = _prepare(snapshot, segment, query_time_s)
    points = _points(points_xyz_m)
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
            dx = points[:, 0] - data.source_x_m
            dy = points[:, 1] - data.source_y_m
            # Same signed convention as frozen transform; independent per §7.1.
            x = (data.wind_x_m_s * dx + data.wind_y_m_s * dy) / puff.wind_speed_m_s
            y = (-data.wind_y_m_s * dx + data.wind_x_m_s * dy) / puff.wind_speed_m_s
            relative_x = x - puff.transport_distance_m
            horizontal = -.5 * ((relative_x / puff.sigma_x_m)**2 + (y / puff.sigma_y_m)**2)
            direct = -.5 * ((points[:, 2] - puff.center_z_m) / puff.sigma_z_m)**2
            mirror = -.5 * ((points[:, 2] + puff.center_z_m) / puff.sigma_z_m)**2
            log_norm = (math.log(puff.segment.mass_kg) - 1.5 * math.log(2 * math.pi)
                        - math.log(puff.sigma_x_m) - math.log(puff.sigma_y_m) - math.log(puff.sigma_z_m))
            log_c = log_norm + horizontal + np.logaddexp(direct, mirror)
            if not np.all(np.isfinite(log_c)):
                _fail("calculation_error", "log_concentration", "中间计算非有限")
            concentration = np.exp(log_c)
    except FloatingPointError as exc:
        _fail("calculation_error", "single_puff_formula", str(exc))
    if not np.all(np.isfinite(concentration)) or np.any(concentration < 0):
        _fail("calculation_error", "mixture_kg_m3", "浓度非有限或为负")
    underflow = concentration == 0
    flags = []
    for xx, rel, cc in zip(x, relative_x, concentration):
        current = []
        if xx < 100: current.append("near_source_warning")
        if rel > 0: current.append("center_not_arrived")
        if xx < 0 and cc > 0: current.append("global_upwind_tail")
        if query_time_s > data.release_stop_time_s: current.append("post_release_residual")
        flags.append(tuple(current) if current else ("valid",))
    for array in (points, x, y, relative_x, concentration, underflow):
        array.setflags(write=False)
    return SinglePuffBatch(puff, points, x, y, relative_x, concentration, underflow, tuple(flags))


def evaluate_single_puff_point(snapshot: Any, segment: ReleasedSegment,
                               query_time_s: float, point_xyz_m) -> SinglePuffPoint:
    """Scalar entry uses exactly the same batch formula; no second scalar kernel."""
    if type(point_xyz_m) not in (tuple, list):
        _fail("input_error", "point_xyz_m", "单点须为三个原生实数组成的tuple/list")
    result = evaluate_single_puff_points(snapshot, segment, query_time_s, [point_xyz_m])
    return SinglePuffPoint(result.parameters, tuple(float(v) for v in result.points_xyz_m[0]),
                           float(result.x_downwind_m[0]), float(result.y_crosswind_m[0]),
                           float(result.x_relative_center_m[0]), float(result.mixture_kg_m3[0]),
                           bool(result.numerical_underflow[0]), result.point_flags[0])
