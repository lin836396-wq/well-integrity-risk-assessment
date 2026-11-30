"""Read-only native result adapters. Never call a consequence or risk solver."""
from __future__ import annotations
import hashlib
import json
import math
from dataclasses import fields, is_dataclass
from typing import Any
import numpy as np
from .contracts import (DisplayError, DisplayTrace, DisplayView, SourceFingerprint,
                        Threshold, Sample, TimeSample, TableRow, Marker, M4DistanceReference)

UNITS = {'kg/m³': 'kg_m3', 'mg/m³': 'mg_m3', 'ppmv': 'ppmv'}
M4_DISTANCE_SEMANTICS = {
    'jet_fire':'喷射火：以泄漏点为参考的影响距离；地面径向发布仅适用于已批准的垂直喷射火',
    'fireball':'火球：从源位置对应的地面投影中心到受体的水平距离；不是至抬升火球中心的斜距',
    'vce':'VCE：从爆炸源中心到受体的地面径向距离；正相峰值侧向表超压',
}

def fail(code: str, field: str, message: str) -> None:
    raise DisplayError(code, field, message)

def plain(value: Any) -> Any:
    """Stable fingerprint representation; NaN is explicit, not JSON numeric data."""
    if isinstance(value,np.ndarray): return plain(value.tolist())
    if isinstance(value,np.generic): return plain(value.item())
    if is_dataclass(value): return {f.name:plain(getattr(value,f.name)) for f in fields(value)}
    if hasattr(value,'model_dump'): return plain(value.model_dump(mode='json'))
    if isinstance(value,dict): return {k:plain(v) for k,v in value.items()}
    if isinstance(value,(tuple,list)): return [plain(v) for v in value]
    if isinstance(value,float) and not math.isfinite(value): return {'nonfinite':str(value)}
    return value

