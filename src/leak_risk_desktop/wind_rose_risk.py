"""Wind-direction/speed joint-probability risk orchestration.

The selected M3 scene remains immutable.  Each positive-probability row only
replaces wind direction/speed and reuses the scene stability.  M5 receives the
joint probability exactly once as ``weather_probability`` and a neutral
``wind_probability=1``.
"""
from copy import deepcopy
from pathlib import Path
from typing import Literal
import hashlib,json,math,re

from pydantic import BaseModel,ConfigDict,Field

from common import feature_flags as features
from .weather_batch import WeatherCombination,run_batch,digest

CONTRACT_VERSION='wind_rose_risk_v1'


class WindRoseRecord(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,allow_inf_nan=False,str_strip_whitespace=True)
    wind_direction_deg: float=Field(ge=0,lt=360)
    representative_speed_m_s: float=Field(gt=0)
    joint_probability: float=Field(ge=0,le=1)
    wind_speed_bin: str='代表风速'
    source_id: str=Field(min_length=1)


class WindRoseImport(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,allow_inf_nan=False)
    version: Literal['wind_rose_import_v1']='wind_rose_import_v1'
    source_name: str
    source_sha256: str=Field(pattern=r'^[0-9a-f]{64}$')
    records: tuple[WindRoseRecord,...]

    @property
    def probability_total(self):return math.fsum(row.joint_probability for row in self.records)
    @property
    def active_records(self):return tuple(row for row in self.records if row.joint_probability>0)


def _key(value):
    return re.sub(r'[\s_（）()\[\]【】:：/\\％%+]+','',str(value)).casefold()


ALIASES={
    'direction':('风向','来风方向','来风方向角','来向角度','风向角','风向角度','winddirectiondeg','winddirection'),
    'speed':('代表风速','计算风速','风速代表值','风速','windspeedms','representativespeedms'),
    'probability':('联合概率','全年联合概率','发生概率','发生频率','联合发生概率','jointprobability'),
    'bin':('风速档','风速区间','风速档位','windspeedbin'),
}


def _column(headers,name,required=True):
    wanted={_key(v) for v in ALIASES[name]}
    matches=[i for i,h in enumerate(headers) if _key(h) in wanted]
    if not matches:
        # Permit a unit suffix such as “代表风速m/s”, but never let the broad
        # alias “风速” consume the distinct “风速档” column.
        matches=[i for i,h in enumerate(headers) if any(_key(h).startswith(v) for v in wanted)
                 and not (name=='speed' and _key(h).startswith(_key('风速档')))]
    if name=='direction' and len(matches)>1:
        angles=[i for i in matches if '角' in headers[i] or 'deg' in _key(headers[i])]
        if len(angles)==1:matches=angles
    if name=='speed' and len(matches)>1:
        representatives=[i for i in matches if any(_key(headers[i]).startswith(_key(v))
            for v in ALIASES['speed'] if v!='风速')]
        if len(representatives)==1:matches=representatives
    if len(matches)>1:raise ValueError(f'风玫瑰表“{ALIASES[name][0]}”列重复，不能确定采用哪一列。')
    if not matches and required:raise ValueError(f'风玫瑰表缺少“{ALIASES[name][0]}”列。')
    return matches[0] if matches else None


def _direction(value):
    text=str(value).strip()
    try:
        result=float(text)
        if not math.isfinite(result) or not 0<=result<360:raise ValueError()
        return result
    except ValueError:pass
    from modules.module1_basic_data.weather_data import COMPASS_16
    compact=_key(text)
    for code,angle,name in COMPASS_16:
        if compact in (_key(code),_key(name),_key(name.removesuffix('风'))):return angle
    raise ValueError(f'无法识别气象来向“{text}”；请填写0～360度或16方位名称。')


def _number(value,title):
    try:result=float(str(value).strip())
    except (TypeError,ValueError):raise ValueError(f'{title}不是有效数值。') from None
    if not math.isfinite(result):raise ValueError(f'{title}必须为有限数。')
    return result


