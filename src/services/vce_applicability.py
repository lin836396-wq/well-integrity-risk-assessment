"""Explicit desktop extension for incomplete TNO consequences.

The strict frozen VceResult and D09 publication remain unchanged. Unknown
damage radii are not native successes and cannot be admitted to M5.
"""
import math
from modules.module4_fire_explosion.contracts import OverpressureDamageThresholds,VceInputSnapshot
from modules.module4_fire_explosion.tno import load_formal_tno_dataset,rbar_from_dpbar,dpbar_from_rbar
from modules.module4_fire_explosion.errors import Module4CalculationError
from modules.module4_fire_explosion.vce import COMBUSTION_ENERGY_DENSITY_J_M3

VERSION='desktop_vce_partial_v1'
FIELDS=(('minor_injury_kpa','轻伤'),('severe_injury_kpa','重伤'),('fatality_kpa','死亡'))
LIMITATION='仅表示当前曲线可完成阈值计算；工程强度仍需依据障碍物、空间约束和点火条件确认。此参考不保证监测点距离位于曲线有效范围内。'

def threshold_reference(pressure,thresholds=None):
    if isinstance(pressure,bool) or not isinstance(pressure,(float,int)) or not math.isfinite(pressure) or pressure<=0:
        raise ValueError('基础数据管理 → 气象与风况 → 环境绝对压力：必须为大于零的有限数值（Pa）。')
    thresholds=OverpressureDamageThresholds.model_validate(thresholds or {})
    dataset=load_formal_tno_dataset();levels=[]
    for level in range(1,11):
        rows=[]
        for key,title in FIELDS:
            value=getattr(thresholds,key)
            try:
                radius=rbar_from_dpbar(dataset,level,value*1000/pressure)
                rows.append(dict(field=key,name=title,threshold_kpa=value,status='valid',rbar=radius,reason='可求解'))
            except Module4CalculationError as exc:
                if exc.code!='tno_query_out_of_range' or exc.field!='dpbar':raise
                rows.append(dict(field=key,name=title,threshold_kpa=value,status='unknown',rbar=None,
                    reason='无法由当前有效曲线确定：阈值超出正式曲线适用范围，不外推。'))
        levels.append(dict(r0=level,thresholds=rows,all_valid=all(x['status']=='valid' for x in rows)))
    candidates=[r['r0'] for r in levels if r['all_valid']]
    return dict(dataset=dataset.version,pressure_pa=pressure,levels=levels,candidates=candidates,
                minimum=min(candidates) if candidates else None,limitation=LIMITATION)

def reference_text(reference,current):
    if type(current) is not int or not 1<=current<=10:raise ValueError('火灾爆炸后果 → 爆炸强度：须为1～10的整数。')
    selected=reference['levels'][current-1]
    rows='；'.join(f'{r["name"]} {r["threshold_kpa"]:g} kPa：'+('可求解' if r['status']=='valid' else '无法由当前有效曲线确定') for r in selected['thresholds'])
    levels='；'.join(f'{r["r0"]}级 '+('/'.join('可求' if x['status']=='valid' else '不可求' for x in r['thresholds'])) for r in reference['levels'])
    candidates='、'.join(map(str,reference['candidates'])) or '无'
    return (f'伤害阈值计算适用等级参考（正式曲线 {reference["dataset"]}）\n当前{current}级：{rows}\n'
            f'逐级结果（轻伤/重伤/死亡）：{levels}\n覆盖全部所选阈值的候选等级：{candidates}；最低候选等级：{reference["minimum"] or "无"}。\n'+LIMITATION)

def evaluate_points(snapshot,scale,points,progress_callback=None,cancel_check=None):
    """Same D09 planar distance, unit conversion and strict TNO query rules."""
    dataset=load_formal_tno_dataset();rows=[];total=len(points);stride=max(1,total//100)
    for index,p in enumerate(points,1):
        if cancel_check is not None and cancel_check():raise InterruptedError('用户取消了空间场生成。')
        x,y,z=p['global_x_m'],p['global_y_m'],p['evaluation_height_m']
        row=dict(p,unit='Pa',value=None,status='unknown',reason='')
        distance=math.hypot(x-snapshot.source_x_m,y-snapshot.source_y_m)
        row['distance_m']=distance
        if snapshot.source_z_m!=0 or z!=0:row['reason']='当前仅支持源和评价点均为0 m的地面评价。'
        elif not math.isfinite(distance) or distance<=0:row['reason']='爆炸中心奇点，保持未知。'
        else:
            try:row.update(value=dpbar_from_rbar(dataset,snapshot.r0,distance/scale)*snapshot.ambient_pressure_pa_a,status='valid')
            except Module4CalculationError as exc:
                if exc.code!='tno_query_out_of_range':raise
                row['reason']='评价距离超出正式TNO曲线有效范围，不外推。'
        rows.append(row)
        if progress_callback is not None and (index==total or index%stride==0):progress_callback(index,total)
    return rows

def partial_consequence(snapshot,points=()):
    snapshot=VceInputSnapshot.model_validate(snapshot)
    if snapshot.vs_method!='direct_input':raise ValueError('部分结果扩展要求可追溯的已知可燃体积。')
    reference=threshold_reference(snapshot.ambient_pressure_pa_a,snapshot.overpressure_thresholds.model_dump())
    energy=snapshot.direct_vs_m3*COMBUSTION_ENERGY_DENSITY_J_M3
    scale=(energy/snapshot.ambient_pressure_pa_a)**(1/3)
    rows=[dict(row,radius_m=None if row['rbar'] is None else scale*row['rbar']) for row in reference['levels'][snapshot.r0-1]['thresholds']]
    curve=next(c for c in load_formal_tno_dataset().curves if c.r0==snapshot.r0)
    return dict(extension_version=VERSION,execution_status='partial',input_snapshot=snapshot.model_dump(mode='json'),
        flammable_volume_m3=snapshot.direct_vs_m3,explosion_energy_j=energy,sachs_length_scale_m=scale,
        tno_dataset_version=reference['dataset'],thresholds=rows,reference=reference,
        valid_distance_m=[curve.points[0].rbar*scale,curve.points[-1].rbar*scale],
        evaluation_points=evaluate_points(snapshot,scale,points),downstream_admissible=False)

def validate_partial(document):
    if document.get('extension_version')!=VERSION or document.get('execution_status')!='partial':
        raise ValueError('部分VCE结果版本或状态无效。')
    expected=partial_consequence(document['input_snapshot'],document['evaluation_points'])
    if expected!=document:raise ValueError('部分VCE结果与原输入、正式曲线或评价点不一致。')
    if all(r['status']=='valid' for r in document['thresholds']):raise ValueError('完整阈值结果不得误登记为部分结果。')
    return document
