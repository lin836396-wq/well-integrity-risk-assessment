"""Desktop-only acceleration of the inherited-cell VCE integral.

No quadrature change: every original cell centre is screened. For z >= 0
both reflected Gaussian exponentials are <= 1, so 2*A is an all-height
upper bound. Only columns strictly below LFL (with a rounding guard) are
discarded. Retained columns use the frozen vertical root finder and kernel.
This proves equivalence to the inherited centre quadrature, NOT sub-cell
resolution or a continuous 3-D envelope. No process-wide monkeypatch/cache.
"""
from __future__ import annotations

import math
import time
from dataclasses import asdict,dataclass
import numpy as np

from . import module3_vce_adapter as old
from .flammable_volume import VerticalIntervalResult

OPTIMIZER_VERSION = "inherited-centres-all-height-bound-v1"
MAX_SCREEN_CELLS = 2_000_000  # bounded vector scan, separate from expensive columns
MAX_PROFILE_SAMPLES = 200_000  # prevents the frozen search allocating huge lists
MAX_QUERIES = 5_000_000

@dataclass(frozen=True)
class PartialIntegratedCloud:
    """Desktop extension, deliberately NOT the frozen successful link type."""
    summary: object
    warnings: tuple
    boundary_hits: tuple
    cell_details: tuple
    downstream_vce_result: None = None
    partial_vce: object = None


class LinkCancelled(RuntimeError):
    pass


class LinkBudgetError(ValueError):
    pass


def check_cancel(cancel_check):
    if cancel_check is not None and cancel_check():
        raise LinkCancelled("本次可燃云联动已取消；未登记新结果。")


class ColumnQueries:
    """Job-local precomputation, retaining the same frozen scalar evaluations."""
    def __init__(self, snapshot, limits, molar_mass, config, cancel_check=None):
        self.s, self.limits, self.molar, self.config = snapshot, limits, molar_mass, config
        self.cancel_check = cancel_check
        self.queries = 0
        self.boundary_columns = 0

    def coordinates(self, x, y):
        return old.transform_to_wind_coordinates(
            np.asarray(x, dtype=float), np.asarray(y, dtype=float),
            source_x_m=self.s.source_x_m, source_y_m=self.s.source_y_m,
            wind_x_m_s=self.s.wind_x_m_s, wind_y_m_s=self.s.wind_y_m_s)

    def bounds(self, x, y):
        down, cross, speed = self.coordinates(x, y)
        active = down > 0
        bound = np.zeros(down.shape)
        if active.any():
            sy, sz = old.sigma_y_z(down[active], self.s.surface_category, self.s.stability_class)
            # H=z=0 gives exactly the bounding factor 2, not an actual query
            # at the project's source or display height.
            mass = old.gaussian_mixture_concentration(
                release_rate_kg_s=self.s.release_rate_kg_s, wind_speed_m_s=speed,
                sigma_y_m=sy, sigma_z_m=sz, y_crosswind_m=cross[active],
                eval_height_m=np.zeros(sz.shape), effective_source_height_m=0.)
            factor = old.mass_concentration_to_volume_percent(
                1., self.s.ambient_temperature_k, self.molar, self.s.ambient_pressure_pa)
            bound[active] = np.nextafter(mass * factor * (1. + 1e-12), np.inf)
        if not np.isfinite(bound).all() or (bound < 0).any():
            raise ValueError("可燃云候选筛选遇到无效浓度上界；未生成替代数据。")
        return bound

    def column(self, x, y, *, certified_empty=False):
        check_cancel(self.cancel_check)
        down, cross, speed = self.coordinates([x], [y])
        if down[0] <= 0:
            return None
        sy, sz = old.sigma_y_z(down, self.s.surface_category, self.s.stability_class)
        config = self.config
        upper = min(max(config.initial_upper_m, self.s.source_height_m + 4 * float(sz[0])), config.maximum_upper_m)
        if certified_empty and upper > self.s.source_height_m:
            return VerticalIntervalResult(intervals=(), searched_upper_m=upper,
                                          coarse_sample_count=0, root_count=0)
        step = min(config.coarse_step_m, float(sz[0]) / 8.)
        def profile(z):
            self.queries += 1
            if self.queries % 128 == 1:
                check_cancel(self.cancel_check)
            if self.queries > MAX_QUERIES:
                raise LinkBudgetError(f"竖直浓度查询超过 {MAX_QUERIES:,} 次预算；请减少精算单元或检查竖直搜索设置。")
            mass = float(old.gaussian_mixture_concentration(
                release_rate_kg_s=self.s.release_rate_kg_s, wind_speed_m_s=speed,
                sigma_y_m=sy, sigma_z_m=sz, y_crosswind_m=cross,
                eval_height_m=np.asarray([z]), effective_source_height_m=self.s.source_height_m)[0])
            return old.mass_concentration_to_volume_percent(
                mass, self.s.ambient_temperature_k, self.molar, self.s.ambient_pressure_pa)

        # Preflight precisely the frozen search's growth/stopping condition
        # before it allocates sample lists. This changes no search parameter.
        check_upper = upper
        while True:
            n = math.ceil(check_upper / step)
            if n + 1 > MAX_PROFILE_SAMPLES:
                raise LinkBudgetError("单柱竖直搜索采样超过安全预算；请检查近源网格与有效源高度，未自动调粗网格。")
            top = profile(check_upper)
            previous = profile(min((n-1)*step, check_upper))
            if (check_upper > self.s.source_height_m and top < self.limits.lfl_vol_percent
                    and top <= previous) or check_upper >= config.maximum_upper_m:
                break
            check_upper = min(check_upper * config.upper_growth_factor, config.maximum_upper_m)
        return old.solve_vertical_flammable_intervals(
            profile, lfl_vol_percent=self.limits.lfl_vol_percent,
            ufl_vol_percent=self.limits.ufl_vol_percent,
            effective_source_height_m=self.s.source_height_m, sigma_z_m=float(sz[0]), config=config)


