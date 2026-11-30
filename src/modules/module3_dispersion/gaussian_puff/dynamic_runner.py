"""Streaming V23 orchestration. V19--V22 remain unchanged.

No time-convergence acceptance, resource-estimator policy or frozen export
contract is introduced. Caller collection budgets are explicit, never defaults.
"""
from __future__ import annotations
from dataclasses import dataclass
import math
import numpy as np

from contracts.gaussian_puff_input import GaussianPuffInputSnapshot, validate_input
from . import time_discretization as times
from . import single_puff
from . import single_time
from .dynamic_results import (DynamicRunError, ConvertedConcentrations, SampledPeak,
    convert_mixture, readonly, checked_values, select_sampled_peak, peak_order)


@dataclass(frozen=True, slots=True)
class DynamicFrame:
    snapshot_id: str
    input_schema_version: str
    model_version: str
    output_time_s: float
    evaluation_height_index: int
    evaluation_height_m: float
    x_global_m: np.ndarray
    y_global_m: np.ndarray
    concentrations: ConvertedConcentrations
    value_status: np.ndarray
    applicability_flags: tuple[tuple[str, ...], ...]
    numerical_underflow: np.ndarray
    puff_count: int
    total_released_mass_kg: float
    finite_value_count: int
    natural_underflow_node_count: int
    contribution_underflow_count: int
    sampled_peaks: tuple[SampledPeak, ...]
    warnings: tuple
    confirmed_warning_codes: tuple[str, ...]
    resource_budget_status: str


def _frame(data, t, height_index):
    field = single_time.evaluate_single_time_field(data,t,evaluation_height_index=height_index)
    converted = convert_mixture(data,field.mixture_concentration_kg_m3,field.numerical_underflow)
    peaks=[]
    groups=[("mixture",None,converted.mixture)]
    groups.extend(("component",c.component_id,c.values) for c in converted.components)
    for scope, cid, values in groups:
        for unit, arr in (("kg/m3",values.kg_m3),("mg/m3",values.mg_m3),("ppmv",values.ppmv)):
            peaks.append(select_sampled_peak(arr,field.x_global_m,field.y_global_m,
                time_s=field.query_time_s,height_index=height_index,height_m=field.eval_height_m,
                unit=unit,scope=scope,species_id=cid))
    return DynamicFrame(data.snapshot_id,data.input_schema_version,data.model_version,
        field.query_time_s,height_index,field.eval_height_m,readonly(field.x_global_m),
        readonly(field.y_global_m),converted,readonly(field.value_status),
        tuple(field.applicability_flags.ravel(order="C")),readonly(field.numerical_underflow),
        field.puff_count,field.total_released_mass_kg,field.finite_value_count,
        field.natural_underflow_node_count,field.contribution_underflow_count,tuple(peaks),
        field.warnings,field.confirmed_warning_codes,field.resource_budget_status)


def iter_dynamic_frames(snapshot):
    """Validate immediately; yield time-major, explicitly indexed height slices.

    Keeps only the current frame. Consumers control retention. Physical matrices
    are direct V22 values; only sampled-maximum metadata follows V23 tie rules.
    """
    axis = times.iter_output_times(snapshot)  # retain V20 raw integer guards
    data = GaussianPuffInputSnapshot.model_validate(snapshot)
    def generate():
        for t in axis:
            for h in range(len(data.eval_heights_m)):
                yield _frame(data,t,h)
    return generate()


def _positive_budget(value, name):
    if type(value) is not int or value <= 0:
        raise DynamicRunError(name,"调用者收集预算必须为正整数", "input_error")


@dataclass(frozen=True, slots=True)
class DynamicCollection:
    frames: tuple[DynamicFrame, ...]
    sampled_peaks: tuple[SampledPeak, ...]
    stored_concentration_values: int
    resource_budget_status: str


def collect_dynamic_frames(snapshot, *, max_frames, max_concentration_values):
    """Opt-in small collection; budgets supplied explicitly by caller.

    Count stored concentration scalars, not an unvalidated RAM/disk estimator.
    """
    _positive_budget(max_frames,"max_frames")
    _positive_budget(max_concentration_values,"max_concentration_values")
    nt = times.output_time_count(snapshot)
    data = GaussianPuffInputSnapshot.model_validate(snapshot)
    from common.grid import deterministic_grid_axis
    nx = deterministic_grid_axis(data.domain_x_min_m,data.domain_x_max_m,data.grid_dx_m).count
    ny = deterministic_grid_axis(data.domain_y_min_m,data.domain_y_max_m,data.grid_dy_m).count
    nf = nt*len(data.eval_heights_m)
    nv = nf*nx*ny*3*(1+len(data.components))
    if nf > max_frames or nv > max_concentration_values:
        raise DynamicRunError("collection_budget",f"需{nf}帧/{nv}浓度值，超过调用者显式预算", "resource_limit")
    frames=tuple(iter_dynamic_frames(snapshot))
    peaks={}
    for frame in frames:
        for p in frame.sampled_peaks:
            key=(p.scope,p.species_id,p.unit)
            if key not in peaks or peak_order(p) < peak_order(peaks[key]): peaks[key]=p
    # Iteration order is organizational only; rank is independent of dict order.
    return DynamicCollection(frames,tuple(peaks.values()),nv,"not_configured")


