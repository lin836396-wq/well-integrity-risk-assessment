"""V54 display diagnostics only. No interpolation of physical effect values."""
import math
import numpy as np
from .contracts import DisplayView, DisplayError
from .presentation import checked, plane_grid, sampled_arrivals

CAPABILITY_LABELS={'available':'可展示','partial':'受限展示','unavailable':'暂不可展示'}
QUALITY_LABELS={'SCREENING_ONLY':'筛查结果','limited_internal_validation':'受限内部验证',
    'engineering_estimate':'工程估算','not_engineering_approval':'未获工程批准','INVALID':'无效结果','FORMAL':'上游正式级别（非本模块审批）'}
DISTANCE_NAMES={'jet_fire':'泄漏点参考距离 [m]','fireball':'火球地面水平距离 [m]','vce':'爆炸源径向距离 [m]'}

def boundary_checks(view: DisplayView) -> tuple[dict,...]:
    """Each original-grid perimeter, before any display focus. >= includes equality."""
    v=checked(view);grid=plane_grid(v);rows=[]
    for t in v.thresholds if v.display_id=='D31' else ():
        if grid is None or min(len(grid[0]),len(grid[1]))<2:
            rows.append(dict(threshold_id=t.threshold_id,value=t.value,unit=t.unit,status='boundary_unverified',hit_ids=[],unknown_count=None));continue
        xs,ys,_=grid
        edge=[p for p in v.samples if p.x_m in (xs[0],xs[-1]) or p.y_m in (ys[0],ys[-1])]
        hits=[p.point_id for p in edge if p.value is not None and p.value>=t.value]
        unknown=sum(p.value is None for p in edge)
        rows.append(dict(threshold_id=t.threshold_id,value=t.value,unit=t.unit,
            status='possibly_truncated' if hits else 'boundary_unknown' if unknown else 'sampled_boundaries_clear',
            hit_ids=hits,unknown_count=unknown,boundary_point_count=len(edge),scope='original_grid_boundary_samples_only'))
    return tuple(rows)

def focus_bounds(view: DisplayView):
    """Positive original nodes + one index padding, clipped to full grid. No cutoff."""
    v=checked(view);grid=plane_grid(v)
    if v.display_id!='D31' or v.time_s is None or grid is None:return None
    xs,ys,a=grid;indices=np.argwhere(np.isfinite(a)&(a>0))
    if not len(indices):return None
    i0,j0=np.maximum(indices.min(axis=0)-1,0);i1,j1=np.minimum(indices.max(axis=0)+1,np.array(a.shape)-1)
    return (float(xs[j0]),float(xs[j1]),float(ys[i0]),float(ys[i1]))

def radial_samples(view: DisplayView) -> tuple[dict,...]:
    v=checked(view);ref=v.m4_distance_reference
    if v.display_id!='D4' or not v.samples:return ()
    if ref is None or not ref.ground_radial_supported:
        raise DisplayError('distance_reference_missing','m4_distance_reference','Verified M4 radial geometry required')
    if ref.source_xyz_m[2]!=0 or any(p.z_m!=0 for p in v.samples):
        raise DisplayError('spatial_domain_mismatch','samples','Only approved ground geometry')
    x0,y0,_=ref.source_xyz_m
    rows=[]
    for p in v.samples:
        distance=math.hypot(p.x_m-x0,p.y_m-y0)
        if not math.isfinite(distance):raise DisplayError('nonfinite_distance',p.point_id,'Invalid display distance')
        rows.append(dict(point_id=p.point_id,distance_m=distance,effect_value=p.value,effect_unit=v.unit,status=p.status))
    return tuple(rows)

def display_diagnostics(view: DisplayView) -> dict:
    v=checked(view);boundaries=boundary_checks(v);notes=[]
    state='possibly_truncated' if any(r['status']=='possibly_truncated' for r in boundaries) else 'boundary_unknown' if any(r['status'] in ('boundary_unknown','boundary_unverified') for r in boundaries) else 'sampled_boundaries_clear' if boundaries else 'not_assessed'
    if state=='possibly_truncated':notes.append('等值线可能延伸至计算域外')
    if state=='boundary_unknown':notes.append('部分计算域边界未知，不能判断范围完整性')
    if v.display_id=='D31':
        notes.append('仅显示原始浓度；阈值不得解释为疏散范围')
        if not v.thresholds:notes.append('未提供显示阈值，不判定伤害范围或阈值边界')
        elif all(t.kind=='reference' for t in v.thresholds):notes.append('所示阈值为参考线，不是批准伤害判据')
    focus=focus_bounds(v)
    if focus is not None:notes.append('自动聚焦正值采样区域；未平滑、未改值，完整域数据保留')
    arrivals=sampled_arrivals(v) if v.series else ()
    if v.display_id=='D32':
        notes.append('不进行时间插值；首次采样命中不等于精确物理到达')
        for r in arrivals:
            if r['first_sampled_hit_s'] is not None:
                prev='无' if r['previous_sample_s'] is None else f"{r['previous_sample_s']:g} s"
                notes.append(f"首次采样命中 {r['first_sampled_hit_s']:g} s；前一采样时刻 {prev}")
    radial=radial_samples(v)
    if v.display_id=='D4':
        if v.m4_distance_reference:notes.append(v.m4_distance_reference.distance_semantics)
        notes.append('离散点不连线、不外推；阈值距离直接来自原结果' if v.samples else '仅阈值距离表，不反推连续效应值')
    grid=plane_grid(v)
    nonzero=sum(p.value is not None and p.value>0 for p in v.samples)
    if v.display_id=='D5I':
        if grid is not None and min(grid[2].shape)>=2:
            ny,nx=grid[2].shape;notes.append(f'{ny}×{nx}'+('稀疏采样' if min(nx,ny)<=3 else '原始采样')+f'；共{len(v.samples)}个节点，{nonzero}个非零节点')
            notes.append('填色/等值线为显示插值（填色最近邻，等值线线性）')
        else:
            notes.append(f'离散点结果；共{len(v.samples)}个评价点，{nonzero}个非零节点')
            notes.append('当前点集不足以形成二维个人风险分布；不补点、不补零、不插值')
        notes.append('不是正式个人风险空间分布；未知保留，开发目标只定位不判影响')
    positive=tuple((n,f) for n,f in v.fn_points if f>0)
    zeros=sum(f==0 for _,f in v.fn_points)
    if v.display_id=='D5S':
        notes.append(f'当前{len(v.fn_points)}个F–N点中{len(positive)}个正值点，另外{zeros}个点为零')
        notes.append('零值不进入双对数坐标，原数据完整保留；社会风险仅筛查')
        if len(positive)<2:notes.append('当前结果不足以形成连续F–N曲线')
    if v.display_id=='D34':notes.extend(('0：未进入可燃范围；1：进入可燃范围；灰色：未知',
        'UFL为工程估算；边界完整仅指已采样边界，不代表无限空间包络'))
    return dict(presentation_revision='m6_display_revision_v0.1.1',capability_label=CAPABILITY_LABELS[v.capability],
        quality_label=QUALITY_LABELS.get(v.trace.quality_status,'上游质量状态见详情'),result_state=state,
        threshold_boundaries=boundaries,focus_bounds_xy_m=focus,arrivals=arrivals,radial_samples=radial,
        positive_fn_points=positive,fn_total_count=len(v.fn_points),fn_zero_count=zeros,
        original_sample_count=len(v.samples),nonzero_sample_count=nonzero,notes=tuple(notes))
