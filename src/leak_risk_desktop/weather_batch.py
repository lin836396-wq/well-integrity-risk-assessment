"""Resumable, serial M3 orchestration; the existing single-case solvers are reused.

Meteorological direction is FROM true north clockwise in the existing east/north
local frame: u=-speed*sin(direction), v=-speed*cos(direction). Calm records are
valid contract data, but non-zero-wind solvers reject them before any submission.
"""
from common import feature_flags as features
from copy import deepcopy
from pathlib import Path
from typing import Literal
import hashlib,json,math,threading
from pydantic import BaseModel,ConfigDict,Field,model_validator

_RUN_LOCK=threading.Lock()
FRAMEWORK_VERSION='weather_batch_v1'

def require_batch_enabled():
    """The integrated risk workflow reuses this engine without exposing V190 UI."""
    if not (features.WEATHER_BATCH or getattr(features,'WIND_ROSE_RISK',False)):
        raise ValueError('本版本未开放此功能。')

def digest(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

class WeatherCombination(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,allow_inf_nan=False,str_strip_whitespace=True)
    wind_direction_deg: float=Field(ge=0,lt=360)
    wind_speed_m_s: float=Field(ge=0)
    wind_speed_bin: str=Field(min_length=1)
    stability_class: Literal['A','B','C','D','E','F']
    joint_probability: float=Field(ge=0,le=1)
    calm_flag: bool=Field(strict=True)
    source_id: str=Field(min_length=1)

    @model_validator(mode='after')
    def calm_consistency(self):
        if self.calm_flag!=(self.wind_speed_m_s==0):raise ValueError('静风标记必须与零风速一致。')
        return self

    @property
    def case_id(self):
        # Probability/source may be revised without changing physical identity.
        value=self.model_dump(exclude={'joint_probability','source_id'})
        return 'met-'+digest(value)[:24]

def validate_combinations(rows):
    cases=tuple(WeatherCombination.model_validate(r) for r in rows)
    if not cases:raise ValueError('气象组合为空，不能正式计算。')
    if len({c.case_id for c in cases})!=len(cases):raise ValueError('气象工况重复。')
    # The bin label must not disguise a duplicated physical combination.
    if len({(c.wind_direction_deg,c.wind_speed_m_s,c.stability_class,c.calm_flag) for c in cases})!=len(cases):raise ValueError('不同风速分箱重复描述了同一气象工况。')
    total=math.fsum(c.joint_probability for c in cases)
    if not math.isclose(total,1.,rel_tol=0.,abs_tol=1e-10):raise ValueError(f'联合概率和为{total:.12g}，必须等于1；不会自动归一化。')
    return cases

def prepare_case(base,case):
    require_batch_enabled()
    from .scenario_workspace import STEADY,TRANSIENT,DEGADIS
    if base.get('kind')!='m3' or base.get('model') not in (STEADY,TRANSIENT,DEGADIS):raise ValueError('此扩散模型尚未接入气象批算。')
    if case.calm_flag:raise ValueError('当前单工况模型不支持静风；保留静风概率，禁止丢弃或用小风速替代。')
    values=deepcopy(base['inputs'])
    from .m6_spatial import require_same_local_frame
    require_same_local_frame(values['coordinate_system'],values['coordinate_system'])
    angle=math.radians(case.wind_direction_deg)
    values.update(wind_x_m_s=-case.wind_speed_m_s*math.sin(angle),wind_y_m_s=-case.wind_speed_m_s*math.cos(angle),stability_class=case.stability_class)
    if base['model']==DEGADIS:
        from modules.module3_dispersion.degadis.project_input import DiagnosticProjectInput
        if values.get('diagnostic_only',True):raise ValueError('诊断算例不能参与风玫瑰风险，请选择已保存的普通重气场景。')
        values['wind_speed_at_reference_height_m_s']=case.wind_speed_m_s
        for key in ('case_id','trace_id','source_scenario_id'):
            if not values.get(key):raise ValueError('重气场景缺少来源标识。')
            values[key]=str(values[key])+':'+case.case_id
        return DiagnosticProjectInput.from_dict(values).to_dict()
    values['snapshot_id']=str(values['snapshot_id'])+':'+case.case_id
    if 'scenario_id' in values:values['scenario_id']=str(values['scenario_id'])+':'+case.case_id
    if base['model']==STEADY:
        from contracts.m3_input import M3InputSnapshot
        values=M3InputSnapshot.model_validate(values).model_dump(mode='json')
    else:
        from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
        values=GaussianTransientPlumeInputSnapshot.model_validate(values).model_dump(mode='json')
    return values

def batch_directory(runs):
    from common.windows_io import io_path
    return io_path(runs.root / '.weather_batches', child_room=70)


def run_batch(runs,source_task,rows,*,cancel=lambda:False,progress=lambda value:None,retry_failed=False):
    """One solver at a time. State/attempt IDs persist inside the project run tree.

    Successful artifacts are verified through TrialRuns.read and reused. Failed,
    cancelled or interrupted attempts are never overwritten; explicit retry adds
    a new immutable task. Probability is provenance, never a multiplier on M3.
    """
    require_batch_enabled()
    cases=validate_combinations(rows)
    base=runs.request(source_task)
    from .base_data_freshness import stale_base_reason
    reason=stale_base_reason(runs.session(),base)
    if reason:raise ValueError(reason)
    prepared=[prepare_case(base,c) for c in cases] # entire batch preflight
    spec=dict(version=FRAMEWORK_VERSION,owner=runs.owner,source_task=source_task,source_hash=digest(base),cases=[c.model_dump() for c in cases])
    from .scenario_workspace import DEGADIS
    if base['model'] == DEGADIS:
        from modules.module3_dispersion.degadis.executable_locator import PRECISION_SHA256
        spec['degadis_station_solver_sha256'] = PRECISION_SHA256
    batch_id=digest(spec);root=batch_directory(runs);root.mkdir(parents=True,exist_ok=True)
    path=root/(batch_id+'.json')
    from .trial_service import atomic,utc
    if not _RUN_LOCK.acquire(blocking=False):raise ValueError('已有气象批算运行；受控并发上限为1。')
    lease=None;locked=False
    try:
        # OS lock releases automatically after process termination, allowing resume.
        import msvcrt
        lease=(root/'.lock').open('a+b');lease.seek(0);lease.write(b'0');lease.flush();lease.seek(0)
        try:msvcrt.locking(lease.fileno(),msvcrt.LK_NBLCK,1);locked=True
        except OSError:raise ValueError('另一程序正在执行本项目气象批算。') from None
        state=json.loads(path.read_text(encoding='utf-8')) if path.exists() else dict(spec=spec,batch_id=batch_id,cases={})
        if state['spec']!=spec:raise ValueError('批算输入摘要不一致。')
        # Recover a crash between immutable submission and ledger publication.
        # No solver is started by discovery; TrialRuns performs hash checks.
        if hasattr(runs,'list'):
            catalogue=runs.list_models((base['model'],)) if hasattr(runs,'list_models') else runs.list()
            for task,request,status in reversed(catalogue):
                meta=request.get('metadata',{})
                if meta.get('weather_batch_id')!=batch_id:continue
                cid=meta.get('weather_case_id')
                if cid not in {c.case_id for c in cases}:raise ValueError('批次任务的工况身份不匹配。')
                record=state['cases'].setdefault(cid,dict(attempts=[],status='pending'))
                if task not in record['attempts']:record['attempts'].append(task)
        for index,(case,inputs) in enumerate(zip(cases,prepared)):
            if cancel():break
            record=state['cases'].setdefault(case.case_id,dict(attempts=[],status='pending'))
            if record['attempts']:
                if hasattr(runs,'list'):
                    metadata=runs.request(record['attempts'][-1]).get('metadata',{})
                    if metadata.get('weather_batch_id')!=batch_id or metadata.get('weather_case_id')!=case.case_id:raise ValueError('断点记录与原始任务来源不一致。')
                _,actual=runs.read(record['attempts'][-1]);record['status']=actual['status']
                record['message']=actual.get('message','')
                if actual['status']=='succeeded':
                    progress(dict(done=index+1,total=len(cases),case_id=case.case_id,status='reused'));continue
                if not retry_failed:
                    progress(dict(done=index+1,total=len(cases),case_id=case.case_id,status=record['status'],message='失败或中断；请显式重试'));continue
            metadata=deepcopy(base.get('metadata',{}))
            metadata.pop('native_reference',None) # new snapshot, not the original M2 file
            metadata.update(weather_batch_id=batch_id,weather_case=case.model_dump(),weather_case_id=case.case_id,
                            source_task_id=source_task,framework_version=FRAMEWORK_VERSION,attempt=len(record['attempts'])+1,
                            name=str(metadata.get('name','扩散'))+' / '+case.case_id)
            if 'scenario_id' in inputs:metadata['scenario_id']=inputs['scenario_id']
            elif inputs.get('source_scenario_id'):metadata['scenario_id']=inputs['source_scenario_id']
            task=runs.submit('m3',base['model'],inputs,deepcopy(base.get('options')),metadata)
            record['attempts'].append(task);record['status']='queued';atomic(path,state)
            progress(dict(done=index,total=len(cases),case_id=case.case_id,status='running'))
            try:
                _,actual=runs.execute(task,cancel_check=cancel,progress_callback=lambda detail:progress(dict(done=index,total=len(cases),case_id=case.case_id,**detail)))
                record['status']=actual['status']
                record['message']=actual.get('message','')
            except Exception as exc:
                record.update(status='failed',message=str(exc))
            state['updated_at']=utc();atomic(path,state)
            progress(dict(done=index+1,total=len(cases),case_id=case.case_id,status=record['status']))
        atomic(path,state)
        return state
    finally:
        if locked:lease.seek(0);msvcrt.locking(lease.fileno(),msvcrt.LK_UNLCK,1)
        if lease:lease.close()
        _RUN_LOCK.release()