@dataclass(frozen=True, slots=True)
class ReceptorSlice:
    snapshot_id: str
    input_schema_version: str
    model_version: str
    output_time_s: float
    receptors: tuple
    concentrations: ConvertedConcentrations | None
    value_status: tuple[str, ...]
    applicability_flags: tuple[tuple[str, ...], ...]
    puff_count: int
    total_released_mass_kg: float
    contribution_underflow_count: int
    warnings: tuple
    confirmed_warning_codes: tuple[str, ...]


def evaluate_receptors_at_time(snapshot, query_time_s):
    """Exact receptor coordinates. Same V20 selection/V21 physics/V22 sum.

    V22 grid service is not changed. Its existing private arithmetic helper is
    deliberately reused here; this dependency is covered by node-equality tests.
    No coordinate snapping, cloned puff formula or persistent puff accumulation.
    """
    count=times.released_segment_count(snapshot,query_time_s)
    data=GaussianPuffInputSnapshot.model_validate(snapshot)
    ledger=times.mass_ledger_at(data,query_time_s)
    report=validate_input(data)
    receptors=data.fixed_receptors
    n=len(receptors)
    if not n:
        return ReceptorSlice(data.snapshot_id,data.input_schema_version,data.model_version,
            float(query_time_s),(),None,(),(),count,ledger.summed_mass_kg,0,
            report.warnings,data.confirmed_warning_codes)
    points=np.array([(r.global_x_m,r.global_y_m,r.evaluation_height_m) for r in receptors],dtype=np.float64)
    total=np.zeros(n); correction=np.zeros(n)
    near=np.zeros(n,bool); upwind=np.zeros(n,bool); residual=np.zeros(n,bool)
    not_arrived=np.ones(n,bool)
    mass=[]; seen=0; underflow_count=0
    for k,segment in enumerate(times.iter_released_segments(data,query_time_s)):
        if type(segment) is not times.ReleasedSegment or segment.segment_index!=k or k>=count:
            raise DynamicRunError("segments","V20段集合不一致")
        part=single_puff.evaluate_single_puff_points(data,segment,query_time_s,points)
        values=checked_values(part.mixture_kg_m3,"receptor_contribution")
        if values.shape!=(n,) or part.numerical_underflow.shape!=(n,) or len(part.point_flags)!=n:
            raise DynamicRunError("receptor_contribution","V21结果形状不一致")
        if part.numerical_underflow.dtype!=np.bool_ or not np.array_equal(part.numerical_underflow,values==0):
            raise DynamicRunError("receptor_contribution","V21下溢标志不一致")
        total=single_time._add_neumaier(total,correction,values)
        mass.append(part.parameters.segment.mass_kg);seen+=1
        underflow_count+=int(part.numerical_underflow.sum())
        for j,flags in enumerate(part.point_flags):
            near[j]|="near_source_warning" in flags
            upwind[j]|="global_upwind_tail" in flags
            residual[j]|="post_release_residual" in flags
            not_arrived[j]&="center_not_arrived" in flags
    if seen!=count or not ledger.closed or math.fsum(mass)!=ledger.summed_mass_kg:
        raise DynamicRunError("mass_ledger","受体参与烟团与V20质量账目不一致")
    with np.errstate(over="raise",invalid="raise",under="ignore"):
        try: C=total+correction
        except FloatingPointError as exc: raise DynamicRunError("summation",str(exc)) from exc
    checked_values(C,"receptor_mixture")
    under=C==0 if count else np.zeros(n,bool)
    status=("computed" if count else "exact_zero_before_release" if query_time_s<data.release_start_time_s
            else "exact_zero_at_release_start")
    flags=[]
    for j in range(n):
        active=tuple(name for name,mask in (("near_source_warning",near),("center_not_arrived",not_arrived),
            ("global_upwind_tail",upwind),("post_release_residual",residual)) if count and mask[j])
        flags.append(active if active or not count else ("valid",))
    return ReceptorSlice(data.snapshot_id,data.input_schema_version,data.model_version,
        float(query_time_s),receptors,convert_mixture(data,C,under),(status,)*n,tuple(flags),count,
        ledger.summed_mass_kg,underflow_count,report.warnings,data.confirmed_warning_codes)


def iter_receptor_time_series(snapshot):
    """One vector of exact receptors per output time; no all-time allocation."""
    axis=times.iter_output_times(snapshot)
    data=GaussianPuffInputSnapshot.model_validate(snapshot)
    return (evaluate_receptors_at_time(data,t) for t in axis)