def parse_wind_rose(path):
    """Read CSV/XLSX without normalising probabilities or inventing stability."""
    features.require_enabled('WIND_ROSE_RISK')
    path=Path(path);raw=path.read_bytes()
    from .m1_weather_page import read_import_rows, _xlsx_rows
    rows=_xlsx_rows(path, percent_text=True) if path.suffix.lower()=='.xlsx' else read_import_rows(path)
    while rows and not any(str(v).strip() for v in rows[0]):rows.pop(0)
    if len(rows)<2:raise ValueError('风玫瑰表没有可读取的数据行。')
    headers=[str(v).strip() for v in rows[0]]
    indexes={name:_column(headers,name,name!='bin') for name in ALIASES}
    probability_percent=any(mark in headers[indexes['probability']] for mark in ('%', '％', '百分'))
    result=[];file_hash=hashlib.sha256(raw).hexdigest()
    for source_row,values in enumerate(rows[1:],2):
        if not any(str(v).strip() for v in values):continue
        def cell(index):return '' if index is None or index>=len(values) else values[index]
        try:
            direction=_direction(cell(indexes['direction']))
            speed=_number(cell(indexes['speed']),f'第{source_row}行代表风速')
            p_text=str(cell(indexes['probability'])).strip().replace('％','%')
            percent=p_text.endswith('%') or probability_percent
            probability=_number(p_text.removesuffix('%'),f'第{source_row}行联合概率')/(100 if percent else 1)
            if speed<=0:raise ValueError(f'第{source_row}行代表风速必须大于0 m/s；当前扩散模型不以小风速替代静风。')
            if not 0<=probability<=1:raise ValueError(f'第{source_row}行联合概率必须在0～1之间。')
            label=str(cell(indexes['bin'])).strip() or f'{speed:g} m/s'
        except ValueError as exc:raise ValueError(str(exc)) from None
        result.append(WindRoseRecord(wind_direction_deg=direction,representative_speed_m_s=speed,
            joint_probability=probability,wind_speed_bin=label,source_id=f'{path.name}:{source_row}:{file_hash[:12]}'))
    document=WindRoseImport(source_name=path.name,source_sha256=file_hash,records=tuple(result))
    return validate_document(document)


def validate_document(document):
    if not document.records:raise ValueError('风玫瑰表没有有效记录。')
    if not document.active_records:raise ValueError('风玫瑰表没有联合概率大于0的记录。')
    if not math.isclose(document.probability_total,1.,rel_tol=0.,abs_tol=1e-10):
        raise ValueError(f'联合概率合计为{document.probability_total:.12g}，必须等于1；本模式不会自动归一化。')
    identities={(r.wind_direction_deg,r.representative_speed_m_s) for r in document.active_records}
    if len(identities)!=len(document.active_records):raise ValueError('存在重复的“风向＋代表风速”组合。')
    return document


def weather_cases(document,stability):
    if stability not in tuple('ABCDEF'):raise ValueError('所选泄漏场景没有有效的大气稳定度。')
    return tuple(WeatherCombination(wind_direction_deg=row.wind_direction_deg,
        wind_speed_m_s=row.representative_speed_m_s,wind_speed_bin=row.wind_speed_bin,
        stability_class=stability,joint_probability=row.joint_probability,calm_flag=False,
        source_id=row.source_id) for row in document.active_records)


def successful_tasks(state,cases):
    result=[]
    for case in cases:
        record=state['cases'].get(case.case_id,{})
        if record.get('status')!='succeeded' or not record.get('attempts'):
            raise ValueError(f'气象来向{case.wind_direction_deg:g}°、风速{case.wind_speed_m_s:g} m/s未成功完成，风险汇总未开始。'+record.get('message',''))
        result.append(record['attempts'][-1])
    return tuple(result)


def _result_payload(runs,task):
    from .trial_service import loads
    value=loads((runs.root/task/'result.json').read_text(encoding='utf-8'))
    return value.get('payload',value)


def _execute(runs,kind,model,inputs,options,metadata,cancel,progress):
    # Restart only reuses a complete, byte-verified result with identical input.
    # Failed attempts remain immutable and receive a new task on retry.
    from .trial_service import raw,sha
    identity=sha(raw(dict(kind=kind,model=model,inputs=inputs,options=options,metadata=metadata)))
    if hasattr(runs,'list'):
        for task,request,state in runs.list():
            if request.get('content_sha256')==identity and state.get('status')=='succeeded':
                return task
    task=runs.submit(kind,model,inputs,options,metadata)
    _,state=runs.execute(task,cancel_check=cancel,progress_callback=progress)
    if state.get('status')!='succeeded':raise ValueError(state.get('message') or f'{model}计算未成功。')
    return task


