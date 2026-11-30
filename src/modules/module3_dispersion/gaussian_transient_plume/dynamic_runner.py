"""Streaming multi-time orchestration for the V0.1 transient-plume prototype."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from typing import Any

import numpy as np

from contracts.gaussian_transient_plume_input import (
    GaussianTransientPlumeInputSnapshot,
    derive_output_times,
)

from . import single_time as v32_single_time
from .component_conversion import convert_mixture_concentrations
from .dynamic_results import (
    ConcentrationValues,
    ConvertedConcentrations,
    DynamicFrame,
    DynamicRunCollection,
    DynamicRunSummary,
    RESOURCE_BUDGET_STATUS,
    ReceptorTimeRecord,
    SampledMaximum,
)
from .propagation import defensive_snapshot, validate_query_time
from .results import PropagationState, ValueStatus
from .resource_precheck import iter_output_times, output_time_count, full_collection_selection, precheck_resources
from .dynamic_results import NumericalResultError


_QUANTITIES = (
    ("kg_m3", "mass_concentration", "kg/m3"),
    ("mg_m3", "mass_concentration", "mg/m3"),
    ("ppmv", "mole_fraction_concentration", "ppmv"),
)


def _strict_positive_integer(value: Any, name: str) -> int:
    if type(value) is not int:
        raise TypeError(f"{name} must be a strict integer")
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


def _array_for_quantity(values: ConcentrationValues, attribute: str) -> np.ndarray:
    return np.asarray(getattr(values, attribute), dtype=np.float64)


def select_frame_sampled_maximum(
    *,
    values: Any,
    species_id: str,
    quantity: str,
    unit: str,
    output_time_s: float,
    evaluation_height_index: int,
    evaluation_height_m: float,
    global_x_m: Any,
    global_y_m: Any,
    propagation_state: Any,
    value_status: Any,
) -> SampledMaximum | None:
    """Choose a frame representative using exact value ties then X/Y order."""
    array = np.asarray(values, dtype=np.float64)
    x = np.asarray(global_x_m, dtype=np.float64)
    y = np.asarray(global_y_m, dtype=np.float64)
    states = np.asarray(propagation_state, dtype=object)
    statuses = np.asarray(value_status, dtype=object)
    if not (array.shape == x.shape == y.shape == states.shape == statuses.shape):
        raise ValueError("sampled maximum inputs must have identical shapes")
    for index in np.ndindex(array.shape):
        value = array[index]
        if (np.isinf(value) or (np.isfinite(value) and value < 0)
                or statuses[index] is ValueStatus.CALCULATION_FAILED
                or states[index] is PropagationState.NUMERICAL_ERROR
                or (np.isnan(value) and (statuses[index] is not ValueStatus.NOT_COMPUTABLE
                    or states[index] is not PropagationState.UPWIND_OR_SOURCE_ZONE))):
            raise NumericalResultError("sampled_maximum", "非法值不能被最大值统计忽略",
                time=output_time_s, height=evaluation_height_m, species=species_id,
                x=float(x[index]), y=float(y[index]))
    finite = np.isfinite(array)
    if not np.any(finite):
        return None
    maximum = float(np.max(array[finite]))
    candidates = np.argwhere(finite & (array == maximum))
    index = min(
        (tuple(int(item) for item in row) for row in candidates),
        key=lambda idx: (float(x[idx]), float(y[idx])),
    )
    if len(index) != 2:
        raise ValueError("frame concentration arrays must have [Ny,Nx] shape")
    grid_i, grid_j = index
    return SampledMaximum(
        species_id=species_id,
        quantity=quantity,
        unit=unit,
        value=maximum,
        output_time_s=output_time_s,
        evaluation_height_index=evaluation_height_index,
        evaluation_height_m=evaluation_height_m,
        global_x_m=float(x[index]),
        global_y_m=float(y[index]),
        grid_i=grid_i,
        grid_j=grid_j,
        propagation_state=states[index],
        value_status=statuses[index],
    )


def _frame_maxima(
    field: Any,
    concentrations: ConvertedConcentrations,
    *,
    output_time_s: float,
    height_index: int,
) -> tuple[SampledMaximum, ...]:
    entries: list[SampledMaximum] = []
    species = [("mixture", concentrations.mixture)] + [
        (component.component_id, component.concentration)
        for component in concentrations.components
    ]
    for species_id, values in species:
        for attribute, quantity, unit in _QUANTITIES:
            maximum = select_frame_sampled_maximum(
                values=_array_for_quantity(values, attribute),
                species_id=species_id,
                quantity=quantity,
                unit=unit,
                output_time_s=output_time_s,
                evaluation_height_index=height_index,
                evaluation_height_m=field.evaluation_height_m,
                global_x_m=field.global_x_m,
                global_y_m=field.global_y_m,
                propagation_state=field.propagation_state,
                value_status=field.value_status,
            )
            if maximum is not None:
                entries.append(maximum)
    return tuple(entries)


def _make_frame(
    data: GaussianTransientPlumeInputSnapshot,
    *,
    output_time_s: float,
    evaluation_height_index: int,
    evaluation_height_m: float,
) -> DynamicFrame:
    field = v32_single_time.evaluate_transient_plume_field(
        data,
        query_time_s=output_time_s,
        evaluation_height_m=evaluation_height_m,
    )
    concentrations = convert_mixture_concentrations(
        data,
        mixture_kg_m3=field.mixture_kg_m3,
        value_status=field.value_status,
        output_time_s=output_time_s,
        evaluation_height_m=evaluation_height_m,
        global_x_m=field.global_x_m,
        global_y_m=field.global_y_m,
    )
    return DynamicFrame(
        output_time_s=output_time_s,
        evaluation_height_index=evaluation_height_index,
        evaluation_height_m=evaluation_height_m,
        field=field,
        concentrations=concentrations,
        sampled_maxima=_frame_maxima(
            field,
            concentrations,
            output_time_s=output_time_s,
            height_index=evaluation_height_index,
        ),
    )


def iter_transient_plume_frames(
    snapshot: GaussianTransientPlumeInputSnapshot,
) -> Iterator[DynamicFrame]:
    """Yield time-major then height-major frames without storing full history."""
    data = defensive_snapshot(snapshot)
    output_times = iter_output_times(data)
    heights = tuple(data.eval_heights_m)

    def iterator() -> Iterator[DynamicFrame]:
        for output_time in output_times:
            for height_index, height in enumerate(heights):
                yield _make_frame(
                    data,
                    output_time_s=output_time,
                    evaluation_height_index=height_index,
                    evaluation_height_m=height,
                )

    return iterator()


def _scalar_concentrations(
    data: GaussianTransientPlumeInputSnapshot,
    point: Any,
) -> ConvertedConcentrations:
    return convert_mixture_concentrations(
        data,
        mixture_kg_m3=np.asarray(point.mixture_kg_m3, dtype=np.float64),
        value_status=np.asarray(point.value_status, dtype=object),
        output_time_s=point.query_time_s,
        evaluation_height_m=point.evaluation_height_m,
        global_x_m=np.asarray(point.global_x_m, dtype=np.float64),
        global_y_m=np.asarray(point.global_y_m, dtype=np.float64),
    )


def evaluate_converted_receptors_at_time(
    snapshot: GaussianTransientPlumeInputSnapshot,
    *,
    query_time_s: Any,
) -> tuple[ReceptorTimeRecord, ...]:
    """Evaluate contract receptors at their exact coordinates for any valid time."""
    data = defensive_snapshot(snapshot)
    query = validate_query_time(data, query_time_s)
    results = v32_single_time.evaluate_transient_receptors_at_time(
        data, query_time_s=query
    )
    return tuple(
        ReceptorTimeRecord(
            receptor_id=item.receptor_id,
            receptor_name=item.receptor_name,
            output_time_s=query,
            point=item.result,
            concentrations=_scalar_concentrations(data, item.result),
        )
        for item in results
    )


def iter_transient_receptor_time_series(
    snapshot: GaussianTransientPlumeInputSnapshot,
) -> Iterator[ReceptorTimeRecord]:
    """Yield exact-coordinate receptor records in time then receptor-ID order."""
    data = defensive_snapshot(snapshot)
    output_times = iter_output_times(data)

    def iterator() -> Iterator[ReceptorTimeRecord]:
        for output_time in output_times:
            yield from evaluate_converted_receptors_at_time(
                data, query_time_s=output_time
            )

    return iterator()


def _global_maxima(entries: tuple[SampledMaximum, ...]) -> tuple[SampledMaximum, ...]:
    grouped: dict[tuple[str, str, str], list[SampledMaximum]] = {}
    for item in entries:
        grouped.setdefault((item.species_id, item.quantity, item.unit), []).append(item)
    winners: list[SampledMaximum] = []
    for key in sorted(grouped):
        winners.append(min(
            grouped[key],
            key=lambda item: (
                -item.value,
                item.output_time_s,
                item.evaluation_height_m,
                item.global_x_m,
                item.global_y_m,
            ),
        ))
    return tuple(winners)


def _receptor_maxima(
    records: tuple[ReceptorTimeRecord, ...],
) -> tuple[SampledMaximum, ...]:
    candidates: list[SampledMaximum] = []
    for record in records:
        species = [("mixture", record.concentrations.mixture)] + [
            (item.component_id, item.concentration)
            for item in record.concentrations.components
        ]
        for species_id, values in species:
            for attribute, quantity, unit in _QUANTITIES:
                value = float(np.asarray(getattr(values, attribute)))
                if not np.isfinite(value):
                    continue
                candidates.append(SampledMaximum(
                    species_id=f"{record.receptor_id}:{species_id}",
                    quantity=quantity,
                    unit=unit,
                    value=value,
                    output_time_s=record.output_time_s,
                    evaluation_height_index=-1,
                    evaluation_height_m=record.point.evaluation_height_m,
                    global_x_m=record.point.global_x_m,
                    global_y_m=record.point.global_y_m,
                    grid_i=-1,
                    grid_j=-1,
                    propagation_state=record.point.propagation_state,
                    value_status=record.point.value_status,
                ))
    return _global_maxima(tuple(candidates))


def collect_transient_plume_run(
    snapshot: GaussianTransientPlumeInputSnapshot,
    *,
    max_frames: Any,
    max_concentration_values: Any,
    resource_budget=None,
    progress_callback=None,
) -> DynamicRunCollection:
    """Explicitly collect a small run after caller-provided memory guardrails."""
    # No caller supplied 'passed' flag or reusable token: bind current snapshot,
    # full selection and current explicit policy by recomputing every call.
    check = precheck_resources(snapshot, full_collection_selection(snapshot), resource_budget)
    if not check.allowed:
        raise ValueError(f"{check.issue_code}: {check.message}")
    data = defensive_snapshot(snapshot)
    frame_budget = _strict_positive_integer(max_frames, "max_frames")
    value_budget = _strict_positive_integer(
        max_concentration_values, "max_concentration_values"
    )
    output_times = tuple(iter_output_times(data))
    frame_count = len(output_times) * len(data.eval_heights_m)
    if frame_count > frame_budget:
        raise ValueError("requested frame count exceeds caller-provided max_frames")
    # Component results contain mixture plus every component in three units.
    from common.grid import deterministic_grid_axis
    nx = deterministic_grid_axis(
        data.domain_x_min_m, data.domain_x_max_m, data.grid_dx_m
    ).count
    ny = deterministic_grid_axis(
        data.domain_y_min_m, data.domain_y_max_m, data.grid_dy_m
    ).count
    grid_point_count = nx * ny
    concentration_values = (
        frame_count * grid_point_count * (1 + len(data.components)) * 3
    )
    if concentration_values > value_budget:
        raise ValueError(
            "requested collected concentration values exceed caller-provided budget"
        )
    from .result_validation import validated_frame, validated_receptor
    receptor_record_count = len(output_times) * len(data.fixed_receptors)
    total_work = frame_count + receptor_record_count + 1
    completed_work = 0

    def report(message: str) -> None:
        if progress_callback is None:
            return
        try:
            progress_callback({
                "completed": completed_work,
                "total": total_work,
                "unit": "结果单元",
                "message": message,
            })
        except Exception:
            pass

    def checked_frames():
        nonlocal completed_work
        stream = iter_transient_plume_frames(data)
        for t in output_times:
            for hi in range(len(data.eval_heights_m)):
                frame = validated_frame(data, next(stream), t, hi)
                completed_work += 1
                report(f"已完成动态浓度帧：{completed_work}/{frame_count}")
                yield frame
        if next(stream, None) is not None:
            raise ValueError("unexpected extra frame")
    frames = tuple(checked_frames())
    def checked_receptors():
        nonlocal completed_work
        stream = iter_transient_receptor_time_series(data)
        for t in output_times:
            for receptor in data.fixed_receptors:
                record = validated_receptor(data, next(stream), t, receptor)
                completed_work += 1
                finished = completed_work - frame_count
                report(f"已完成监测点时间记录：{finished}/{receptor_record_count}")
                yield record
        if next(stream, None) is not None:
            raise ValueError("unexpected extra receptor record")
    receptor_records = tuple(checked_receptors())
    state_counts: Counter[str] = Counter()
    all_frame_peaks: list[SampledMaximum] = []
    for frame in frames:
        frame.evaluation_statistics  # centralized matrix/count invariant
        state_counts.update(frame.field.state_counts)
        all_frame_peaks.extend(frame.sampled_maxima)
    summary = DynamicRunSummary(
        snapshot_id=data.snapshot_id,
        model_version=data.model_version,
        input_schema_version=data.input_schema_version,
        output_time_count=len(output_times),
        evaluation_height_count=len(data.eval_heights_m),
        frame_count=len(frames),
        grid_point_count=grid_point_count,
        component_count=len(data.components),
        receptor_count=len(data.fixed_receptors),
        receptor_record_count=len(receptor_records),
        total_nan_values=sum(frame.field.nan_count for frame in frames),
        total_deterministic_zero_values=sum(
            frame.field.deterministic_zero_count for frame in frames
        ),
        total_natural_underflow_values=sum(
            frame.field.natural_underflow_count for frame in frames
        ),
        state_counts=tuple(sorted(state_counts.items())),
        sampled_maxima=_global_maxima(tuple(all_frame_peaks)),
        receptor_maxima=_receptor_maxima(receptor_records),
        has_before_release_frame=any(t < data.release_start_time_s for t in output_times),
        has_release_active_frame=any(
            data.release_start_time_s <= t < data.release_end_time_s
            for t in output_times
        ),
        has_after_release_frame=any(t >= data.release_end_time_s for t in output_times),
        warning_codes=frames[0].field.warning_codes if frames else (),
        confirmed_warning_codes=data.confirmed_warning_codes,
        resource_budget_status="pass",
    )
    if summary.evaluation_statistics['point_count'] != frame_count * grid_point_count:
        raise NumericalResultError('summary', '多帧状态计数与评价集合不一致')
    completed_work += 1
    report("已汇总动态计算结果")
    return DynamicRunCollection(
        frames=frames,
        receptor_time_series=receptor_records,
        summary=summary,
    )


__all__ = [
    "collect_transient_plume_run",
    "evaluate_converted_receptors_at_time",
    "iter_transient_plume_frames",
    "iter_transient_receptor_time_series",
    "select_frame_sampled_maximum",
]
