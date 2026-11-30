"""Display-only TNO sampling for explicitly partial desktop results, not D09/M5.

No radius is invented: the valid curve annulus plans the initial viewport.
Raw values use the same planar-distance and TNO evaluator as frozen D09.
"""
import numpy as np
from .trial_service import loads,raw,sha,put
from .jet_field import boundary_info
from services.vce_applicability import evaluate_points

def load_field(store,task,context,settings):
    binding,request,snap,native=store.identity(task,context,settings)
    path=store.root/(sha(raw(['partial_v1',binding]))+'.json')
    if not path.exists():return None
    envelope=loads(path.read_text(encoding='utf-8'));body=envelope['body']
    if envelope['sha256']!=sha(raw(body)) or body['binding']!=binding or body['kind']!='partial_display_only':
        raise ValueError('部分VCE展示文件与原任务不一致。')
    x,y=body['x_m'],body['y_m'];values=np.array([[np.nan if v is None else v for v in row] for row in body['values_kpa']])
    if values.shape!=(len(y),len(x)) or len(x)!=settings.nodes_per_axis or len(y)!=settings.nodes_per_axis:
        raise ValueError('部分VCE显示网格尺寸不一致。')
    if body['thresholds_kpa']!=[r['threshold_kpa'] for r in native.partial_vce['thresholds'] if r['status']=='valid']:
        raise ValueError('部分VCE展示阈值与已保存适用状态不一致。')
    if body['boundary']!=boundary_info(values,body['thresholds_kpa']):raise ValueError('部分VCE展示边界状态不一致。')
    return dict(body,values_kpa=values,path=str(path))

def generate_field(store,task,context,settings,progress,cancel_check=lambda:False):
    progress(dict(stage='正在读取已有场数据',percent=2,phase='cache_lookup'))
    if cancel_check():raise InterruptedError('用户取消了空间场生成。')
    existing=load_field(store,task,context,settings)
    if existing is not None:
        progress(dict(stage='已读取已有场数据',percent=88,phase='cache_hit'))
        return existing
    progress(dict(stage='正在准备采样',percent=5,phase='prepare'))
    binding,request,snap,native=store.identity(task,context,settings);store.runs.session()
    partial=native.partial_vce
    radii=[r['radius_m'] for r in partial['thresholds'] if r['status']=='valid']
    radius=settings.initial_half_width_m or min(settings.max_half_width_m,1.1*max(radii) if radii else partial['valid_distance_m'][1])
    levels=[r['threshold_kpa'] for r in partial['thresholds'] if r['status']=='valid'];history=[]
    possible_rounds=1;planned_radius=radius
    if settings.automatic:
        while possible_rounds<settings.max_expansions+1 and planned_radius<settings.max_half_width_m:
            planned_radius=min(planned_radius*2,settings.max_half_width_m);possible_rounds+=1
    for iteration in range(possible_rounds):
        if cancel_check():raise InterruptedError('用户取消了空间场生成。')
        n=settings.nodes_per_axis;x=np.linspace(snap.source_x_m-radius,snap.source_x_m+radius,n);y=np.linspace(snap.source_y_m-radius,snap.source_y_m+radius,n)
        x[n//2]=snap.source_x_m;y[n//2]=snap.source_y_m
        points=[dict(point_id=f'y{i}_x{j}',global_x_m=float(a),global_y_m=float(b),evaluation_height_m=0.) for i,b in enumerate(y) for j,a in enumerate(x)]
        def point_progress(done,total):
            fraction=(iteration+done/total)/possible_rounds
            progress(dict(stage=f'正在计算场值（第{iteration+1}/{possible_rounds}轮）',
                percent=8+int(68*fraction),phase='evaluate',completed=done,total=total,half_width_m=radius))
        rows=evaluate_points(snap,native.sachs_length_scale_m,points,point_progress,cancel_check)
        values=np.array([r['value']/1000 if r['status']=='valid' else np.nan for r in rows]).reshape(n,n)
        boundary=boundary_info(values,levels);history.append(dict(half_width_m=radius,points=n*n,boundary=boundary))
        progress(dict(stage='正在检查采样边界',percent=max(77,8+int(68*(iteration+1)/possible_rounds)),phase='boundary'))
        # Unknown TNO-domain edges are not a reason to extrapolate or keep expanding.
        if not settings.automatic or not levels or not any(boundary['threshold_hits'].values()) or radius>=settings.max_half_width_m:break
        radius=min(radius*2,settings.max_half_width_m)
    body=dict(kind='partial_display_only',binding=binding,x_m=x.tolist(),y_m=y.tolist(),
        values_kpa=[[float(v) if np.isfinite(v) else None for v in row] for row in values],
        thresholds_kpa=levels,boundary=boundary,history=history,quality='SCREENING_ONLY',**store.geometry(native))
    if store.identity(task,context,settings)[0]!=binding:raise ValueError('采样期间原任务已改变，未保存。')
    if cancel_check():raise InterruptedError('用户取消了空间场生成。')
    progress(dict(stage='正在保存场数据',percent=82,phase='save'))
    store.root.mkdir(exist_ok=True);path=store.root/(sha(raw(['partial_v1',binding]))+'.json')
    # Single result worker; exclusive write preserves existing derived resources.
    try:put(path,dict(body=body,sha256=sha(raw(body))))
    except FileExistsError:pass
    progress(dict(stage='正在回读核验场数据',percent=86,phase='verify'))
    return load_field(store,task,context,settings)