def vce_for_weather_case(runs,template_task,met_task,case,*,cancel=lambda:False,progress=lambda value:None):
    """Rebind an approved linked-VCE scene to this immutable meteorological M3 task."""
    template=runs.request(template_task);met=runs.request(met_task)
    if (template.get('kind'),template.get('model'))!=('link','steady_vce'):
        raise ValueError('所选VCE风险来源不是稳态扩散联动结果。')
    options=deepcopy(template.get('options') or {})
    options['explosion_source_id']='windrose-'+case.case_id
    inputs=dict(snapshot=deepcopy(met['inputs']),result=_result_payload(runs,met_task))
    meta=deepcopy(template.get('metadata') or {})
    parent_scene=str(meta.get('scene_id') or 'vce')
    meta.update(linked_task_id=met_task,scene_id=parent_scene+':'+case.case_id,
        name=str(meta.get('name','VCE'))+' / '+case.case_id,input_origin='wind_rose_existing_scene_v1')
    for key in ('saved_scene_ref','integral_task'):meta.pop(key,None)
    source=deepcopy(meta.get('composition_source') or {})
    if source:
        source['source_task_id']=met_task;source['components']=deepcopy(met['inputs']['components'])
        meta['composition_source']=source
    centre=deepcopy(meta.get('equivalent_center') or {})
    if centre.get('mode')=='volume_weighted':
        cloud_meta={k:deepcopy(v) for k,v in meta.items() if k not in ('equivalent_center','composition_source')}
        cloud_meta['name']=meta['name']+' · 可燃云候选'
        cloud_task=_execute(runs,'cloud','steady_vce',inputs,{k:v for k,v in options.items() if k!='grid'},cloud_meta,cancel,progress)
        from .vce_center_state import read_integral
        from services.vce_center import volume_center,METHOD
        cloud_request=runs.request(cloud_task);_,projection=read_integral(runs,cloud_task,cloud_request)
        candidate=volume_center(projection)
        options.update(explosion_source_x_m=candidate['x_m'],explosion_source_y_m=candidate['y_m'],explosion_source_z_m=0.)
        centre.update(version=1,mode='volume_weighted',source='可燃云体积加权中心（工程估计）',
            integral_task=cloud_task,method=METHOD,candidate=candidate,
            xyz_m=[candidate['x_m'],candidate['y_m'],0.])
    else:
        centre.update(version=1,mode='manual',xyz_m=[options['explosion_source_x_m'],options['explosion_source_y_m'],options['explosion_source_z_m']])
        centre.setdefault('source','沿用所选VCE场景的已确认中心')
    meta['equivalent_center']=centre
    return _execute(runs,'link','steady_vce',inputs,options,meta,cancel,progress)


