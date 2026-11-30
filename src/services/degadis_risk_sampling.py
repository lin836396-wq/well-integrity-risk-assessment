"""H2S point publication from saved ordinary DEGADIS profiles; no solver calls.

This is a steady screening exposure, not an invented time series. Unsolved
source/upwind/tail positions retain the native reconstruction's unknown status.
"""
import hashlib
import json
import math

from modules.module3_dispersion.degadis.project_field import _profile_from_project_payload
from modules.module3_dispersion.degadis.reconstruction import global_to_downwind_crosswind,reconstruct_point
from modules.module3_dispersion.degadis.component_conversion import component_definitions,VALID_NUMERIC_STATES
from modules.module3_dispersion.degadis.properties import SPECIES
from modules.module5_risk.contracts import ConsequenceDataset,ConsequenceValue
from modules.module5_risk.local_frame import same_frame

MODEL='degadis_diagnostic_v0.1.2'
SCHEMA='degadis_ordinary_h2s_publication_v1'
METHOD='degadis_saved_profile_h2s_point_query_v2'


def prepare_degadis_h2s(runs,task,grid,*,progress=None,cancel=None):
    request,state=runs.read(task)
    if (request.get('kind'),request.get('model'),state.get('status'))!=('m3',MODEL,'succeeded'):
        raise ValueError('重气H₂S风险需要已通过完整性校验的普通重气结果。')
    from leak_risk_desktop.trial_service import raw,loads
    folder=runs.root/task
    payload=loads((folder/'result.json').read_text(encoding='utf-8'))['payload']
    field=loads((folder/'degadis_field.json').read_text(encoding='utf-8'))
    source=request['inputs'];execution=payload['execution']
    # The existing M2 adapter derives the scalar speed from the saved XY vector;
    # its last binary digit can differ from the table's decimal representative.
    expected=dict(source)
    expected['wind_speed_at_reference_height_m_s']=math.hypot(source['wind_x_m_s'],source['wind_y_m_s'])
    if (not math.isclose(expected['wind_speed_at_reference_height_m_s'],source['wind_speed_at_reference_height_m_s'],rel_tol=1e-12)
            or source.get('diagnostic_only',True) or payload['project_input']!=expected
            or field['task_id']!=task or field['source_run_id']!=execution['run_id']
            or execution['execution_status']!='succeeded'):
        raise ValueError('重气H₂S风险来源、输入快照或执行状态不一致；诊断算例不能进入风险。')
    if 'profile_alpha' not in field:
        raise ValueError('旧重气结果缺少可迁移的剖面参数，请重新计算该重气后果；风玫瑰新工况会自动保存此参数。')
    crs=json.dumps(source['coordinate_system'],ensure_ascii=False,sort_keys=True,separators=(',',':'))
    if not same_frame(crs,grid.crs_definition):raise ValueError('重气结果与风险网格的实际坐标基准不一致。')
    components=source['components']
    fractions={c['component_id']:c['mole_fraction'] for c in components}
    if len(fractions)!=len(components) or fractions.get('H2S',0)<=0:
        raise ValueError('保存的重气输入须含唯一且非零的H₂S组分。')
    definitions=component_definitions(fractions,{k:SPECIES[k].molecular_weight_kg_mol for k in fractions})
    mass_fraction=next(c.mass_fraction for c in definitions if c.species_id=='H2S')
    profile=_profile_from_project_payload(payload,alpha=float(field['profile_alpha']))
    from .degadis_source_domain import load_source_history
    source_history = load_source_history(folder, execution)
    records=[]
    for i,p in enumerate(grid.points):
        if cancel and cancel():raise InterruptedError('重气H₂S位置取值已取消，可继续使用已保存扩散工况。')
        value=None;status='unknown';native_state='outside_degadis_domain'
        ln_value = None
        if (source['domain_x_min_m']<=p.global_x_m<=source['domain_x_max_m']
                and source['domain_y_min_m']<=p.global_y_m<=source['domain_y_max_m']):
            x,y=global_to_downwind_crosswind(p.global_x_m,p.global_y_m,
                source_x_m=source['source_x_m'],source_y_m=source['source_y_m'],
                wind_speed_x_m_s=source['wind_x_m_s'],wind_speed_y_m_s=source['wind_y_m_s'])
            point=reconstruct_point(profile,x,y,p.evaluation_height_m)
            native_state=point.status
            total=point.concentration_kg_m3
            if (point.status in ('no_downwind', 'unsolved_gap') and source_history is not None
                    and source_history.proves_absence(x, y, p.evaluation_height_m)):
                value, status, native_state = 0.0, 'exact_zero', 'outside_native_source_history'
            elif point.ln_concentration_kg_m3 is not None and mass_fraction > 0:
                ln_value = point.ln_concentration_kg_m3 + math.log(mass_fraction)
                value, status, native_state = 0.0, 'natural_underflow', 'degadis_profile_numerical_underflow'
            elif point.status in VALID_NUMERIC_STATES and math.isfinite(total) and total>=0:
                value=total*mass_fraction
                if total>0 and value==0:
                    if mass_fraction > 0:
                        ln_value = math.log(total) + math.log(mass_fraction)
                        status, native_state = 'natural_underflow', 'component_numerical_underflow'
                    else:
                        value, status, native_state = None, 'unknown', 'component_numerical_underflow'
                else:status='valid' if value>0 else 'exact_zero'
        records.append(ConsequenceValue(point_id=p.point_id,value=value,value_status=status,
                                        source_state=native_state,ln_value=ln_value))
        if progress and (i%256==0 or i+1==len(grid.points)):progress(i+1,len(grid.points))
    input_hash=hashlib.sha256(raw(source)).hexdigest()
    artifact_hash=hashlib.sha256(raw(dict(result_sha256=state['files']['result.json'],
        field_sha256=state['files']['degadis_field.json'],grid=grid.model_dump(mode='json'),
        values=[v.model_dump(mode='json') for v in records],method=METHOD))).hexdigest()
    dataset=ConsequenceDataset(consequence_type='toxic_dispersion',result_dataset_id=task+':h2s:'+artifact_hash[:16],
        producer_module='module3',source_scenario_id=source['source_scenario_id'],source_run_id=execution['run_id'],
        source_schema_version=SCHEMA,model_version=MODEL,implementation_revision=METHOD,input_sha256=input_hash,
        artifact_sha256=artifact_hash,source_record_id=task,result_basis='concentration',result_layer='raw_numeric',
        time_mode='steady',species_id='H2S',quantity='mass_concentration',unit='kg/m³',
        physical_definition='H2S_mass_concentration_at_receptor',pressure_basis=None,pressure_phase=None,
        pressure_statistic=None,pressure_orientation=None,grid=grid,values=tuple(records),execution_status='succeeded',
        quality_status='SCREENING_ONLY',synthetic=False,source_warning_codes=('steady_degadis_screening',),
        effect_config_id=None,exposure_config_id=None)
    audit=dict(method=METHOD,source_task=task,source_dataset_id=dataset.result_dataset_id,source_run_id=dataset.source_run_id,
        source_input_sha256=input_hash,source_artifact_sha256=artifact_hash,
        grid_sha256=hashlib.sha256(grid.model_dump_json().encode()).hexdigest(),
        evaluation_heights_m=sorted({p.evaluation_height_m for p in grid.points}),
        source_height_m=0.,saved_plane_height_m=source['evaluation_height_m'],
        ground_reference='与重气保存坐标相同地面基准',h2s_mole_fraction=fractions['H2S'],
        h2s_mass_fraction=mass_fraction,concentration_unit='kg/m³',to_mg_m3_factor=1e6,
        release_duration_s=source['release_duration_s'],time_mode='steady',
        exposure_basis='稳态剖面；暴露时间取用户值与保存释放持续时间较小值，不超过1800 s；非逐时时间序列',
        unknown_positions=sum(v.value is None for v in records),queried_positions=len(records),reused_positions=0)
    if source_history is not None:
        audit['source_history_sha256'] = source_history.sha256
    return dataset,audit