def run_optimized_vce_link(snapshot, options, *, module3_result,
                           fine_cell_limit=10_000, progress_callback=None, cancel_check=None,
                           retain_partial=False, cloud_only=False):
    """Return (unchanged legacy result type, projection/stats auxiliary artifact)."""
    started = time.perf_counter()
    check_cancel(cancel_check)
    if type(options) is not old.M3VceLinkOptions:
        raise ValueError("可燃云联动设置类型不正确。")
    if type(fine_cell_limit) is not int or fine_cell_limit <= 0:
        raise ValueError("精细积分单元上限必须为正整数。")
    data = old._validated_snapshot(snapshot)
    steady = old._validated_module3_result(module3_result, data)
    from .mixture_flammability import mixture_limits
    limits = mixture_limits(data.components)
    molar = old.mixture_molar_mass_kg_mol(data)
    xa = old.deterministic_grid_axis(data.domain_x_min_m, data.domain_x_max_m, data.grid_dx_m).to_float64()
    ya = old.deterministic_grid_axis(data.domain_y_min_m, data.domain_y_max_m, data.grid_dy_m).to_float64()
    nx, ny = len(xa)-1, len(ya)-1
    count = nx*ny
    if count > MAX_SCREEN_CELLS:
        raise LinkBudgetError(f"原域 {count:,} 个单元，超过候选筛选预算 {MAX_SCREEN_CELLS:,}；未改变原网格或自动提高上限。")
    query = ColumnQueries(data, limits, molar, options.vertical_search, cancel_check)
    xc, yc = (xa[:-1]+xa[1:])/2, (ya[:-1]+ya[1:])/2
    candidates = np.zeros((ny, nx), dtype=bool)
    last_progress = None

    def report(stage, done, total):
        nonlocal last_progress
        check_cancel(cancel_check)
        key = (stage, int(100*done/max(1,total)))
        if progress_callback and key != last_progress:
            progress_callback(dict(stage=stage, completed=done, total=max(1,total),
                                   unit="单元/采样柱", message=f"{stage}：{done:,}/{total:,}"))
        last_progress = key

    report("正在筛选全高度候选区域", 0, count)
    for i, y in enumerate(yc):
        candidates[i] = query.bounds(xc, np.full(nx,y)) >= limits.lfl_vol_percent
        report("正在筛选全高度候选区域", (i+1)*nx, count)
    fine_count = int(candidates.sum())
    screen_seconds = time.perf_counter()-started
    if fine_count > fine_cell_limit:
        raise LinkBudgetError(f"原域 {count:,} 个单元；全高度筛选后仍需精算 {fine_count:,} 个，超过本次精细积分预算 {fine_cell_limit:,}。请核对工况或在高级设置中明确调整预算；未静默调粗网格。")
    details, volumes, positive = [], [], []
    refined = 0
    report("正在精算可燃区间与体积", 0, fine_count)
    for i, y in enumerate(yc):
        check_cancel(cancel_check)
        for j, x in enumerate(xc):
            selected = bool(candidates[i,j])
            interval_result = query.column(float(x), float(y), certified_empty=not selected)
            intervals = () if interval_result is None else interval_result.intervals
            thickness = math.fsum(v.thickness_m for v in intervals)
            area = float(xa[j+1]-xa[j])*float(ya[i+1]-ya[i])
            volume = area*thickness
            if not math.isfinite(volume) or volume < 0:
                raise ValueError("可燃云积分出现无效体积，未发布结果。")
            volumes.append(volume)
            if options.include_cell_details:
                details.append(old.FlammableCellDetail(i,j,float(x),float(y),area,intervals,thickness,volume,
                               0. if interval_result is None else interval_result.searched_upper_m))
            if intervals:
                positive.append(dict(cell_i=i,cell_j=j,thickness_m=thickness,
                                     intervals=[asdict(v) for v in intervals]))
            if selected:
                refined += 1
                report("正在精算可燃区间与体积", refined, fine_count)
    integration_seconds = time.perf_counter()-started-screen_seconds
    total = math.fsum(volumes)
    if not math.isfinite(total) or total <= 0:
        raise old.M3VceLinkError("no_flammable_volume", "module3_domain",
                                 "在原网格单元中心的有效高度范围内未检出可燃云；没有生成VCE或投影。")
    # Retain every original boundary node/midpoint and role. Bounding is safe
    # here as well; never substitute the candidate bounding box for M3's edge.
    points = [(role,edge,x,y) for role,edges in old._edge_roles(data).items()
              for edge in edges for x,y in old._edge_points(edge,xa,ya)]
    hits=[]
    report("正在检查原计算域截断",0,len(points))
    for n,(role,edge,x,y) in enumerate(points,1):
        empty = query.bounds([x],[y])[0] < limits.lfl_vol_percent
        result = query.column(x,y,certified_empty=bool(empty))
        if not empty:query.boundary_columns += 1
        if result is not None and result.intervals:
            down,cross,_=query.coordinates([x],[y])
            hits.append(old.BoundaryHit(role,edge,x,y,float(down[0]),float(cross[0]),result.intervals))
        report("正在检查原计算域截断",n,len(points))
    boundary_seconds=time.perf_counter()-started-screen_seconds-integration_seconds
    report("正在整理积分资料" if cloud_only else "正在计算TNO后果",0,1)
    vi=old.VceInputSnapshot(scenario_id=data.scenario_id,explosion_source_id=options.explosion_source_id.strip(),
        source_x_m=options.explosion_source_x_m,source_y_m=options.explosion_source_y_m,source_z_m=options.explosion_source_z_m,
        vs_method="direct_input",r0=options.r0,ambient_pressure_pa_a=data.ambient_pressure_pa,
        direct_vs_m3=total,overpressure_thresholds=options.overpressure_thresholds)
    partial=None
    if retain_partial and not cloud_only:
        from .vce_applicability import threshold_reference,partial_consequence
        reference=threshold_reference(vi.ambient_pressure_pa_a,vi.overpressure_thresholds.model_dump())
        if not reference['levels'][vi.r0-1]['all_valid']:partial=partial_consequence(vi)
    downstream=old.route_module4("vce",vi) if partial is None and not cloud_only else None
    report("正在整理积分资料" if cloud_only else "正在计算TNO后果",1,1)
    summary=old.M3VceLinkSummary(
        old.LINK_MODE,old.LINK_VERSION,"module3",old.STEADY_GAUSSIAN_MODEL_VERSION,
        steady.run_id,data.snapshot_id,data.scenario_id,data.input_schema_version,steady.model_version,
        (data.domain_x_min_m,data.domain_x_max_m),(data.domain_y_min_m,data.domain_y_max_m),nx,ny,count,
        (float(xa[0]),float(xa[-1])),(float(ya[0]),float(ya[-1])),
        limits.lfl_vol_percent,limits.ufl_vol_percent,limits.dataset_version,limits.method,limits.status,limits.source_summary,
        total,"possibly_truncated" if hits else "complete_at_sampled_boundaries",
        old.POSSIBLY_TRUNCATED_BOUNDARY_SEMANTICS if hits else old.SAMPLED_BOUNDARIES_CLEAR_SEMANTICS,
        len(hits),"not_performed_total_volume_only")
    warnings=(old.LinkWarning(old.BOUNDARY_WARNING_CODE,"原域边界采样仍存在可燃区间，体积和投影可能被截断。"),) if hits else ()
    from .mixture_flammability import VERSION, LIMITATION
    if limits.dataset_version == VERSION:
        warnings += (old.LinkWarning('multicomponent_screening_estimate', LIMITATION),)
    result=(old.M3VceLinkResult(summary,warnings,tuple(hits),tuple(details),downstream) if partial is None else
            PartialIntegratedCloud(summary,warnings,tuple(hits),tuple(details),partial_vce=partial))
    projection=dict(version=OPTIMIZER_VERSION,source_snapshot_id=data.snapshot_id,source_run_id=steady.run_id,
        source_scenario_id=data.scenario_id,x_edges_m=xa.tolist(),y_edges_m=ya.tolist(),positive_cells=positive,
        total_flammable_volume_m3=total,lfl_vol_percent=limits.lfl_vol_percent,ufl_vol_percent=limits.ufl_vol_percent,
        boundary_completeness_status=summary.boundary_completeness_status,
        semantics="原始XY单元中心竖直积分的水平投影估计；不是地面可燃范围，不声明亚网格分辨率。",
        stats=dict(original_cells=count,screened_columns=count,candidate_cells=fine_count,refined_cells=refined,
                   positive_cells=len(positive),boundary_samples=len(points),boundary_refined_columns=query.boundary_columns,
                   concentration_queries=query.queries,screen_seconds=screen_seconds,integration_seconds=integration_seconds,
                   boundary_seconds=boundary_seconds,tno_seconds=time.perf_counter()-started-screen_seconds-integration_seconds-boundary_seconds,
                   total_seconds=time.perf_counter()-started))
    from .vce_center import volume_center
    projection['volume_center']=volume_center(projection)
    return result,projection


