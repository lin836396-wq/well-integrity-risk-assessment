"""P1-2B: pinned, explicitly budgeted dynamic-plume runs; no model formulas.

P0-B only verifies native dynamic summary metadata. A successful task records a
complete byte-checked native collection, but does not assert that P0-B can
display or independently validate its concentration frames.
"""
from __future__ import annotations

import os,tempfile,traceback
from pathlib import Path
from typing import Any,Literal
from uuid import uuid4
from pydantic import StrictInt

from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
from modules.module2_scenario.application import Module2ApplicationService
from modules.module3_dispersion.router import TransientPlumeRunOptions
from modules.module3_dispersion.gaussian_transient_plume.resource_precheck import (
    full_collection_selection,precheck_resources,iter_output_times,
)
from .workspace import Record,Text,ArtifactRef,WorkspaceSession,WorkspaceError,digest
from .scenario_workspace import ScenarioWorkspace,SavedItem,loads,dumps,TRANSIENT
from .result_index import ResultReference,register_result,inspect_reference
from .steady_run import SteadyRunService,now,reject,write_new,encoded

VERSION='ui_p1_2b_v0.1.1'
APP=Module2ApplicationService()
def option_values(options:TransientPlumeRunOptions)->dict:
    return {'resource_budget':options.resource_budget.model_dump(mode='json'),
            'max_frames':options.max_frames,'max_concentration_values':options.max_concentration_values}

class Submission(Record):
    schema_version: Literal['ui_transient_submission_v1.0']='ui_transient_submission_v1.0'
    application_task_id: Text
    submitted_at: Text
    workspace_path: Text
    workspace_id: Text
    project_id: Text
    scenario_id: Text
    scenario_version: StrictInt
    snapshot_id: Text
    model_version: Literal['gaussian_transient_plume_v0.1']='gaussian_transient_plume_v0.1'
    input_schema_version: Literal['gaussian_transient_plume_input_v0.1']='gaussian_transient_plume_input_v0.1'
    saved_snapshot: ArtifactRef
    native_input: ArtifactRef
    saved_options: ArtifactRef
    document_json: Text
    publication_json: Text

class TaskState(Record):
    schema_version: Literal['ui_transient_task_state_v1.0']='ui_transient_task_state_v1.0'
    application_task_id: Text
    submission_sha256: Text
    status: Literal['pending','running','succeeded','failed']
    stage: Text
    updated_at: Text
    snapshot_id: Text|None=None
    options_sha256: Text|None=None
    result_reference: ResultReference|None=None
    error_code: str|None=None
    error_message: str|None=None
    exception_type: str|None=None