def run_wind_rose_risk(runs,document,base_task,base_row,risk_kind,risk_arguments,*,vce_template_task=None,
                       cancel=lambda:False,progress=lambda value:None):
    """Run M3 leaves, optional VCE leaves, then the existing M5 aggregation."""
    features.require_enabled('WIND_ROSE_RISK')
    base=runs.request(base_task)
    from .scenario_workspace import STEADY,DEGADIS
    heavy=base.get('model')==DEGADIS
    if base.get('kind')!='m3' or base.get('model') not in (STEADY,DEGADIS):
        raise ValueError('请选择已有稳态高斯或普通重气泄漏场景。')
    validate_document(document)
    if heavy and (risk_kind!='toxic_dispersion' or vce_template_task):
        raise ValueError('重气风玫瑰仅计算H₂S毒性风险，不调用VCE。')
    if heavy and (base['inputs'].get('diagnostic_only',True) or not any(
            c['component_id']=='H2S' and c['mole_fraction']>0 for c in base['inputs'].get('components',()))):
        raise ValueError('请选择含H₂S的普通重气泄漏场景。')
    if base.get('metadata',{}).get('weather_case_id'):raise ValueError('请选择原始泄漏场景，不能把气象子工况再次批算。')
    if risk_kind not in ('toxic_dispersion','vce'):
        raise ValueError('请选择稳态有毒扩散或VCE。')
    if risk_kind=='vce':
        if not vce_template_task:raise ValueError('请先完成所选泄漏场景的关联VCE计算。')
        template=runs.request(vce_template_task)
        if template.get('metadata',{}).get('linked_task_id')!=base_task:
            raise ValueError('VCE参数来源与所选泄漏场景不一致。')
    cases=weather_cases(document,base['inputs'].get('stability_class'))
    progress(dict(stage='正在逐条计算扩散后果',completed=0,total=len(cases),percent=0))
    state=run_batch(runs,base_task,cases,cancel=cancel,
        progress=lambda value:progress({'stage':'正在逐条计算扩散后果',**value}),retry_failed=True)
    met_tasks=successful_tasks(state,cases)
    consequence_tasks=[]
    if risk_kind=='toxic_dispersion':consequence_tasks=list(met_tasks)
    elif risk_kind=='vce':
        if not vce_template_task:raise ValueError('VCE风玫瑰风险需要先有与所选扩散场景关联的有效VCE结果，用于沿用爆炸参数和分支设置。')
        for index,(met_task,case) in enumerate(zip(met_tasks,cases),1):
            if cancel():raise ValueError('已取消风玫瑰风险计算。')
            progress(dict(stage='正在逐条计算VCE后果',completed=index-1,total=len(cases),percent=int((index-1)*100/len(cases))))
            consequence_tasks.append(vce_for_weather_case(runs,vce_template_task,met_task,case,cancel=cancel,progress=progress))
    else:raise ValueError('本版风玫瑰风险支持稳态有毒扩散或VCE。')
    rows=[]
    for task,case in zip(consequence_tasks,cases):
        row=deepcopy(base_row);row.update(task=task,kind=risk_kind,selected=True,state='succeeded',
            weather_probability=case.joint_probability,wind_probability=1.)
        row.pop('probability',None);rows.append(row)
    progress(dict(stage='正在准备个人与社会风险汇总',completed=0,total=1,percent=0))
    from .risk_workspace import build_request
    config,atoms,targets,toxic_profile,population_plan=risk_arguments
    request=build_request(runs,config,rows,atoms,targets,toxic_profile,population_plan,
        progress=lambda text,value:progress(dict(stage=text,completed=value,total=100,percent=value)),cancel=cancel)
    from modules.module5_risk.v14 import validate_risk_inputs_v14
    problems=validate_risk_inputs_v14(request)
    if problems:raise ValueError('风玫瑰风险输入未通过校验：'+'；'.join(p.message for p in problems))
    label=('重气H₂S有毒扩散' if heavy else '稳态有毒扩散') if risk_kind=='toxic_dispersion' else 'VCE'
    meta=dict(name=f'风玫瑰风险｜{label}｜{len(cases)}条气象记录',region_id=config.region_id,
        region_version=config.region_version,wind_rose_contract=CONTRACT_VERSION,
        wind_rose_source=document.model_dump(mode='json'),base_source_task=base_task,
        vce_template_task=vce_template_task,active_weather_count=len(cases),probability_total=document.probability_total,
        wind_rose_risk_kind=risk_kind,base_scenario_id=base['inputs'].get('scenario_id') or base['inputs'].get('source_scenario_id',base_task))
    task=runs.submit('m5','risk_v14',request.model_dump(mode='json'),metadata=meta)
    _,result=runs.execute(task,cancel_check=cancel,progress_callback=progress)
    if result.get('status') not in ('succeeded','partial'):
        raise ValueError(result.get('message') or '风玫瑰风险汇总未完成。')
    return dict(task=task,m3_tasks=met_tasks,consequence_tasks=tuple(consequence_tasks),batch_id=state['batch_id'],
        active_weather_count=len(cases),probability_total=document.probability_total,status=result['status'])


def wind_rose_from_weather(record):
    """Snapshot a saved M1 joint table; stability remains a scene parameter."""
    if record.mode!='wind_rose':raise ValueError('请选择已保存的风玫瑰资料。')
    return validate_document(WindRoseImport(source_name=f'{record.name} · 版本{record.version}',
        source_sha256=record.content_sha256,records=tuple(WindRoseRecord(
            wind_direction_deg=r.direction_deg,representative_speed_m_s=r.representative_speed_m_s,
            joint_probability=r.frequency_percent/100,wind_speed_bin=r.notes or f'{r.representative_speed_m_s:g} m/s',
            source_id=f'm1:{record.weather_id}:v{record.version}:row{i+1}') for i,r in enumerate(record.wind_rose_rows))))
