"""Internal trial orchestration v0.1. No physical formulas or formal admission.

Immutable requests and checked outputs live beside the user-selected workspace.
All computation is explicit; inspection/restart/export never executes a solver.
"""
from __future__ import annotations
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import threading
import traceback
from uuid import uuid4
from collections import OrderedDict

from .workspace import WorkspaceSession
from .scenario_workspace import APP, STEADY, TRANSIENT, DEGADIS, dumps, loads
from .trial_workspace import TrialScenarioWorkspace, LANE
from .steady_run import encoded
from modules.module6_visualization.adapters import plain as display_plain
from collections.abc import Mapping

ACTIVE: set[str] = set()
SCHEDULED: set[str] = set()
LOCK = threading.RLock()

MODEL_NAMES = {
    STEADY: "稳态高斯",
    TRANSIENT: "有限持续动态烟羽",
    DEGADIS: "重气扩散",
    "jet_fire": "喷射火",
    "fireball": "火球",
    "vce": "蒸气云爆炸",
    "risk_v13": "风险筛查",
    "risk_v14": "独立网格风险评价",
    "risk_overlay_v1": "所选场景叠加风险",
    "steady_vce": "稳态可燃云—VCE",
}

def utc(): return datetime.now(timezone.utc).isoformat()
def sha(raw): return hashlib.sha256(raw).hexdigest()
def file_sha(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()
def plain(value):
    if value is None or type(value) in (str,int,float,bool):return value
    if isinstance(value,Path):return str(value)
    if isinstance(value,Mapping):return {str(k):plain(v) for k,v in value.items()}
    if isinstance(value,(tuple,list)):return [plain(v) for v in value]
    converted=display_plain(value)
    if isinstance(converted,(dict,tuple,list)):return plain(converted)
    return converted
def raw(value): return dumps(plain(value)).encode('utf-8')
def _write_json(stream, value):
    json.dump(plain(value),stream,ensure_ascii=False,allow_nan=False,indent=2)
    stream.flush()
    os.fsync(stream.fileno())

def put(path, value):
    with Path(path).open('x',encoding='utf-8',newline='\n') as f:
        _write_json(f, value)

def atomic(path, value):
    for _ in range(8):
        temp = path.with_name('~' + uuid4().hex[:12] + '.tmp')
        try:
            stream = temp.open('x', encoding='utf-8', newline='\n')
        except FileExistsError:
            continue
        break
    else:
        raise FileExistsError('计算目录中临时文件名连续冲突，请重试。')
    try:
        with stream:
            _write_json(stream, value)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)

def risk_population_summary(rr):
    """Compact current status; full per-object causes remain in result issues."""
    codes=[i['code'] for i in rr['issues']]
    parts=[]
    if codes.count('population_incomplete'):parts.append(f'人口资料待确认{codes.count("population_incomplete")}项')
    if codes.count('population_effect_missing'):parts.append(f'有人口且后果未知{codes.count("population_effect_missing")}处')
    return '社会风险未完整：'+('，'.join(parts) or '请核对人口及后果覆盖')+'。具体对象及高度原因见消息/结果明细。'

def risk_completion_notice(rr):
    """Return a truthful terminal-stage label and user-facing M5 summary.

    The immutable task may remain ``partial`` because IR has unknown points.
    That outer quality state must not erase a completed societal result.
    """
    points=rr.get('individual_risk') or []
    known=sum(point.get('risk_a_inv') is not None for point in points)
    unknown=len(points)-known
    fatalities=rr.get('scenario_fatalities') or []
    social_done=(rr.get('societal_quality_status')=='SCREENING_ONLY' and fatalities
                 and all(row.get('expected_fatalities') is not None for row in fatalities))
    if social_done:
        social='社会风险已生成'
    else:
        social=risk_population_summary(rr).removesuffix('。具体对象及高度原因见消息/结果明细。')
    if known==0:
        individual='个人风险没有有效位置，原因详见结果页'
        reason=next((i.get('message','') for i in rr.get('issues',[]) if i.get('code')=='coverage_incomplete'),None)
        if reason:individual='个人风险没有有效位置；首个原因：'+reason
    elif unknown:
        individual=f'个人风险有{unknown}个位置后果未知，详见结果页'
    else:
        individual='个人风险覆盖完整'
    completed=social_done and known>0
    stage='计算完成' if completed else '计算结束（存在未完成项）'
    message=f'{stage}：{social}；{individual}。\n用途：仅供所选场景筛查，判定资格见结果页。'
    return stage,message