class TransientRunService(SteadyRunService):
    """Separate task namespace; reuse only frozen P1-2A's proven IO helpers."""
    def __init__(self,workspace_path:Path|str):
        super().__init__(workspace_path)
        self.root=self.path.parent/(self.path.stem+'.transient-runs')
        self._verified_result=None # cache only after full validation; reread/hash on every access

    def _preflight(self,session:WorkspaceSession,ref:ArtifactRef,*,latest:bool):
        if session.path!=self.path or session.readonly or session.dirty:
            reject('run_workspace_not_saved','workspace','仅可运行当前可写且已保存工作区')
        api=ScenarioWorkspace(session);item=api.load(ref)
        if item.kind!='snapshot':reject('persisted_snapshot_required','snapshot','请选择持久化并回读的动态快照')
        doc=item.document;s=doc.scenario
        if s.calculation_mode!=TRANSIENT:reject('mode_not_enabled','calculation_mode','P1-2B只接通有限持续动态烟羽')
        if doc.execution_configuration is None:
            reject('resource_budget_required','execution_options','必须明确配置资源预算和汇总上限，不使用默认值')
        if latest:
            for _,other,error in api.items():
                if error:reject('history_unverifiable','scenario_refs',error)
                if other.document.scenario.scenario_id==s.scenario_id and other.document.scenario.scenario_version>s.scenario_version:
                    reject('historical_revision','scenario_version','已有较新保存版本')
        check=api.validate(doc)
        if not check.can_snapshot or check.execution_status!='validated_not_executed':
            reject('run_preflight_failed','validation',dumps(check.__dict__))
        raw=Path(item.native.path).read_bytes()
        if digest(raw)!=item.native.sha256:reject('input_changed','snapshot','原始输入指纹变化')
        snap=GaussianTransientPlumeInputSnapshot.model_validate(loads(raw.decode('utf-8')))
        if (snap.scenario_id,snap.scenario_version)!=(s.scenario_id,s.scenario_version):
            reject('scenario_binding_mismatch','snapshot','动态快照与场景版本不一致')
        options=APP.create_execution_options(s,doc.execution_configuration)
        if type(options) is not TransientPlumeRunOptions:reject('options_type','execution_options','执行选项类型不匹配')
        estimate=precheck_resources(snap,full_collection_selection(snap),options.resource_budget)
        if not estimate.allowed:reject(estimate.issue_code or 'resource_blocked','resource_budget',estimate.message)
        frame_count=estimate.estimate.output_frames
        values=frame_count*estimate.estimate.grid_points*(1+len(snap.components))*3
        if frame_count>options.max_frames or values>options.max_concentration_values:
            reject('collection_limit_exceeded','execution_options','汇总帧数或浓度值超过明确上限')
        return item,snap,options

    def submit(self,session:WorkspaceSession,ref:ArtifactRef,*,scenario_id:str,scenario_version:int)->ArtifactRef:
        if type(scenario_version) is not int:reject('version_type','scenario_version','版本须为整数')
        if session.path!=self.path or session.dirty or session.readonly:
            reject('run_workspace_not_saved','workspace','先保存当前项目')
        disk=self.session()
        if disk.document!=session.document:reject('workspace_conflict','workspace','磁盘工作区已变化')
        item,snap,options=self._preflight(disk,ref,latest=True)
        if (scenario_id,scenario_version)!=(snap.scenario_id,snap.scenario_version):
            reject('selected_version_mismatch','scenario_version','编辑版本与运行快照不同')
        with self.lock:
            self.root.mkdir(exist_ok=True)
            folder=self.root/ref.sha256
            try:folder.mkdir()
            except FileExistsError:reject('duplicate_submission','snapshot','此快照已有任务；不可覆盖或重复提交')
            options_path=folder/'options.json'
            write_new(options_path,dumps(option_values(options)).encode('utf-8'))
            options_ref=ArtifactRef(artifact_id='options-'+uuid4().hex,path=str(options_path),version='TransientPlumeRunOptions',sha256=digest(options_path.read_bytes()))
            t=Submission(application_task_id=uuid4().hex,submitted_at=now(),workspace_path=str(self.path),workspace_id=disk.document.workspace_id,project_id=disk.document.m1_project_id,
                scenario_id=snap.scenario_id,scenario_version=snap.scenario_version,snapshot_id=snap.snapshot_id,
                saved_snapshot=ref,native_input=item.native,saved_options=options_ref,
                document_json=item.document.model_dump_json(),publication_json=item.document.publication.model_dump_json())
            p=folder/'submission.json';write_new(p,t.model_dump_json(indent=2).encode('utf-8'))
            receipt=ArtifactRef(artifact_id=t.application_task_id,path=str(p),version=t.schema_version,sha256=digest(p.read_bytes()))
            self._state(receipt,status='pending',stage='queued',snapshot_id=snap.snapshot_id,options_sha256=options_ref.sha256)
            write_new(self.root/('task-'+t.application_task_id+'.json'),receipt.model_dump_json(indent=2).encode('utf-8'))
            self.owned.add(t.application_task_id)
            return receipt

    def submission(self,receipt:ArtifactRef)->Submission:
        p=Path(receipt.path).resolve()
        if p.name!='submission.json' or p.parent.parent!=self.root:reject('task_path','task','任务路径越界')
        raw=p.read_bytes()
        if digest(raw)!=receipt.sha256:reject('task_changed','task','提交指纹变化')
        t=Submission.model_validate(loads(raw.decode('utf-8')));w=self.session().document
        if (t.application_task_id,t.workspace_path,t.workspace_id,t.project_id)!=(receipt.artifact_id,str(self.path),w.workspace_id,w.m1_project_id):
            reject('task_project_mismatch','task','任务项目身份不一致')
        return t

    def _options(self,t:Submission)->TransientPlumeRunOptions:
        p=Path(t.saved_options.path).resolve()
        if p!=self.root/t.saved_snapshot.sha256/'options.json':
            reject('options_path','execution_options','选项文件路径与任务不一致')
        raw=p.read_bytes()
        if digest(raw)!=t.saved_options.sha256:reject('options_changed','execution_options','选项指纹变化')
        from modules.module2_scenario.model_adapters import build_execution_options
        return build_execution_options(TRANSIENT,loads(raw.decode('utf-8')))

    def _state(self,ref:ArtifactRef,**updates:Any)->TaskState:
        p=Path(ref.path).parent/'state.json'
        state=TaskState(application_task_id=ref.artifact_id,submission_sha256=ref.sha256,updated_at=now(),**updates)
        raw=state.model_dump_json(indent=2).encode('utf-8');tmp=None
        try:
            with tempfile.NamedTemporaryFile(dir=p.parent,prefix='.state-',delete=False) as stream:
                tmp=Path(stream.name);stream.write(raw);stream.flush();os.fsync(stream.fileno())
            if TaskState.model_validate_json(tmp.read_bytes())!=state:raise ValueError('state readback')
            os.replace(tmp,p);tmp=None
            if TaskState.model_validate_json(p.read_bytes())!=state:raise ValueError('state readback')
        finally:
            if tmp is not None and tmp.exists():tmp.unlink()
        return state

    def _register(self,t:Submission,result_path:Path)->ResultReference:
        self._result_readback(t,result_path) # metadata-only P0-B is not this integrity gate
        validated_hash=digest(result_path.read_bytes())
        session=self.session();api=ScenarioWorkspace(session);item=api.load(t.saved_snapshot)
        if item.document.model_dump_json()!=t.document_json or item.native!=t.native_input:
            reject('input_changed','snapshot','登记时输入绑定变化')
        if not api.validate(item.document).can_snapshot:reject('registration_preflight_failed','publication','登记前来源或确认失效')
        ref,_=register_result(session.document,kind='m3_dynamic',title=f'动态烟羽 {t.scenario_id} v{t.scenario_version}（元数据）',
            input_path=t.native_input.path,result_path=str(result_path),expected_identity={
                'scenario_id':t.scenario_id,'scenario_version':str(t.scenario_version),'snapshot_id':t.snapshot_id,
                'model_version':t.model_version,'input_schema_version':t.input_schema_version})
        pub=item.document.publication
        ref=ref.model_copy(update={'application_task_id':t.application_task_id,
            'basis_publication':(('bundle_id',pub.bundle_id),('project_version',str(pub.project_version)),('payload_sha256',pub.payload_sha256))})
        check=inspect_reference(session.document,ref)
        if check.code!='loader_missing':reject('registration_failed','result','动态结果只能按现有P0-B受限元数据登记')
        if ref.sha256!=validated_hash:reject('result_changed','result','完整性检查后工件变化，拒绝登记')
        session.revise(result_refs=(*session.document.result_refs,ref));session.save()
        if ref not in self.session().document.result_refs:reject('registration_readback','result','动态引用未回读')
        return ref

    def _result_readback(self,t:Submission,path:Path)->dict:
        from .transient_integrity import validate_native_collection
        raw=path.read_bytes();input_raw=Path(t.native_input.path).read_bytes()
        if digest(input_raw)!=t.native_input.sha256:reject('input_changed','snapshot','完整性检查未通过／不可查看：输入指纹变化')
        snap=GaussianTransientPlumeInputSnapshot.model_validate(loads(input_raw.decode('utf-8')))
        if (snap.snapshot_id,snap.scenario_id,snap.scenario_version,snap.model_version,snap.input_schema_version)!=(
            t.snapshot_id,t.scenario_id,t.scenario_version,t.model_version,t.input_schema_version):
            reject('result_identity','result','完整性检查未通过／不可查看：提交身份不匹配')
        key=(digest(input_raw),digest(raw))
        if self._verified_result is not None and self._verified_result[0]==key:
            return dict(self._verified_result[1])
        q=validate_native_collection(snap,raw)
        self._verified_result=(key,q)
        return dict(q)

    def execute(self,receipt:ArtifactRef)->TaskState:
        if receipt.artifact_id not in self.owned:reject('task_not_submitted','task','重启后不自动运行')
        t=self.submission(receipt)
        if ArtifactRef.model_validate_json((self.root/('task-'+receipt.artifact_id+'.json')).read_bytes())!=receipt:
            reject('task_receipt_mismatch','task','任务收据不同')
        with self.lock:
            claim=Path(receipt.path).parent/'execution.claim'
            if receipt.artifact_id in self.attempted or claim.exists() or self.read(receipt).status!='pending':
                reject('duplicate_execution','task','已有执行记录，拒绝重复求解')
            self.attempted.add(receipt.artifact_id)
            try:write_new(claim,t.application_task_id.encode())
            except FileExistsError:reject('duplicate_execution','task','已有执行声明')
            except Exception as exc:return self._failure(receipt,'write_claim',exc)
        stage='preflight'
        try:
            item,snap,options=self._preflight(self.session(),t.saved_snapshot,latest=False)
            if item.document.model_dump_json()!=t.document_json or item.native!=t.native_input or (snap.snapshot_id,snap.scenario_id,snap.scenario_version,snap.input_schema_version)!=(t.snapshot_id,t.scenario_id,t.scenario_version,t.input_schema_version):
                reject('input_changed','snapshot','提交后快照绑定变化')
            if option_values(options)!=option_values(self._options(t)):
                reject('options_changed','execution_options','提交后预算/汇总限制变化')
            self._state(receipt,status='running',stage='model',snapshot_id=t.snapshot_id,options_sha256=t.saved_options.sha256)
            stage='model'
            from modules.module3_dispersion.router import route_module3
            result=route_module3(TRANSIENT,snap,execution_options=options)
            if result.run_status!='succeeded' or result.model_version!=TRANSIENT:reject('model_failed','result',str(result.run_status))
            stage='write_result';path=Path(receipt.path).parent/'result.json'
            raw=dumps(encoded(result.payload)).encode('utf-8');write_new(path,raw)
            self._result_readback(t,path)
            if path.read_bytes()!=raw:reject('result_changed','result','写后原生结果与求解成功载荷字节不一致')
            stage='register_result';reference=self._register(t,path)
            return self._state(receipt,status='succeeded',stage='complete',snapshot_id=t.snapshot_id,
                options_sha256=t.saved_options.sha256,result_reference=reference)
        except Exception as exc:return self._failure(receipt,stage,exc)

    def _failure(self,receipt:ArtifactRef,stage:str,exc:Exception)->TaskState:
        t=self.submission(receipt)
        failure=TaskState(application_task_id=receipt.artifact_id,submission_sha256=receipt.sha256,status='failed',stage=stage,updated_at=now(),
            snapshot_id=t.snapshot_id,options_sha256=t.saved_options.sha256,
            error_code=getattr(exc,'code',stage+'_failed'),error_message=str(exc),exception_type=type(exc).__name__)
        self.live_errors[receipt.artifact_id]=failure
        try:write_new(Path(receipt.path).parent/('failure-'+uuid4().hex+'.txt'),traceback.format_exc().encode('utf-8'))
        except OSError:pass
        try:
            failure=self._state(receipt,**{k:v for k,v in failure.model_dump().items() if k not in ('schema_version','application_task_id','submission_sha256','updated_at')})
        except Exception as err:
            failure=failure.model_copy(update={'stage':'state_persistence_failed','error_message':f'状态无法持久化；原失败{stage}: {exc}；写盘失败{type(err).__name__}: {err}；任务隔离不可重跑'})
        self.live_errors[receipt.artifact_id]=failure
        return failure

    def read(self,receipt:ArtifactRef)->TaskState:
        t=self.submission(receipt)
        if receipt.artifact_id in self.live_errors:return self.live_errors[receipt.artifact_id]
        state=TaskState.model_validate_json((Path(receipt.path).parent/'state.json').read_bytes())
        if state.application_task_id!=t.application_task_id or state.submission_sha256!=receipt.sha256 or state.options_sha256!=t.saved_options.sha256 or state.snapshot_id!=t.snapshot_id:
            reject('task_state_mismatch','task','状态与输入/选项绑定不一致')
        if state.status in ('pending','running') and t.application_task_id not in self.owned:
            claim=Path(receipt.path).parent/'execution.claim'
            try:
                registered=ArtifactRef.model_validate_json((self.root/('task-'+t.application_task_id+'.json')).read_bytes())
                reason=('孤立排队/执行记录：无claim' if not claim.exists() else 'claim身份不一致' if claim.read_bytes()!=t.application_task_id.encode() else '原进程状态无法确认')
                if registered!=receipt:reason='任务收据不一致'
            except (ValueError,OSError) as err:reason='任务/claim检查失败：'+str(err)
            return state.model_copy(update={'status':'failed','stage':'recovery_unverified','error_code':'process_contact_unverified','error_message':reason+'；隔离，不自动重跑或认定成功'})
        if state.status=='succeeded':
            ref=state.result_reference;w=self.session().document
            if ref is None or ref not in w.result_refs or ref.application_task_id!=t.application_task_id or ref.input_file.path!=t.native_input.path or ref.input_file.sha256!=t.native_input.sha256:
                reject('result_binding_mismatch','result','任务与登记引用不一致')
            if digest(Path(ref.path).read_bytes())!=ref.sha256:reject('result_changed','result','完整性检查未通过／不可查看：动态工件指纹变化；保留历史任务，禁止消费')
            self._options(t);self._result_readback(t,Path(ref.path))
            check=inspect_reference(w,ref)
            if check.code!='loader_missing':reject(check.code,'result','; '.join(check.reasons))
        return state