def reuse_cloud(document, snapshot, options, *, retain_partial=True):
    """Re-evaluate TNO only; verified cached cells, Vs and boundaries are retained."""
    from .flammable_volume import VerticalInterval
    summary=old.M3VceLinkSummary(**document['summary'])
    warnings=tuple(old.LinkWarning(**v) for v in document['warnings'])
    def intervals(row):return tuple(VerticalInterval(**v) for v in row['intervals'])
    details=tuple(old.FlammableCellDetail(**dict(v,intervals=intervals(v))) for v in document['cell_details'])
    hits=tuple(old.BoundaryHit(**dict(v,intervals=intervals(v))) for v in document['boundary_hits'])
    vi=old.VceInputSnapshot(scenario_id=snapshot.scenario_id,explosion_source_id=options.explosion_source_id,
        source_x_m=options.explosion_source_x_m,source_y_m=options.explosion_source_y_m,source_z_m=options.explosion_source_z_m,
        vs_method='direct_input',r0=options.r0,ambient_pressure_pa_a=snapshot.ambient_pressure_pa,
        direct_vs_m3=summary.total_flammable_volume_m3,overpressure_thresholds=options.overpressure_thresholds)
    from .vce_applicability import threshold_reference,partial_consequence
    if retain_partial and not threshold_reference(vi.ambient_pressure_pa_a,vi.overpressure_thresholds.model_dump())['levels'][vi.r0-1]['all_valid']:
        return PartialIntegratedCloud(summary,warnings,hits,details,partial_vce=partial_consequence(vi))
    return old.M3VceLinkResult(summary,warnings,hits,details,old.route_module4('vce',vi))