def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(plain(value),sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8')).hexdigest()

def fingerprint(role: str, value: Any) -> SourceFingerprint:
    return SourceFingerprint(role=role,locator='native_object:'+type(value).__name__,sha256_value=digest(value))

def coordinate_text(coordinate: Any) -> str:
    return json.dumps(coordinate.model_dump(mode='json'),sort_keys=True,ensure_ascii=False,separators=(',',':'))

def checked_thresholds(thresholds, metric, unit):
    checked=tuple(Threshold.model_validate(t.model_dump() if isinstance(t,Threshold) else t) for t in thresholds)
    if any(t.metric!=metric or t.unit!=unit for t in checked):fail('threshold_mismatch','thresholds','Quantity and unit must match; no mass/volume substitution')
    return checked

def _unit(unit):
    if type(unit) is not str or unit not in UNITS:fail('unit_unsupported','unit','Use kg/m³, mg/m³ or ppmv')
    return UNITS[unit]

def _sample(pid,x,y,z,value,status):
    if value is not None:
        if isinstance(value,(bool,str)) or not isinstance(value,(int,float,np.number)):
            fail('invalid_value',pid,'Numeric values cannot be coerced')
        if not math.isfinite(float(value)) or value<0:fail('invalid_value',pid,'Known values must be finite/nonnegative')
        value=float(value)
    return Sample(point_id=pid,x_m=float(x),y_m=float(y),z_m=float(z),value=value,status=status)

def adapt_steady_h2s(result, snapshot, *, input_bytes: bytes, unit='mg/m³', thresholds=()) -> DisplayView:
    from modules.module5_risk.adapters import adapt_steady_m3
    key=_unit(unit)
    d=adapt_steady_m3(result,snapshot,result_dataset_id=result.run_id,source_record_id=snapshot.snapshot_id,input_bytes=input_bytes)
    values=getattr(result,'component_concentration_'+key)
    if values.shape!=(len(result.component_ids),*result.x_global_m.shape):fail('shape_mismatch','components','Unexpected concentration shape')
    values=values[result.component_ids.index('H2S')]
    samples=tuple(_sample(p.point_id,p.global_x_m,p.global_y_m,p.evaluation_height_m,
        None if r.value is None else values.flat[i],r.source_state) for i,(p,r) in enumerate(zip(d.grid.points,d.values)))
    trace=DisplayTrace(scenario_ids=(result.scenario_id,),run_id=result.run_id,model_version=result.model_version,
        input_version=result.input_schema_version,source_version=snapshot.snapshot_id,crs_definition=d.grid.crs_definition,
        quality_status='SCREENING_ONLY',origin='model_result_not_engineering_approval',warnings=d.source_warning_codes,
        fingerprints=(fingerprint('result',result),SourceFingerprint(role='input',locator=snapshot.snapshot_id,sha256_value=hashlib.sha256(input_bytes).hexdigest())))
    ts=checked_thresholds(thresholds,'H2S_concentration',unit)
    return DisplayView(display_id='D31',title='H₂S指定高度浓度',capability='available' if ts else 'partial',
        reasons=() if ts else ('未提供有来源的浓度/暴露阈值，不生成伤害分区或警戒范围',),trace=trace,
        metric='H2S_concentration',unit=unit,height_m=snapshot.eval_height_m,time_s=None,samples=samples,thresholds=ts,
        markers=(Marker(marker_id='release-source',label='泄漏源',kind='well',x_m=snapshot.source_x_m,y_m=snapshot.source_y_m,
                        crs_definition=d.grid.crs_definition,source_record=snapshot.snapshot_id),))

def _dynamic_context(collection,snapshot):
    from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot, derive_output_times
    from modules.module3_dispersion.gaussian_transient_plume.dynamic_results import DynamicRunCollection
    if type(snapshot) is not GaussianTransientPlumeInputSnapshot or type(collection) is not DynamicRunCollection:
        fail('contract_mismatch','dynamic','Current transient plume snapshot/collection required; not historical puff')
    s=GaussianTransientPlumeInputSnapshot.model_validate(snapshot.model_dump())
    a=collection.summary
    if (a.snapshot_id,a.model_version,a.input_schema_version)!=(s.snapshot_id,s.model_version,s.input_schema_version):
        fail('traceability_mismatch','summary','Snapshot/schema/model mismatch')
    if a.resource_budget_status!='pass':fail('upstream_incomplete','resource_budget_status','Only completed controlled collections are displayable')
    if (len(collection.frames),len(collection.receptor_time_series))!=(a.frame_count,a.receptor_record_count):
        fail('upstream_incomplete','summary','Missing result records')
    expected={(t,i,h) for t in derive_output_times(s) for i,h in enumerate(s.eval_heights_m)}
    actual=[(f.output_time_s,f.evaluation_height_index,f.evaluation_height_m) for f in collection.frames]
    if len(actual)!=len(expected) or set(actual)!=expected:
        fail('time_axis_mismatch','frames','Frames must match registered output times and heights exactly')
    trace=DisplayTrace(scenario_ids=(s.scenario_id,),run_id='snapshot-bound:'+s.snapshot_id,model_version=s.model_version,
        input_version=s.input_schema_version,source_version=s.snapshot_id,crs_definition=coordinate_text(s.coordinate_system),
        quality_status='limited_internal_validation',origin='native_controlled_collection_no_separate_run_id',
        warnings=a.warning_codes,fingerprints=(fingerprint('input',s),fingerprint('collection',collection)))
    return s,trace

def _component_values(converted, species, unit):
    key=_unit(unit)
    items=[c for c in converted.components if c.component_id==species]
    if len(items)!=1:fail('species_missing','components',f'Exactly one {species} required')
    a=np.asarray(getattr(items[0].concentration,key))
    if a.dtype.kind not in 'fiu':fail('invalid_value','components','Numeric concentration required')
    return a

def _dynamic_value(value,status):
    state=getattr(status,'value',status)
    if state=='not_computable':
        if not math.isnan(float(value)):fail('mask_mismatch','value','Not-computable must retain NaN')
        return None
    if state not in ('computed','exact_zero','natural_underflow'):fail('upstream_failed','value_status','Invalid/failed point cannot be displayed as success')
    if not math.isfinite(float(value)) or value<0 or (state!='computed' and value!=0):fail('invalid_value','value','State/value mismatch')
    return float(value)

def adapt_dynamic_h2s(collection, snapshot, *, time_s, height_m, unit='mg/m³', thresholds=()) -> DisplayView:
    s,trace=_dynamic_context(collection,snapshot)
    # Selection is exact. No nearest-time/nearest-height fallback.
    if type(time_s) not in (float,int) or type(height_m) not in (float,int) or not math.isfinite(time_s+height_m):fail('input_error','selection','Finite exact time/height required')
    frames=[f for f in collection.frames if f.output_time_s==time_s and f.evaluation_height_m==height_m]
    if len(frames)!=1:fail('missing_frame','selection','Exactly one requested frame required; no interpolation')
    f=frames[0];a=_component_values(f.concentrations,'H2S',unit);v=f.field
    if v.model_version!=s.model_version or v.envelope.query_time_s!=time_s or v.evaluation_height_m!=height_m:
        fail('traceability_mismatch','field','Frame metadata mismatch')
    from common.grid import deterministic_grid_axis
    x,y=np.meshgrid(deterministic_grid_axis(s.domain_x_min_m,s.domain_x_max_m,s.grid_dx_m).to_float64(),
                    deterministic_grid_axis(s.domain_y_min_m,s.domain_y_max_m,s.grid_dy_m).to_float64())
    if not np.array_equal(x,v.global_x_m) or not np.array_equal(y,v.global_y_m) or a.shape!=x.shape or v.value_status.shape!=x.shape or v.propagation_state.shape!=x.shape:
        fail('shape_mismatch','grid','Snapshot coordinates/field shape mismatch')
    rows=tuple(_sample(f'y{i}_x{j}',x[i,j],y[i,j],height_m,_dynamic_value(a[i,j],v.value_status[i,j]),v.propagation_state[i,j].value+':'+v.value_status[i,j].value) for i,j in np.ndindex(a.shape))
    return DisplayView(display_id='D31',title='动态H₂S指定时刻与高度浓度',capability='available' if thresholds else 'partial',reasons=('未计算纵向弥散；原始网格，不作显示平滑',)+(() if thresholds else ('未提供已确认伤害阈值，不生成伤害分区',)),trace=trace,
        metric='H2S_concentration',unit=unit,height_m=height_m,time_s=time_s,samples=rows,thresholds=checked_thresholds(thresholds,'H2S_concentration',unit))

def adapt_receptor_series(collection,snapshot,*,receptor_id,unit='mg/m³',thresholds=()) -> DisplayView:
    s,trace=_dynamic_context(collection,snapshot)
    receptors=[r for r in s.fixed_receptors if r.receptor_id==receptor_id]
    if len(receptors)!=1:fail('missing_receptor','receptor_id','Exact registered receptor required')
    receptor=receptors[0];rows=[r for r in collection.receptor_time_series if r.receptor_id==receptor_id]
    times=tuple(sorted({f.output_time_s for f in collection.frames}))
    if tuple(r.output_time_s for r in rows)!=times:fail('time_axis_mismatch','series','Missing/duplicate/unordered receptor times')
    series=[]
    for r in rows:
        p=r.point
        if (p.global_x_m,p.global_y_m,p.evaluation_height_m,p.query_time_s,p.model_version)!=(receptor.global_x_m,receptor.global_y_m,receptor.evaluation_height_m,r.output_time_s,s.model_version):
            fail('coordinate_mismatch','receptor','Record differs from exact registered receptor')
        a=_component_values(r.concentrations,'H2S',unit)
        if a.shape!=():fail('shape_mismatch','receptor','Scalar concentration expected')
        series.append(TimeSample(time_s=r.output_time_s,value=_dynamic_value(float(a),p.value_status),status=p.propagation_state.value+':'+p.value_status.value))
    return DisplayView(display_id='D32',title='固定受体H₂S浓度时间序列',capability='available' if thresholds else 'partial',reasons=('首次到达仅为采样阈值首次命中，不能证明采样间无遗漏峰值',)+(() if thresholds else ('缺少阈值，不能计算首次阈值到达',)),trace=trace,
        metric='H2S_concentration',unit=unit,height_m=receptor.evaluation_height_m,time_s=None,series=tuple(series),thresholds=checked_thresholds(thresholds,'H2S_concentration',unit),
        receptor_id=receptor_id,receptor_xyz_m=(receptor.global_x_m,receptor.global_y_m,receptor.evaluation_height_m))

def adapt_m4_publication(publication) -> DisplayView:
    from modules.module5_risk.publication_boundary import read_verified_publication
    p=read_verified_publication(publication);d=p.dataset;t=d.m4_publication_trace
    trace=DisplayTrace(scenario_ids=(d.source_scenario_id,),run_id=d.source_run_id,model_version=d.model_version,
        input_version=d.source_schema_version,source_version=t.publication_id,crs_definition=d.grid.crs_definition,
        quality_status=d.quality_status,origin=t.input_data_origin+' / '+t.result_origin,warnings=d.source_warning_codes,
        fingerprints=(fingerprint('publication',p),))
    heights={s.evaluation_height_m for s in d.grid.points}
    if len(heights)!=1:fail('height_mismatch','publication','Select a single plane; no flattening of multi-height values')
    samples=tuple(_sample(s.point_id,s.global_x_m,s.global_y_m,s.evaluation_height_m,v.value,v.value_status+':'+v.source_state) for s,v in zip(d.grid.points,d.values))
    inp=json.loads(p.input_snapshot_json);res=json.loads(p.upstream_result_json)
    thresholds=[];table=[]
    for name in ('minor_injury','severe_injury','fatality'):
        if d.consequence_type=='vce':
            value=inp['overpressure_thresholds'][name+'_kpa']*1000;distance=res[name+'_radius_m']
        else:
            value=inp['thermal_thresholds'][name+'_kw_m2']*1000
            distance=res[name+('_distance_from_leak_m' if d.consequence_type=='jet_fire' else '_horizontal_radius_m')]
        thresholds.append(Threshold(threshold_id=name,label=name,metric=d.consequence_type,unit=d.unit,value=value,
            basis='原M4输入阈值；'+d.physical_definition,kind='reference',exposure_time_s=None,approved=False))
        table.append(TableRow(label=name,value=distance,unit='m',meaning='原结果阈值距离；'+M4_DISTANCE_SEMANTICS[d.consequence_type]+'；不能反推连续效应'))
    return DisplayView(display_id='D4',title=d.consequence_type+'后果离散采样',capability='available',reasons=(t.model_domain,'仅覆盖发布的采样点；不是无限空间包络',d.physical_definition),trace=trace,
        metric=d.consequence_type,unit=d.unit,height_m=next(iter(heights)),time_s=None,samples=samples,thresholds=tuple(thresholds),table=tuple(table),
        markers=(Marker(marker_id='source',label='源点',kind='well',x_m=t.source_xyz_m[0],y_m=t.source_xyz_m[1],crs_definition=d.grid.crs_definition,source_record=t.publication_id),),
        m4_distance_reference=M4DistanceReference(consequence_type=d.consequence_type,source_xyz_m=t.source_xyz_m,
            distance_semantics=M4_DISTANCE_SEMANTICS[d.consequence_type],ground_radial_supported=True))

def adapt_m4_distances(snapshot,result,*,crs_definition: str,origin: str) -> DisplayView:
    """Radius-only fallback: an explicit 1-D schematic, never a 2-D field."""
    from modules.module4_fire_explosion.contracts import JetFireInputSnapshot,FireballInputSnapshot,VceInputSnapshot,JetFireResult,FireballResult,VceResult
    pairs={JetFireInputSnapshot:JetFireResult,FireballInputSnapshot:FireballResult,VceInputSnapshot:VceResult}
    if type(snapshot) not in pairs or type(result) is not pairs[type(snapshot)]:fail('contract_mismatch','m4','Only jet_fire/fireball/VCE matching input and result')
    s=type(snapshot).model_validate(snapshot.model_dump());r=type(result).model_validate(result.model_dump())
    if r.calculation_status!='success' or any(getattr(s,k)!=getattr(r,k) for k in ('scenario_id','model_version','source_x_m','source_y_m','source_z_m')):fail('traceability_mismatch','m4','Input/result identity or XYZ mismatch')
    jet=type(s) is JetFireInputSnapshot;blast=type(s) is VceInputSnapshot
    kind='jet_fire' if jet else 'vce' if blast else 'fireball'
    if jet and s.jet_direction!=r.jet_direction:fail('traceability_mismatch','jet_direction','Jet direction mismatch')
    table=[]
    for name in ('minor_injury','severe_injury','fatality'):
        key=name+('_distance_from_leak_m' if jet else '_radius_m' if blast else '_horizontal_radius_m')
        distance=getattr(r,key)
        if not math.isfinite(distance) or distance<0:fail('invalid_value',key,'Invalid threshold distance')
        amount=getattr(s.overpressure_thresholds,name+'_kpa') if blast else getattr(s.thermal_thresholds,name+'_kw_m2')
        table.append(TableRow(label=name,value=distance,unit='m',meaning=f'原阈值{amount:g} '+('kPa正相峰值侧向表压' if blast else 'kW/m²')+'；'+M4_DISTANCE_SEMANTICS[kind]+'；仅距离示意'))
    trace=DisplayTrace(scenario_ids=(s.scenario_id,),run_id='input-bound:'+s.scenario_id,model_version=s.model_version,
        input_version=s.input_schema_version,source_version='native_result_no_run_id',crs_definition=crs_definition,
        quality_status='not_engineering_approval',origin=origin,warnings=(),fingerprints=(fingerprint('input',s),fingerprint('result',r)))
    return DisplayView(display_id='D4',title='M4阈值距离示意',capability='partial',reasons=('只有阈值距离；不生成二维伤害场或圆形等值线',
        M4_DISTANCE_SEMANTICS[kind]),trace=trace,metric='threshold_distance',unit='m',height_m=None,time_s=None,table=tuple(table),
        m4_distance_reference=M4DistanceReference(consequence_type=kind,source_xyz_m=(s.source_x_m,s.source_y_m,s.source_z_m),
            distance_semantics=M4_DISTANCE_SEMANTICS[kind],ground_radial_supported=False))

def adapt_flammable_slice(link,snapshot,*,height_m) -> DisplayView:
    from services.module3_vce_adapter import M3VceLinkResult
    from contracts.m3_input import M3InputSnapshot
    if type(link) is not M3VceLinkResult or type(snapshot) is not M3InputSnapshot:fail('contract_mismatch','link','Frozen steady link and snapshot required')
    s=M3InputSnapshot.model_validate(snapshot.model_dump());a=link.summary
    if type(height_m) not in (int,float) or not math.isfinite(height_m) or height_m<0:fail('input_error','height_m','Nonnegative height required')
    if (a.source_snapshot_id,a.source_scenario_id,a.source_model_version)!=(s.snapshot_id,s.scenario_id,'gaussian_briggs_v1.1'):fail('traceability_mismatch','link','Link source identity differs')
    if a.flammability_status!='engineering_estimate' or a.boundary_completeness_status not in ('complete_at_sampled_boundaries','possibly_truncated'):
        fail('unsupported_semantics','link','Unregistered flammability/boundary semantics')
    trace=DisplayTrace(scenario_ids=(s.scenario_id,),run_id=a.source_run_id,model_version=a.source_model_version,input_version=s.input_schema_version,
        source_version=a.link_version,crs_definition=coordinate_text(s.coordinate_system),quality_status='engineering_estimate',origin='model_result_not_field_test',
        warnings=tuple(w.code for w in link.warnings),fingerprints=(fingerprint('link',link),fingerprint('input',s)))
    table=(TableRow(label='Vs',value=a.total_flammable_volume_m3,unit='m³',meaning='原三维区间积分体积，不由本切片反算'),
        TableRow(label='LFL_mix',value=a.lfl_vol_percent,unit='vol%',meaning=a.flammability_method+'; '+a.flammability_limit_source),
        TableRow(label='UFL_mix',value=a.ufl_vol_percent,unit='vol%',meaning='engineering_estimate；不是现场实测或ISO直接给定的混合UFL'))
    reasons=(a.boundary_completeness_status+': '+a.boundary_status_semantics,'切片为各单元中心Z区间成员关系，不是连续精确外包络；根边界点未知')
    if not link.cell_details:return DisplayView(display_id='D34',title='可燃云体积与边界状态',capability='partial',reasons=reasons+('缺少cell_details，无法生成平面可燃范围',),trace=trace,metric='flammable_slice_membership',unit='1',height_m=height_m,time_s=None,table=table)
    if len(link.cell_details)!=a.total_cell_count:fail('incomplete_cells','cell_details','Incomplete linked grid')
    from common.grid import deterministic_grid_axis
    xs=deterministic_grid_axis(s.domain_x_min_m,s.domain_x_max_m,s.grid_dx_m).to_float64();ys=deterministic_grid_axis(s.domain_y_min_m,s.domain_y_max_m,s.grid_dy_m).to_float64()
    if a.total_cell_count!=(len(xs)-1)*(len(ys)-1):fail('incomplete_cells','cell_details','Cell count differs from inherited grid')
    rows=[];seen=set()
    for c in link.cell_details:
        i,j=c.cell_i,c.cell_j
        if (i,j) in seen or not (0<=i<len(ys)-1 and 0<=j<len(xs)-1):fail('coordinate_mismatch','cell','Bad/duplicate cell index')
        seen.add((i,j))
        if (c.center_x_m,c.center_y_m)!=((xs[j]+xs[j+1])/2,(ys[i]+ys[i+1])/2):fail('coordinate_mismatch','cell','Cell center differs from inherited grid')
        if not math.isfinite(c.searched_upper_m) or c.searched_upper_m<0:fail('invalid_intervals','searched_upper_m','Invalid search coverage')
        if any(not math.isfinite(v) for interval in c.intervals for v in (interval.lower_m,interval.upper_m)) or any(z.lower_m<0 or z.upper_m<=z.lower_m for z in c.intervals):fail('invalid_intervals','cell','Malformed Z interval')
        unknown=c.searched_upper_m<=0 or height_m>=c.searched_upper_m or any(height_m in (v.lower_m,v.upper_m) for v in c.intervals)
        value=None if unknown else float(any(v.lower_m<height_m<v.upper_m for v in c.intervals))
        rows.append(_sample(f'cell-{i}-{j}',c.center_x_m,c.center_y_m,height_m,value,'unknown_or_root_boundary' if unknown else 'interval_slice'))
    return DisplayView(display_id='D34',title='可燃云单元中心高度切片',capability='partial',reasons=reasons,trace=trace,metric='flammable_slice_membership',unit='1',height_m=height_m,time_s=None,samples=tuple(rows),table=table)

def adapt_risk(result,request,*,kind='D5I',height_m=None,markers=()) -> DisplayView:
    from modules.module5_risk.phase2_contracts import RiskResultV13,RiskRequestV13
    if type(result) is not RiskResultV13 or type(request) is not RiskRequestV13:fail('contract_mismatch','risk','Explicit V1.3 result/request required; no silent legacy promotion')
    r=RiskResultV13.model_validate(result.model_dump());q=RiskRequestV13.model_validate(request.model_dump())
    if r.input_sha256!=q.sha256() or (r.project_id,r.calculation_run_id)!=(q.project_id,q.calculation_run_id):fail('traceability_mismatch','risk','Request fingerprint/identity mismatch')
    if kind not in ('D5I','D5S'):fail('display_unknown','kind','Use D5I or D5S')
    crs=q.risk_grid.crs_definition
    trace=DisplayTrace(scenario_ids=tuple(q.selected_scenario_ids),run_id=r.calculation_run_id,model_version=r.implementation_version,
        input_version=q.schema_version,source_version=r.schema_version,crs_definition=crs,
        quality_status=r.ir_quality_status if kind=='D5I' else r.societal_quality_status,
        origin='M5只读结果；开发数据/工程资料性质必须结合原请求核对；datasets='+','.join(d.result_dataset_id+':'+('synthetic' if d.synthetic else 'model_evaluation') for d in q.datasets),warnings=tuple(i.code for i in r.issues),fingerprints=(fingerprint('request',q),fingerprint('result',r)))
    reason=('社会风险仅筛查；不把软件结果等同工程风险批准',)
    if r.execution_status=='failed' or (r.execution_status=='blocked' and not r.individual_risk):
        return DisplayView(display_id=kind,title='风险结果不可展示',capability='unavailable',reasons=tuple(i.message for i in r.issues) or ('上游失败',),trace=trace,metric='risk',unit='1/a',height_m=None,time_s=None)
    if r.selection is None or tuple(r.selection.selected_scenario_ids)!=tuple(sorted(q.selected_scenario_ids)):
        fail('traceability_mismatch','selection','M5 selected scenarios must agree; never combine variants here')
    from modules.module5_risk.phase2_policy import digest as risk_digest
    from modules.module5_risk.publication_boundary import qualifies_formal_ir
    physical=dict(selection=r.selection.model_dump(mode='json'),
        ir=[dict(point=p.point.model_dump(mode='json'),risk_a_inv=p.risk_a_inv) for p in r.individual_risk],
        contributions=[p.model_dump(mode='json') for p in r.contributions],
        fatalities=[p.model_dump(mode='json') for p in r.scenario_fatalities],fn=[p.model_dump(mode='json') for p in r.fn_curve])
    if r.physical_result_sha256!=risk_digest(physical):fail('artifact_integrity_error','risk','Physical result fingerprint mismatch')
    if r.ir_quality_status=='FORMAL' and not qualifies_formal_ir(q,r.selection):fail('quality_upgrade','risk','Unqualified source cannot be displayed as FORMAL')
    if kind=='D5S':
        controls=()
        if q.criteria is not None and r.screening_comparison is not None:
            if r.screening_comparison.criteria_sha256!=q.criteria.sha256():fail('criteria_mismatch','criteria','Criterion fingerprint differs')
            sources={s.record_id:s for s in q.sources}
            if q.criteria.approval_status=='approved' and sources[q.criteria.source_record_id].approval_status=='approved':controls=tuple((p.n,p.lower_a_inv,p.upper_a_inv) for p in q.criteria.fn_control_points)
            reason+=('F–N判据指纹='+q.criteria.sha256()+'；来源记录='+q.criteria.source_record_id+'；仅使用原请求登记判据',)
        valid=r.execution_status=='succeeded' and r.societal_quality_status=='SCREENING_ONLY'
        points=tuple((p.n_threshold,p.exceedance_frequency_a_inv) for p in r.fn_curve) if valid else ()
        return DisplayView(display_id='D5S',title='F–N社会风险筛查曲线',capability='available' if points else 'unavailable',reasons=reason if points else reason+('上游未提供完整有效F–N累计数据',),trace=trace,metric='cumulative_frequency_F(N>=n)',unit='1/a',height_m=None,time_s=None,fn_points=points,fn_controls=controls)
    if type(height_m) not in (int,float) or not math.isfinite(height_m) or height_m<0:fail('height_required','height_m','Select an exact registered risk height')
    original={p.point_id:p for p in q.risk_grid.points};rows=[]
    if len(r.individual_risk)!=len(original) or {p.point.point_id for p in r.individual_risk}!=set(original):fail('incomplete_risk_points','individual_risk','Missing/duplicate risk points')
    for v in r.individual_risk:
        if v.point!=original[v.point.point_id]:fail('coordinate_mismatch','risk_point','M5 result coordinates differ from request')
        if v.point.evaluation_height_m==height_m:
            rows.append(_sample(v.point.point_id,v.point.global_x_m,v.point.global_y_m,height_m,v.risk_a_inv,v.quality_status+':'+v.judgement_status))
    if not rows:fail('height_missing','height_m','No result at requested height')
    return DisplayView(display_id='D5I',title='个人风险指定高度采样',capability='available' if r.execution_status=='succeeded' else 'partial',reasons=reason+('不填未知值；目标仅定位展示，不推断受影响',),trace=trace,metric='individual_risk',unit='1/a',height_m=height_m,time_s=None,samples=tuple(rows),markers=tuple(markers))
