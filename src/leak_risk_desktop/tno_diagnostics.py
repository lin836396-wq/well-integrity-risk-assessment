"""Desktop diagnostics using the formal curve and existing Sachs definition."""
import math
from .trial_service import loads
from modules.module4_fire_explosion.tno import load_formal_tno_dataset
from modules.module4_fire_explosion.vce import COMBUSTION_ENERGY_DENSITY_J_M3

def axis_intervals(center,offset,inner,outer):
    """Closed annulus intersections with one fixed coordinate; no extrapolation."""
    distance=abs(offset)
    if distance>outer:return []
    high=math.sqrt(max(0.,(outer-distance)*(outer+distance)))
    if distance>=inner:return [(center-high,center+high)]
    low=math.sqrt(max(0.,(inner-distance)*(inner+distance)))
    return [(center-high,center-low),(center+low,center+high)]

def _interval_text(values):
    return '；'.join(f'[{a:.9g}, {b:.9g}] m' for a,b in values) if values else '无有效区间'

def point_notice(snapshot,rows,scale):
    dataset=load_formal_tno_dataset();curve=next(c for c in dataset.curves if c.r0==int(snapshot['r0']))
    lo,hi=curve.points[0].rbar,curve.points[-1].rbar
    inner,outer=lo*scale,hi*scale
    cx,cy=snapshot['source_x_m'],snapshot['source_y_m']
    issues=[]
    for row in rows:
        x,y,z=row['final_xyz_m'];distance=math.hypot(x-cx,y-cy);rbar=distance/scale
        if z!=0:continue  # height has a separate, existing applicability message
        if math.isfinite(rbar) and rbar>0 and lo<=rbar<=hi:continue
        issues.append(f'地面效应评价点 → {row["name"]}：X={x:.9g} m，Y={y:.9g} m；距爆炸中心 {distance:.9g} m，'
            f'无量纲距离 R̄={rbar:.9g}，允许 [{lo:.9g}, {hi:.9g}]。该点保持未知，不外推。\n'
            f'固定 Y={y:.9g} m 时，X允许：{_interval_text(axis_intervals(cx,y-cy,inner,outer))}；'
            f'固定 X={x:.9g} m 时，Y允许：{_interval_text(axis_intervals(cy,x-cx,inner,outer))}。')
    if not issues:return ''
    return (f'TNO评价范围（爆炸强度{snapshot["r0"]}，正式曲线 {dataset.version}）：爆炸中心 X={cx:.9g} m，Y={cy:.9g} m；'
        f'Sachs长度={scale:.9g} m，有效地面距离 [{inner:.9g}, {outer:.9g}] m（含端点）。\n'
        f'X外包范围 [{cx-outer:.9g}, {cx+outer:.9g}] m；Y外包范围 [{cy-outer:.9g}, {cy+outer:.9g}] m。'
        '实际有效区域为圆环，外包矩形内并非任意X/Y组合都有效；范围数值为显示舍入，判据仍使用完整精度。\n'+'\n'.join(issues))

def input_point_notice(snapshot,rows):
    if snapshot.get('vs_method')!='direct_input':return ''
    volume=snapshot.get('direct_vs_m3');pressure=snapshot.get('ambient_pressure_pa_a')
    if not volume or not pressure or volume<=0 or pressure<=0:return ''
    scale=(volume*COMBUSTION_ENERGY_DENSITY_J_M3/pressure)**(1./3.)
    return point_notice(snapshot,rows,scale)

def saved_result_notice(runs,task):
    request,_=runs.read(task)
    identity=request.get('kind'),request.get('model')
    if identity not in (('m4','vce'),('link','steady_vce')):return ''
    doc=loads((runs.root/task/'result.json').read_text(encoding='utf-8'))
    result=doc.get('downstream_vce_result',doc);result=result.get('payload',result)
    return point_notice(result,request.get('metadata',{}).get('evaluation_points',[]),result['sachs_length_scale_m'])

def failure_notice(error,request):
    if getattr(error,'code',None)!='tno_query_out_of_range':return None
    # Inverse threshold lookup is not a receptor-coordinate failure. Do not
    # wrongly instruct users to move points when the pressure threshold failed.
    if getattr(error,'field',None)=='dpbar':
        inputs=request['inputs'];options=request.get('options') or {}
        linked=request.get('kind')=='link'
        pressure=inputs['snapshot']['ambient_pressure_pa'] if linked else inputs['ambient_pressure_pa_a']
        r0=options['r0'] if linked else inputs['r0']
        curve=next(c for c in load_formal_tno_dataset().curves if c.r0==r0)
        from modules.module4_fire_explosion.contracts import OverpressureDamageThresholds
        thresholds=OverpressureDamageThresholds.model_validate((options if linked else inputs).get('overpressure_thresholds',{}))
        low,high=curve.points[-1].dpbar,curve.points[0].dpbar
        bad=[]
        for title,key in [('轻伤','minor_injury_kpa'),('重伤','severe_injury_kpa'),('死亡','fatality_kpa')]:
            value=getattr(thresholds,key);normalized=value*1000/pressure
            if not low<=normalized<=high:bad.append(f'{title}阈值 {value:g} kPa（无量纲超压 {normalized:.9g}）')
        return ('火灾爆炸后果 → 超压阈值：'+ '、'.join(bad)+
            f'超出当前正式TNO曲线范围 [{low:.9g}, {high:.9g}]，对应 [{low*pressure/1000:.9g}, {high*pressure/1000:.9g}] kPa。'
            '这是阈值求交不适用，移动评价点不能解决；请核对爆炸强度、环境压力和原有阈值设置，不进行外推。')
    if request.get('model')=='vce':
        return input_point_notice(request['inputs'],request.get('metadata',{}).get('evaluation_points',[])) or None
    return None