class TrialRuns:
    """One workspace, append-only submissions and immutable success artifacts."""
    def __init__(self, workspace_path):
        self.path = Path(workspace_path).resolve()
        session=WorkspaceSession(); session.open(self.path)
        self.owner=session.document.workspace_id
        self.root=self.path.parent/(self.path.stem+'.internal_runs')
        # The result picker is refreshed by several pages.  Its rows are
        # immutable after completion, but hashing every artifact on every
        # refresh can reread gigabytes on the UI thread.  Every cache entry is
        # populated only after the original complete verification below.
        self._list_row_cache=OrderedDict()
        # Page construction often asks for the same immutable task while it
        # builds summaries, fields and drawings.  Keep the *fully verified*
        # request/result in this TrialRuns session and reuse it only while the
        # exact filesystem identity of every involved file is unchanged.
        self._request_cache=OrderedDict()
        self._read_cache=OrderedDict()

    @staticmethod
    def _file_stamp(path):
        try:
            info=path.stat()
            return info.st_size,info.st_mtime_ns,info.st_ctime_ns,info.st_ino
        except OSError:
            return None

    def _list_stamp(self, folder, state):
        names=('request.json','binding.json','state.json')
        files=state.get('files',{}) if isinstance(state,dict) else {}
        if not isinstance(files,dict):return None
        return tuple((name,self._file_stamp(folder/name)) for name in (*names,*sorted(files)))

    @staticmethod
    def _remember(cache, key, value, limit=64):
        cache[key]=value;cache.move_to_end(key)
        while len(cache)>limit:cache.popitem(last=False)

    def session(self):
        s=WorkspaceSession(); s.open(self.path)
        if s.document.workspace_id!=self.owner: raise ValueError('当前项目已改变，请重新打开。')
        if s.readonly: raise ValueError('当前项目为只读，不能开始计算。')
        return s

    def submit_scenario(self, reference):
        api=TrialScenarioWorkspace(self.session())
        item=api.load(reference)
        if item.kind!='snapshot': raise ValueError('请先在场景页保存并准备计算输入。')
        if not api.validate(item.document).can_snapshot: raise ValueError('场景资料或警告确认已失效，请重新检查。')
        s=item.document.scenario
        options=APP.create_execution_options(s,item.document.execution_configuration)
        metadata=dict(name=s.scenario_name,scenario_id=s.scenario_id,scenario_version=s.scenario_version,
                      source_records=plain(s.upstream_records),native_reference=reference.model_dump(mode='json'))
        inputs=loads(Path(item.native.path).read_text(encoding='utf-8'))
        if (s.calculation_mode in (STEADY, DEGADIS)
                and not any(r.get('source_type') == 'm1_region_selection' for r in metadata['source_records'])):
            metadata.update(self._saved_snapshot_region(s.calculation_mode, inputs, metadata))
        from .base_data_freshness import stale_base_reason
        changed=stale_base_reason(self.session(),dict(workspace_id=self.owner,model=s.calculation_mode,inputs=inputs,metadata=metadata))
        if changed:raise ValueError(changed+' 请在场景设置中准备新的计算输入；旧快照保持不变。')
        # A new run of an old snapshot does not adopt edited M1 gas automatically.
        if any(r.get('source_type')=='m1_gas_composition' for r in metadata['source_records']):
            from .gas_compatibility import request_compatibility
            check=request_compatibility(self.session(),dict(workspace_id=self.owner,model=s.calculation_mode,inputs=inputs,metadata=metadata))
            if check.status!='compatible':
                raise ValueError('当前场景仍采用旧气质，重新运行不会更新组分。请到泄漏扩散场景设置点击“重新采用当前井站气质”，保存并准备计算输入。\n'+check.message)
        return self.submit('m3',s.calculation_mode,inputs,
                           plain(options),metadata)

    def _saved_snapshot_region(self, model, inputs, metadata):
        """Recover only an explicit map used with this exact legacy snapshot."""
        from .m6_gis_data import dispersion_region_identity
        from .m6_spatial import require_same_local_frame
        from .project_paths import historical_map_path
        from .scenario_sources import ScenarioSourceCatalog

        ref = metadata['native_reference']
        keys = ('artifact_id', 'version', 'sha256')
        if not all(ref.get(k) for k in keys):
            return {}
        candidates = {}
        for task, request, state in self.list_models((model,)):
            old = request.get('metadata', {})
            old_ref = old.get('native_reference') or {}
            if (state.get('status') != 'succeeded' or request.get('kind') != 'm3'
                    or request.get('model') != model or request.get('workspace_id') != self.owner
                    or old.get('weather_case_id') or not old.get('map_binding')
                    or old.get('scenario_id') != metadata['scenario_id']
                    or old.get('scenario_version') != metadata['scenario_version']
                    or any(old_ref.get(k) != ref[k] for k in keys)
                    or request.get('inputs') != inputs):
                continue
            region_id, version = dispersion_region_identity(request)
            key = (region_id, version, old['map_binding'].get('sha256'))
            candidates.setdefault(key, request)
        if not candidates:
            return {}
        if len(candidates) != 1:
            raise ValueError('同一输入快照的历史底图绑定不一致，请在场景设置中重新采用区域并准备输入。')
        (region_id, version, digest), request = next(iter(candidates.items()))
        if not digest:
            raise ValueError('历史计算缺少底图校验值，请在场景设置中重新采用区域并准备输入。')
        session = self.session()
        historical_map_path(session, request)
        regions = [r for r in ScenarioSourceCatalog(session).regions() if r.aggregate_id == region_id]
        if not regions or max(r.version for r in regions) != version:
            raise ValueError('历史底图已更新或移除，请在场景设置中重新采用区域并准备输入。')
        region = next(r for r in regions if r.version == version)
        require_same_local_frame(inputs.get('coordinate_system'), region.coordinate_system)
        return dict(region_id=region_id, region_version=version)

    def submit(self, kind, model, inputs, options=None, metadata=None):
        self.session()
        allowed={'m3':(STEADY,TRANSIENT,DEGADIS),'m4':('jet_fire','fireball','vce'),'m5':('risk_v13','risk_v14','risk_overlay_v1'), 'link':('steady_vce',),'cloud':('steady_vce',)}
        if kind not in allowed or model not in allowed[kind]:raise ValueError('不支持该计算类型，不能自动更换模型。')
        metadata=dict(metadata or {})
        if kind in ('m4','link') and metadata.get('composition_source'):
            from common.composition_source import validate_snapshot,rows_from_percent
            from common.gas_identity import compare_components
            source=metadata['composition_source'];well=metadata.get('well_adoption') or {}
            validate_snapshot(source,workspace_id=self.owner,region_id=metadata['region_id'],
                              region_version=metadata['region_version'],station_id=well.get('station_id'))
            if kind=='link':
                from .gas_compatibility import request_compatibility,GasCompatibilityError
                if source['source_mode']!='linked_dispersion' or source['source_task_id']!=metadata.get('linked_task_id'):
                    raise ValueError('联动VCE必须继承所选扩散任务的实际组成。')
                parent=self.request(source['source_task_id'])
                if parent['inputs']!=inputs['snapshot']:raise ValueError('联动输入与不可变扩散任务不一致。')
                check=request_compatibility(self.session(),parent)
                if check.status!='compatible':raise GasCompatibilityError(check)
                if compare_components(source['components'],inputs['snapshot']['components']).status!='compatible':
                    raise ValueError('联动VCE组成与扩散输入不同。')
            else:
                if source['source_mode']=='linked_dispersion':raise ValueError('独立后果不能声称继承扩散浓度场。')
                if inputs.get('fuel_composition') and compare_components(source['components'],rows_from_percent(inputs['fuel_composition']['adopted_mol_percent'])).status!='compatible':
                    raise ValueError('实际求解物料与来源记录中的组成不一致。')
        if kind=='m3' and model!=DEGADIS:
            from .gas_compatibility import canonical_components,fingerprint
            gas_identity=canonical_components(inputs.get('components'))
            metadata['gas_physical_identity']=dict(version='physical_gas_v1',sha256=fingerprint(gas_identity),canonical=gas_identity,
                provenance='本次不可变计算输入',source_records=[r for r in metadata.get('source_records',[]) if r.get('source_type')=='m1_gas_composition'])
        if kind=='m3' and model!=DEGADIS:
            from common.composition_source import derived
            from common.gas_identity import canonical_components,fingerprint
            region_ref=next((x for x in metadata.get('source_records',[]) if x.get('source_type')=='m1_region_selection'),{})
            gas_ref=next((x for x in metadata.get('source_records',[]) if x.get('source_type')=='m1_gas_composition'),{})
            identity=canonical_components(inputs['components'])
            try:parameters=derived(inputs['components'])
            except ValueError as error:parameters={'molar_mass_g_mol':sum(r['mol_percent']*r['molar_mass_kg_mol']*10 for r in identity['components']),
                'fire_parameters_unavailable':str(error)}
            metadata['composition_source']=dict(contract_version='composition_source_v1',source_mode='current_base_data',
                components=inputs['components'],physical_fingerprint=fingerprint(identity),canonical=identity,
                source_record_id=gas_ref.get('record_id'),source_record_version=gas_ref.get('version'),
                workspace_id=self.owner,region_id=region_ref.get('record_id'),region_version=region_ref.get('version'),
                station_id=region_ref.get('station_id'),derived_parameters=parameters,
                normalization='none_in_M3; upstream normalization retained in M1',source_task_id=None)
        if 'map_binding' not in metadata:
            rid,rv=metadata.get('region_id'),metadata.get('region_version')
            for source in metadata.get('source_records',[]):
                if source.get('source_type')=='m1_region_selection':rid,rv=source['record_id'],int(source['version'])
            if rid:
                from modules.module1_basic_data.region_repository import RegionRepository
                session=self.session();repo=RegionRepository(session.document.m1_database,readonly=True)
                try:a=repo.aggregate(self.owner,rid,rv)
                finally:repo.close()
                image=Path(session.document.asset_root)/a.asset_path
                if file_sha(image)!=a.asset_sha256:raise ValueError('地图底图缺失或发生变化。')
                metadata['map_binding']=dict(path=str(image),sha256=a.asset_sha256,
                    pixel_width=a.pixel_width,pixel_height=a.pixel_height,
                    xmin=0.,xmax=a.calibration.east_west_m,ymin=0.,ymax=a.calibration.north_south_m)
        body=dict(kind=kind,model=model,inputs=inputs,options=options,metadata=metadata)
        identity=sha(raw(body))
        with LOCK:
            self.root.mkdir(exist_ok=True)
            existing = ([(t, r) for t, r, _ in self.list_models((model,)) if r.get('model')==model]
                        if model=='risk_overlay_v1' else
                        ((p.parent.name, loads(p.read_text(encoding='utf-8'))) for p in self.root.glob('*/request.json')))
            for previous_task, old in existing:
                if old.get('workspace_id')==self.owner and old.get('content_sha256')==identity:
                    _,state=self.read(previous_task)
                    if state.get('status') in ('queued','running','succeeded'):
                        raise ValueError('相同计算已提交，请查看任务；修改条件后可另行计算。')
            task=uuid4().hex; folder=self.root/task; folder.mkdir()
            request=dict(version=LANE,workspace_id=self.owner,task_id=task,created_at=utc(),
                         purpose='internal_trial_not_engineering_approval',content_sha256=identity,**body)
            put(folder/'request.json',request)
            put(folder/'binding.json',dict(request_sha256=file_sha(folder/'request.json')))
            atomic(folder/'state.json',dict(status='queued',message='等待计算',time=utc()))
            SCHEDULED.add(str(folder))
            return task

    def request(self, task):
        if type(task) is not str or len(task)!=32 or any(c not in '0123456789abcdef' for c in task):raise ValueError('任务编号无效。')
        folder=self.root/task
        catalogued=getattr(self,'_list_row_cache',{}).get(task)
        if (catalogued is not None and catalogued[1].get('kind') not in ('link','cloud')
                and catalogued[0]==self._list_stamp(folder,catalogued[2])):
            return catalogued[1]
        if not hasattr(self,'_request_cache'):self._request_cache=OrderedDict()
        cache_key=(task,self._file_stamp(folder/'request.json'),self._file_stamp(folder/'binding.json'))
        cached=self._request_cache.get(cache_key)
        if cached is not None:
            self._request_cache.move_to_end(cache_key);return cached
        data=(folder/'request.json').read_bytes()
        binding=loads((folder/'binding.json').read_text(encoding='utf-8'))
        if sha(data)!=binding['request_sha256']:raise ValueError('计算输入已改变，拒绝使用。')
        r=loads(data.decode('utf-8'))
        if (r['workspace_id'],r['task_id'],r['version'])!=(self.owner,task,LANE):raise ValueError('任务不属于当前项目。')
        # JSON-loaded values are already plain; avoid copying millions of
        # scalar concentrations just to reproduce the same canonical bytes.
        if sha(dumps({k:r[k] for k in ('kind','model','inputs','options','metadata')}).encode('utf-8'))!=r['content_sha256']:raise ValueError('输入内容不一致。')
        self._remember(self._request_cache,cache_key,r,2 if len(data)>4*1024*1024 else 64)
        return r

    def read(self, task):
        r=self.request(task); folder=self.root/task
        if not hasattr(self,'_read_cache'):self._read_cache=OrderedDict()
        state=loads((folder/'state.json').read_text(encoding='utf-8'))
        if state['status'] in ('queued','running') and str(folder) not in ACTIVE|SCHEDULED:
            return r,dict(status='interrupted',message='上次运行未完成，请核实后重新提交。不会自动续跑。')
        if state['status'] in ('succeeded','partial'):
            stamp=self._list_stamp(folder,state)
            catalogued=getattr(self,'_list_row_cache',{}).get(task)
            if catalogued is not None and catalogued[0]==stamp:
                return r,state
            cache_key=(task,stamp)
            cached=self._read_cache.get(cache_key)
            if cached is not None:
                self._read_cache.move_to_end(cache_key);return cached
            try:
                for name,h in state['files'].items():
                    p=(folder/name).resolve()
                    if not p.is_relative_to(folder.resolve()) or file_sha(p)!=h:raise ValueError('计算结果缺失或内容已改变。')
            except (OSError,ValueError) as e:
                return r,dict(status='unavailable',message=str(e),historical_status=state['status'])
            self._remember(self._read_cache,cache_key,(r,state),
                           2 if (folder/'request.json').stat().st_size>4*1024*1024 else 64)
        return r,state

    def describe(self, task):
        """Validated selector fields without loading linked concentration arrays."""
        cached=self._list_row_cache.get(task)
        if cached is not None and cached[0]==self._list_stamp(self.root/task,cached[2]):
            return cached[1]
        request=self.request(task)
        if request.get('kind') in ('link','cloud'):
            return {**request,'inputs':{k:v for k,v in request['inputs'].items() if k!='result'}}
        return request

    @staticmethod
    def _header_model(path):
        """Cheap routing only; accepted rows still pass request/read hash checks.

        Our append-only writer puts scalar headers before inputs. Unknown or
        nonstandard ordering falls back to the full reader, never to exclusion.
        """
        try:
            with path.open('r', encoding='utf-8') as stream:
                text=stream.read(8192)
            decoder=json.JSONDecoder();pos=text.index('{')+1
            while True:
                while text[pos].isspace() or text[pos]==',':pos+=1
                key,pos=decoder.raw_decode(text,pos)
                while text[pos].isspace():pos+=1
                if text[pos]!=':':return None
                pos+=1
                while text[pos].isspace():pos+=1
                if text[pos] in '{[':return None
                value,pos=decoder.raw_decode(text,pos)
                if key=='model':return value if isinstance(value,str) else None
        except (OSError,ValueError,IndexError):
            return None

    def list_models(self, models):
        return self.list(models=frozenset(models))

    def list(self, *, models=None):
        """Verified catalogue; linked concentration arrays require request(task).

        Keep the snapshot/options/metadata used by selectors, but never retain
        every linked copy of a large M3 result merely to display task names.
        """
        if not self.root.exists():return []
        rows=[]
        for p in sorted(self.root.glob('*/request.json'),key=lambda p:p.stat().st_mtime,reverse=True):
            task=p.parent.name
            if models is not None:
                model=self._header_model(p)
                if model is not None and model not in models:continue
            cached=self._list_row_cache.get(task)
            if cached is not None and cached[0]==self._list_stamp(p.parent,cached[2]):
                if models is not None and cached[1].get('model') not in models:continue
                self._list_row_cache.move_to_end(task)
                rows.append((task,cached[1],cached[2]))
                continue
            try:
                r,s=self.read(task)
                if models is not None and r.get('model') not in models:continue
                if r.get('kind') in ('link','cloud'):
                    r={**r,'inputs':{k:v for k,v in r['inputs'].items() if k!='result'}}
                rows.append((task,r,s))
                if s.get('status') in ('succeeded','partial','failed','cancelled'):
                    stamp=self._list_stamp(p.parent,s)
                    if stamp is not None:
                        self._list_row_cache[task]=(stamp,r,s)
                        self._list_row_cache.move_to_end(task)
                        if len(self._list_row_cache)>512:self._list_row_cache.popitem(last=False)
                else:self._list_row_cache.pop(task,None)
            except (ValueError,OSError,KeyError) as e:rows.append((p.parent.name,{},dict(status='unavailable',message=str(e))))
        return rows

    def execute(self, task, progress_callback=None, cancel_check=None):
        from services.optimized_vce_link import check_cancel, LinkCancelled, LinkBudgetError
        folder=self.root/task
        def publish(value):
            """Persist first, then notify the UI from the same real event."""
            atomic(folder/'state.json',value)
            if progress_callback is not None:
                try:progress_callback(dict(value))
                except Exception:pass  # Display listeners must never alter a solve.
        with LOCK:
            r=self.request(task)
            try:
                with (folder/'execution.lock').open('x'):pass
            except FileExistsError:raise ValueError('任务已执行或执行状态待确认，不能重复运行。')
            except OSError as e:
                SCHEDULED.discard(str(folder))
                try:publish(dict(status='failed',message='无法取得运行写入权限；没有执行计算。',time=utc()))
                except OSError:raise RuntimeError('状态无法写入；本次没有执行计算，重启后请核实。') from e
                return self.read(task)
            ACTIVE.add(str(folder))
            SCHEDULED.discard(str(folder))
        started_at=utc()
        stage_history=[]
        stage='正在准备输入'
        fire_task=r.get('kind') in ('m4','link')

        def running(stage_name, percent, *, message=None, work=None, result_progress=None):
            work_progress=dict(work or {})
            if percent is not None:work_progress['percent']=max(0,min(99,int(percent)))
            value=dict(status='running',stage=stage_name,
                       message=message or stage_name,
                       stage_history=list(stage_history),
                       started_at=started_at,time=utc())
            if percent is not None or work_progress:value['work_progress']=work_progress
            if result_progress is not None:value['progress']=result_progress
            publish(value)

        last_solver_percent=-1
        last_link_progress=None
        def solver_progress(work):
            """Map completed native solver work into the solve portion of the task."""
            nonlocal last_solver_percent,last_link_progress,stage
            if not isinstance(work,dict):return
            if r.get('model') == 'risk_overlay_v1' and work.get('stage'):
                stage = work['stage']
                base, span = {'读取已保存结果': (8, 27), '个人风险逐点汇总': (35, 30),
                              '社会风险 F–N 汇总': (65, 13)}[stage]
                running(stage, base + int(span * work['completed'] / max(1, work['total'])), work=work)
                return
            if r.get('kind') in ('link','cloud') and work.get('stage'):
                stage=work['stage'];done=work['completed'];total=work['total']
                percent=int(100*done/max(1,total));key=(stage,percent)
                if key!=last_link_progress:
                    if not stage_history or stage_history[-1]!=stage:stage_history.append(stage)
                    running(stage,percent,message=work.get('message'),work=work)
                    last_link_progress=key
                return
            completed,total=work.get('completed'),work.get('total')
            if not isinstance(completed,(int,float)) or not isinstance(total,(int,float)) or total<=0:return
            completed=max(0,min(completed,total))
            percent=8+int(70*completed/total)
            # Persist only visible percentage changes (and the final unit), so
            # large dynamic runs do not spend more time writing progress than solving.
            if percent<=last_solver_percent and completed<total:return
            last_solver_percent=percent
            detail=str(work.get('message') or '正在执行计算')
            running('正在执行计算',percent,message=detail,work={
                'completed':completed,'total':total,
                'unit':str(work.get('unit') or '工作单元'),
            })
        try:
            if fire_task:
                stage='正在校验输入';stage_history.append(stage);running(stage,None)
                if r['kind']=='m4':
                    from modules.module4_fire_explosion import JetFireInputSnapshot,FireballInputSnapshot,VceInputSnapshot
                    {'jet_fire':JetFireInputSnapshot,'fireball':FireballInputSnapshot,'vce':VceInputSnapshot}[r['model']].model_validate(r['inputs'])
                stage='正在准备基础资料及场景快照';stage_history.append(stage);running(stage,None)
                # request() rechecks the immutable registered input, not UI edits.
                if self.request(task)!=r:raise ValueError('任务输入与本次登记的场景快照不一致。')
                stage='正在确认计算任务';stage_history.append(stage);running(stage,None)
            stage='正在准备输入'
            stage_history.append(stage)
            running(stage,None if fire_task else 1,work=None if fire_task else {'completed':0,'total':1,'unit':'任务阶段'})
            stage='正在启动模型'
            stage_history.append(stage)
            running(stage,None if fire_task else 4,message=f'{stage}：{MODEL_NAMES.get(r["model"], r["model"])}',
                    work=None if fire_task else {'completed':0,'total':1,'unit':'模型启动'})
            stage='正在执行计算'
            stage_history.append(stage)
            running(stage,None if fire_task else 8,message=f'{stage}：{MODEL_NAMES.get(r["model"], r["model"])}',
                    work=None if fire_task else {'completed':0,'total':1,'unit':'模型计算'})
            check_cancel(cancel_check)
            result,views,extra=(self._compute(r,folder,solver_progress,cancel_check=cancel_check)
                               if r['kind'] in ('link','cloud','m5') or r['model']==DEGADIS else self._compute(r,folder,solver_progress))
            check_cancel(cancel_check)
            partial=plain(result).get('partial_vce') if fire_task else None
            if partial is not None:
                from services.vce_applicability import validate_partial
                validate_partial(partial)
            if r['kind']=='m4' and partial is None:
                stage='正在校验计算结果';stage_history.append(stage);running(stage,None)
                from modules.module4_fire_explosion import JetFireResult,FireballResult,VceResult
                native=plain(result)
                {'jet_fire':JetFireResult,'fireball':FireballResult,'vce':VceResult}[r['model']].model_validate(native.get('payload',native))
                if r['metadata'].get('well_adoption'):
                    extra['desktop_input_trace.json']={k:r['metadata'].get(k) for k in ('scene_id','scene_revision','well_adoption','temperature_inputs','evaluation_points')}
            if fire_task and 'publication.json' in extra:
                stage='正在校验地面评价结果';stage_history.append(stage);running(stage,None)
                from contracts.m4_effect_field import M4EffectPublication
                publication=M4EffectPublication.model_validate(extra['publication.json'])
                if not any(value.value_status=='valid' for value in publication.dataset.values):
                    raise ValueError('所有评价点均不在当前模型支持域内，未生成有效地面效应；请核对位置、距离及高度。')
            if r['metadata'].get('composition_source'):
                extra['composition_source.json']=r['metadata']['composition_source']
            progress=self._result_progress(r,result)
            stage='正在保存结果'
            stage_history.append(stage)
            outputs=[('result.json',result),*list(extra.items())]
            prepared_views=[]
            for i,v in enumerate(views):
                # Keep native diagnostics, explicitly cap UI presentation at trial quality.
                v=v.model_copy(update={'trace':v.trace.model_copy(update={'quality_status':'SCREENING_ONLY',
                    'origin':'内测输入与真实模型计算；不作为工程批准',
                    'warnings':(*v.trace.warnings,'internal_trial_only')})})
                prepared_views.append((f'view-{i}.json',v))
            outputs.extend(prepared_views)
            save_total=max(1,len(outputs))
            running(stage,0 if fire_task else 80,message=f'{stage}：0/{save_total} 个结果文件',
                    work={'completed':0,'total':save_total,'unit':'结果文件'},result_progress=progress)
            last_save_percent=0 if fire_task else 80
            for saved,(name,value) in enumerate(outputs,1):
                check_cancel(cancel_check)
                put(folder/name,value)
                save_percent=min(99,int(100*saved/save_total)) if fire_task else 80+int(14*saved/save_total)
                if save_percent>last_save_percent or saved==save_total:
                    last_save_percent=save_percent
                    running(stage,save_percent,message=f'{stage}：{saved}/{save_total} 个结果文件',
                            work={'completed':saved,'total':save_total,'unit':'结果文件'},result_progress=progress)
            # Full byte readback before success. Retain no mutable in-memory inputs.
            stage='正在核对结果完整性'
            stage_history.append(stage)
            artifact_paths=[p for p in folder.iterdir()
                            if p.is_file() and p.name not in ('state.json','execution.lock')]
            verify_total=max(1,len(artifact_paths)*2);verified=0;hashes={}
            running(stage,0 if fire_task else 95,message=f'{stage}：0/{verify_total} 项',
                    work={'completed':0,'total':verify_total,'unit':'完整性检查'},result_progress=progress)
            last_verify_percent=0 if fire_task else 95
            def verify_tick():
                nonlocal last_verify_percent
                verify_percent=min(99,int(100*verified/verify_total)) if fire_task else min(99,95+int(4*verified/verify_total))
                if verify_percent>last_verify_percent or verified==verify_total:
                    last_verify_percent=verify_percent
                    running(stage,verify_percent,message=f'{stage}：{verified}/{verify_total} 项',
                            work={'completed':verified,'total':verify_total,'unit':'完整性检查'},result_progress=progress)
            for path in artifact_paths:
                hashes[str(path.relative_to(folder))]=file_sha(path);verified+=1;verify_tick()
            for name,expected in hashes.items():
                if file_sha(folder/name)!=expected:raise ValueError('结果保存回读不一致。')
                verified+=1;verify_tick()
            check_cancel(cancel_check)
            finished_at=utc()
            risk_partial=r['model'] in ('risk_v14','risk_overlay_v1') and plain(result).get('status')!='succeeded'
            final_stage='部分结果可用' if partial is not None or risk_partial else '已完成'
            risk_message=None
            if r['model']=='risk_overlay_v1':
                risk_message='所选场景叠加风险数值已保存；请在模块6查看图形、参与场景及不可用原因。'
            if r['model']=='risk_v14':
                rr=plain(result)['result'];final_stage,risk_message=risk_completion_notice(rr)
            stage_history.append(final_stage)
            publish(dict(status='partial' if partial is not None or risk_partial else 'succeeded',stage=final_stage,
                message=(risk_message or ('部分结果已校验保存：可燃体积、水平投影及有效评价点可查看；部分伤害半径无法由当前有效曲线确定，不能作为完整后果用于风险计算。' if partial is not None else '计算完成；仅供内测')),files=hashes,views=len(views),
                stage_history=stage_history,progress=progress,
                work_progress={'percent':100,'completed':1,'total':1,'unit':'任务'},
                started_at=started_at,finished_at=finished_at,time=finished_at))
        except LinkCancelled as e:
            publish(dict(status='cancelled',stage='已取消',message=str(e),started_at=started_at,
                         stage_history=[*stage_history,'已取消'],finished_at=utc(),time=utc()))
        except Exception as e:
            try:
                put(folder/'failure.json',dict(stage=stage,error=str(e),traceback=traceback.format_exc(),
                    exception_type=type(e).__module__+'.'+type(e).__name__,code=getattr(e,'code',None),field=getattr(e,'field',None)))
                failed_at=utc()
                if fire_task:
                    from .fire_adapter import fire_failure
                    reason=(str(e) if isinstance(e,LinkBudgetError) else fire_failure(e))
                    from .tno_diagnostics import failure_notice
                    try:reason=failure_notice(e,r) or reason
                    except (ValueError,KeyError,TypeError,OSError):pass  # keep the original failure, never lose task status
                else:reason=str(e) or ('内存不足，请关闭其他大型结果后重试。' if isinstance(e,MemoryError) else type(e).__name__)
                publish(dict(status='failed',stage=stage,
                    message=f'{stage}未完成：{reason}',started_at=started_at,
                    stage_history=[*stage_history,'计算失败'],
                    finished_at=failed_at,time=failed_at))
            except OSError:
                raise RuntimeError('保存失败，状态无法写入；重新打开后将显示未完成。') from e
        finally:
            ACTIVE.discard(str(folder))
        return self.read(task)

    @staticmethod
    def _result_progress(request, result):
        """Summarise only counts present in a completed native result."""
        if request.get('kind')!='m3' or not isinstance(result,dict):return None
        payload=result.get('payload')
        if not isinstance(payload,dict):return None
        if request.get('model')==DEGADIS:
            profile = (payload.get('execution') or {}).get('parsed_profile') or {}
            stations = profile.get('rows') or []
            if stations:
                first = stations[0]
                return dict(kind='diagnostic_profile', stations=len(stations),
                            distance_m=first['distance_m'],
                            mass_concentration_kg_m3=first['mass_concentration_kg_m3'],
                            mole_fraction=first['centerline_mole_fraction'])
        if request.get('model')==STEADY:
            grid=payload.get('x_global_m')
            if isinstance(grid,list) and grid:
                rows=len(grid);columns=len(grid[0]) if isinstance(grid[0],list) else 0
                if columns and all(isinstance(row,list) and len(row)==columns for row in grid):
                    return dict(kind='grid',rows=rows,columns=columns,nodes=rows*columns)
        if request.get('model')==TRANSIENT:
            frames=payload.get('frames')
            if isinstance(frames,list):
                return dict(kind='frames',frames=len(frames))
        return None

    def _linked_physical_event(self, request, default):
        linked = request.get('metadata', {}).get('linked_task_id')
        if linked:
            metadata = self.request(linked).get('metadata', {})
            if metadata.get('weather_case_id') and metadata.get('source_task_id'):
                return self.request(metadata['source_task_id'])['inputs']['scenario_id']
        return default

    def _compute(self,r,folder,progress_callback=None,cancel_check=None):
        if r['kind']=='m5' and r['model']=='risk_overlay_v1':
            from .saved_risk_overlay_store import compute_overlay
            return compute_overlay(self,r,progress_callback),[],{}
        from modules.module6_visualization import (adapt_steady_h2s,adapt_dynamic_h2s,adapt_receptor_series,
            adapt_m4_distances,adapt_m4_publication,adapt_risk,adapt_flammable_slice)
        kind,model=r['kind'],r['model'];d=r['inputs'];extra={};views=[]
        if kind=='m3':
            from modules.module3_dispersion.router import route_module3
            from modules.module2_scenario.model_adapters import build_execution_options
            if model==STEADY:
                from contracts.m3_input import M3InputSnapshot
                s=M3InputSnapshot.model_validate(d)
            elif model==TRANSIENT:
                from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
                s=GaussianTransientPlumeInputSnapshot.model_validate(d)
            else:
                from modules.module2_scenario.scenario import Module2Scenario
                s,_=APP.create_snapshot(Module2Scenario(calculation_mode=DEGADIS,scenario_name='内测诊断',model_parameters={'values':d}))
            options=build_execution_options(model, None if model==DEGADIS and not s.diagnostic_only else r['options'])
            if model==DEGADIS:
                from dataclasses import replace
                from modules.module3_dispersion.degadis.workspace import isolated_native_directory
                from services.optimized_vce_link import LinkCancelled
                with isolated_native_directory(folder) as scratch:
                    options=replace(options,native_input_path=folder/'dgdiag1.inp',
                                    workspace_base=scratch,artifact_root=folder/'diagnostic_output')
                    try:
                        result=route_module3(model,s,execution_options=options,progress_callback=progress_callback,
                                             **({'cancel_check':cancel_check} if cancel_check else {}))
                    except InterruptedError as exc:
                        raise LinkCancelled(str(exc)) from exc
                if result.run_status!='succeeded':
                    from modules.module3_dispersion.degadis.project_service import diagnostic_failure
                    raise ValueError(diagnostic_failure(result.payload))
            else:
                result=route_module3(model,s,execution_options=options,progress_callback=progress_callback)
            if result.run_status!='succeeded':raise ValueError(f'模型未完成：{result.run_status}；{result.warnings}')
            native=result.payload
            if model==STEADY:
                from .result_index import _steady
                checked=_steady(encoded(native))
                if 'H2S' in native.component_ids:
                    views.append(adapt_steady_h2s(checked,s,input_bytes=raw(d)))
                from modules.module5_risk.adapters import adapt_steady_m3
                if 'H2S' in native.component_ids:
                    dataset=adapt_steady_m3(checked,s,result_dataset_id=r['task_id'],source_record_id=r['task_id'],input_bytes=raw(d))
                    extra['dataset.json']=dataset
            elif model==TRANSIENT:
                from .transient_integrity import validate_native_collection
                validate_native_collection(s,raw(native))
                if any(c.component_id=='H2S' for c in s.components):
                    for frame in native.frames:
                        views.append(adapt_dynamic_h2s(native,s,time_s=frame.output_time_s,height_m=frame.evaluation_height_m))
                    for rec in s.fixed_receptors:views.append(adapt_receptor_series(native,s,receptor_id=rec.receptor_id))
            elif model==DEGADIS:
                if not native.project_input.diagnostic_only:
                    from modules.module3_dispersion.degadis.project_field import build_total_gas_field
                    extra['degadis_field.json']=build_total_gas_field(plain(native),task_id=r['task_id'])
            return dict(run_status=result.run_status,model_version=result.model_version,traceability=plain(result.traceability),payload=plain(native)),views,extra
        if kind=='m4':
            if model=='vce':
                from .vce_center_state import validate_request_center
                validate_request_center(self,r)
            from modules.module4_fire_explosion import JetFireInputSnapshot,FireballInputSnapshot,VceInputSnapshot,route_module4
            s={'jet_fire':JetFireInputSnapshot,'fireball':FireballInputSnapshot,'vce':VceInputSnapshot}[model].model_validate(d)
            if model=='vce' and s.vs_method=='direct_input':
                from services.vce_applicability import threshold_reference,partial_consequence
                ref=threshold_reference(s.ambient_pressure_pa_a,s.overpressure_thresholds.model_dump())
                if not ref['levels'][s.r0-1]['all_valid']:
                    partial=partial_consequence(s,((r.get('options') or {}).get('grid') or {}).get('points',()))
                    return dict(partial_vce=partial),[],{}
            if r['options'] and r['options'].get('grid'):
                from modules.module4_fire_explosion.publication import publish_m4_effect_field
                from contracts.m4_effect_field import PublicationContext
                from modules.module5_risk.contracts import GridDefinition
                grid=GridDefinition.model_validate(r['options']['grid'])
                c=PublicationContext(publication_id=r['task_id'],calculation_batch_id=r['task_id'],scenario_id=s.scenario_id,
                    physical_event_id=s.scenario_id,model_variant_id=s.model_version,source_record_id=r['task_id'],
                    input_data_origin='development_synthetic',input_source_description='用户明确提交的内测计算输入；不是工程批准资料',
                    coordinate_origin_xyz_m=(0.,0.,0.),x_axis_definition='东',y_axis_definition='北',ground_reference='局部平面地面')
                p=publish_m4_effect_field(model,s,input_bytes=raw(d),context=c,target_grid=grid)
                extra['publication.json']=p;extra['dataset.json']=p.dataset
                views.append(adapt_m4_publication(p))
                result=loads(p.upstream_result_json)
            else:
                result=route_module4(model,s)
                views.append(adapt_m4_distances(s,result.payload,crs_definition=r['metadata']['crs'],origin='内测输入'))
            return plain(result),views,extra
        if kind=='m5':
            from .vce_center_state import risk_source_notice
            sources=d.get('source_tasks',()) if model=='risk_v14' else ([r['metadata']['parent_task']] if r['metadata'].get('parent_task') else [])
            changed=risk_source_notice(self,sources)
            if changed:raise ValueError(changed)
            if model=='risk_v14':
                from modules.module5_risk.v14 import RiskRequestV14,calculate_risk_v14
                q=RiskRequestV14.model_validate(d)
                res=calculate_risk_v14(q,progress=progress_callback,cancel=cancel_check)
                extra['risk_request.json']=q
                return res,[],extra
            from modules.module5_risk.phase2_contracts import RiskRequestV13
            from modules.module5_risk.service import calculate_risk
            q=RiskRequestV13.model_validate(d);res=calculate_risk(q)
            extra['risk_request.json']=q
            if res.execution_status not in ('succeeded',):
                raise ValueError('风险计算被阻断：'+'；'.join(i.message for i in res.issues if i.severity=='error'))
            for height in sorted({p.evaluation_height_m for p in q.risk_grid.points}):views.append(adapt_risk(res,q,kind='D5I',height_m=height))
            if 'societal' in q.requested_scope:views.append(adapt_risk(res,q,kind='D5S'))
            return res,views,extra
        if kind in ('link','cloud'):
            from contracts.m3_input import M3InputSnapshot
            from .result_index import _steady
            from services.module3_vce_adapter import M3VceLinkOptions
            from services.optimized_vce_link import run_optimized_vce_link,check_cancel
            s=M3InputSnapshot.model_validate(d['snapshot']);native=_steady(d['result'])
            from services.mixture_flammability import mixture_trace
            extra['flammability_trace.json']=mixture_trace(s)
            link_options=dict(r['options']);grid_data=link_options.pop('grid',None)
            if isinstance(link_options.get('overpressure_thresholds'),dict):
                from modules.module4_fire_explosion.contracts import OverpressureDamageThresholds
                link_options['overpressure_thresholds']=OverpressureDamageThresholds.model_validate(link_options['overpressure_thresholds'])
            from common.grid import deterministic_grid_axis
            cell_count=((deterministic_grid_axis(s.domain_x_min_m,s.domain_x_max_m,s.grid_dx_m).count-1)
                       *(deterministic_grid_axis(s.domain_y_min_m,s.domain_y_max_m,s.grid_dy_m).count-1))
            point_count=len((grid_data or {}).get('points',()))
            total_work=cell_count+point_count
            from .vce_center_state import read_integral,validate_request_center
            if kind=='link':validate_request_center(self,r)
            adopted=r['metadata'].get('equivalent_center') or {}
            cached=adopted.get('integral_task') or r['metadata'].get('integral_task')
            options=M3VceLinkOptions(**link_options,include_cell_details=True)
            if cached and kind=='link':
                from services.optimized_vce_link import reuse_cloud
                document,projection=read_integral(self,cached,r)
                if progress_callback:progress_callback(dict(stage='正在读取已核验积分，仅更新TNO后果',completed=0,total=1))
                link=reuse_cloud(document,s,options)
            else:
                link,projection=run_optimized_vce_link(s,options,
                    module3_result=native,fine_cell_limit=r['metadata'].get('linked_cell_limit',10000),
                    progress_callback=progress_callback,cancel_check=cancel_check,retain_partial=True,cloud_only=kind=='cloud')
            extra['flammable_projection.json']=projection
            check_cancel(cancel_check)
            if kind=='cloud':return plain(link),[],extra
            if getattr(link,'partial_vce',None) is not None:
                from services.vce_applicability import partial_consequence
                partial=partial_consequence(link.partial_vce['input_snapshot'],(grid_data or {}).get('points',()))
                result=plain(link);result['partial_vce']=partial
                # No fake native result, D09 publication or M5 dataset.
                return result,[],extra
            views.append(adapt_flammable_slice(link,s,height_m=s.eval_height_m))
            from modules.module4_fire_explosion import VceInputSnapshot
            result=link.downstream_vce_result.payload
            vi=VceInputSnapshot(scenario_id=result.scenario_id,explosion_source_id=r['options']['explosion_source_id'],
                source_x_m=result.source_x_m,source_y_m=result.source_y_m,source_z_m=result.source_z_m,
                vs_method='direct_input',r0=r['options']['r0'],ambient_pressure_pa_a=s.ambient_pressure_pa,
                direct_vs_m3=link.summary.total_flammable_volume_m3,
                overpressure_thresholds=link_options.get('overpressure_thresholds',{}))
            views.append(adapt_m4_distances(vi,result,crs_definition=dumps(s.coordinate_system.model_dump()),origin='内测稳态联动'))
            if grid_data is not None:
                if progress_callback is not None:
                    progress_callback(dict(stage='正在计算地面超压评价点',completed=0,total=max(1,point_count),message=f'正在计算 {point_count} 个地面评价点'))
                from contracts.m4_effect_field import PublicationContext
                from modules.module4_fire_explosion.publication import publish_m4_effect_field
                from modules.module5_risk.contracts import GridDefinition
                grid=GridDefinition.model_validate(grid_data)
                context=PublicationContext(publication_id=r['task_id'],calculation_batch_id=r['task_id'],scenario_id=vi.scenario_id,
                    physical_event_id=self._linked_physical_event(r,vi.scenario_id),model_variant_id=vi.model_version,source_record_id=r['task_id'],
                    input_data_origin='development_synthetic',input_source_description='用户明确提交的内测稳态可燃云联动与地面评价点；不是工程批准资料',
                    coordinate_origin_xyz_m=(0.,0.,0.),x_axis_definition='东',y_axis_definition='北',ground_reference='局部平面地面')
                publication=publish_m4_effect_field('vce',vi,input_bytes=raw(plain(vi)),context=context,target_grid=grid)
                extra['publication.json']=publication;extra['dataset.json']=publication.dataset
                views.append(adapt_m4_publication(publication))
            if progress_callback is not None:
                progress_callback(dict(stage='正在计算地面超压评价点',completed=max(1,point_count),total=max(1,point_count),message='地面超压评价已完成'))
            check_cancel(cancel_check)
            return plain(link),views,extra
        raise ValueError('不支持的计算。')

    def views(self,task):
        from modules.module6_visualization import DisplayView
        _,state=self.read(task)
        if state['status']!='succeeded':raise ValueError(state['message'])
        return [DisplayView.model_validate_json((self.root/task/f'view-{i}.json').read_text(encoding='utf-8')) for i in range(state['views'])]

    def dataset(self,task):
        from modules.module5_risk.contracts import ConsequenceDataset
        r,state=self.read(task)
        if state['status']!='succeeded':raise ValueError(state['message'])
        p=self.root/task/'dataset.json'
        if not p.exists():raise ValueError('该结果未提供可用于风险计算的地面后果。动态毒性暂不接入。')
        dataset=ConsequenceDataset.model_validate_json(p.read_text(encoding='utf-8'))
        if (r.get('kind'),r.get('model'))==('m3',STEADY) and dataset.synthetic:
            # Legacy desktop incorrectly called real M3 output synthetic. Do
            # not merely flip the flag: rebuild the read-only adapter from the
            # integrity-checked original snapshot/arrays and compare ALL fields.
            from .result_index import _steady
            from contracts.m3_input import M3InputSnapshot
            from modules.module5_risk.adapters import adapt_steady_m3
            snapshot=M3InputSnapshot.model_validate(r['inputs'])
            saved=loads((self.root/task/'result.json').read_text(encoding='utf-8'))
            native=_steady(saved.get('payload',saved))
            verified=adapt_steady_m3(native,snapshot,result_dataset_id=task,
                source_record_id=task,input_bytes=raw(r['inputs']))
            if verified.model_copy(update={'synthetic':True})!=dataset:
                raise ValueError('旧H₂S后果与原始扩散输入/结果不一致，拒绝修复类型标记；请检查项目配套文件。')
            return verified
        return dataset
