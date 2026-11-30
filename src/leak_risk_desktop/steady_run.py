"""UI P1-2A v0.1: pinned steady snapshots, durable tasks and P0-B registration.

No physical formulas. Only execute() calls the frozen M3 router. A task is a
local, single-user run, not an engineering approval or a cancellation protocol.
"""
from __future__ import annotations
from dataclasses import fields,is_dataclass
from datetime import datetime
import json,math,os,tempfile,threading
from pathlib import Path
from typing import Any,Literal
from uuid import uuid4
from pydantic import StrictInt

from contracts.m3_input import M3InputSnapshot
from .workspace import Record,Text,ArtifactRef,WorkspaceSession,WorkspaceError,digest
from .scenario_workspace import ScenarioWorkspace,SavedItem,loads,dumps,STEADY
from .result_index import ResultReference,register_result,inspect_reference

VERSION='ui_p1_2a_v0.1.1'

def now()->str:return datetime.now().astimezone().isoformat()
def reject(code:str,field:str,message:str)->None:raise WorkspaceError(code,field,message)

class Submission(Record):
    """Immutable task input identity. All paths point at real saved artifacts."""
    schema_version: Literal['ui_steady_submission_v1.0']='ui_steady_submission_v1.0'
    application_task_id: Text
    submitted_at: Text
    workspace_path: Text
    workspace_id: Text
    project_id: Text
    scenario_id: Text
    scenario_version: StrictInt
    snapshot_id: Text
    model_version: Literal['gaussian_briggs_v1.1']='gaussian_briggs_v1.1'
    input_schema_version: Literal['m3_input_v1.0']='m3_input_v1.0'
    saved_snapshot: ArtifactRef
    native_input: ArtifactRef
    document_json: Text
    publication_json: Text

class TaskState(Record):
    """Success means result bytes, P0-B registration and disk readback passed."""
    schema_version: Literal['ui_steady_task_state_v1.0']='ui_steady_task_state_v1.0'
    application_task_id: Text
    submission_sha256: Text
    status: Literal['pending','running','succeeded','failed']
    stage: Text
    updated_at: Text
    native_run_id: str|None=None
    result_reference: ResultReference|None=None
    error_code: str|None=None
    error_message: str|None=None
    exception_type: str|None=None

def encoded(value:Any)->Any:
    """Lossless P0-B native JSON convention; preserve NaN masks, never zero."""
    import numpy as np
    if is_dataclass(value):return {f.name:encoded(getattr(value,f.name)) for f in fields(value)}
    if isinstance(value,np.ndarray):return encoded(value.tolist())
    if isinstance(value,np.generic):return encoded(value.item())
    if isinstance(value,(list,tuple)):return [encoded(x) for x in value]
    if isinstance(value,dict):return {k:encoded(v) for k,v in value.items()}
    if isinstance(value,float):
        if math.isnan(value):return {'nonfinite':'nan'}
        if not math.isfinite(value):reject('nonfinite_result','result','Infinity不能发布为成功结果')
    return value

def write_new(path:Path,raw:bytes)->None:
    with path.open('xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
    if path.read_bytes()!=raw:reject('artifact_readback','path',str(path))

class SteadyRunService:
    """Qt-free application service. Threads never read editing widgets.

    task-*.json are explicit submission receipts, not inferred result discovery.
    One saved snapshot can only be submitted once in this workspace. Retry must
    explicitly create/select a new immutable snapshot; a failed run isn't rerun
    on reopening. No hidden retries, overwrite, or cancellation success.
    """
    def __init__(self,workspace_path:Path|str):
        self.path=Path(workspace_path).resolve()
        self.root=self.path.parent/(self.path.stem+'.steady-runs')
        self.owned:set[str]=set();self.live_errors:dict[str,TaskState]={}
        self.attempted:set[str]=set() # a failed claim is still an attempt, never a retry
        self.lock=threading.Lock()

    def session(self)->WorkspaceSession:
        s=WorkspaceSession();s.open(self.path);return s

    def _preflight(self,session:WorkspaceSession,ref:ArtifactRef,*,latest:bool)->tuple[SavedItem,M3InputSnapshot]:
        if session.path!=self.path or session.readonly or session.dirty:reject('run_workspace_not_saved','workspace','仅可运行当前可写且已保存工作区')
        api=ScenarioWorkspace(session);item=api.load(ref)
        if item.kind!='snapshot':reject('persisted_snapshot_required','snapshot','请选择已持久化快照，不接受编辑文档或场景草稿')
        doc=item.document;s=doc.scenario
        if s.calculation_mode!=STEADY:reject('mode_not_enabled','calculation_mode','P1-2A只启用稳态高斯；其他模型只可创建快照')
        if doc.execution_configuration is not None:reject('execution_options_not_allowed','execution_options','稳态必须为null')
        if latest:
            for _,other,error in api.items():
                if error:reject('history_unverifiable','scenario_refs',error)
                if other.document.scenario.scenario_id==s.scenario_id and other.document.scenario.scenario_version>s.scenario_version:
                    reject('historical_revision','scenario_version','已有较新保存版本，请选择该版本的快照')
        check=api.validate(doc) # re-consume M1 DB + publication, M2 warnings and suitability
        if not check.can_snapshot:reject('run_preflight_failed','validation',dumps(check.__dict__))
        raw=Path(item.native.path).read_bytes()
        if digest(raw)!=item.native.sha256:reject('input_changed','snapshot','输入内容变化')
        snap=M3InputSnapshot.model_validate(loads(raw.decode('utf-8')))
        if snap.scenario_id!=s.scenario_id or snap.scenario_version!=s.scenario_version:
            reject('scenario_binding_mismatch','snapshot','快照版本与保存场景不同')
        return item,snap

    def submit(self,session:WorkspaceSession,ref:ArtifactRef,*,scenario_id:str,scenario_version:int)->ArtifactRef:
        """Commit pending task before starting worker; never constructs a snapshot."""
        if type(scenario_version) is not int:reject('version_type','scenario_version','版本必须是整数')
        if session.path!=self.path or session.dirty or session.readonly:reject('run_workspace_not_saved','workspace','先保存当前工作区')
        disk=self.session()
        if disk.document!=session.document:reject('workspace_conflict','workspace','磁盘工作区已变动，请重新打开')
        item,snap=self._preflight(disk,ref,latest=True)
        if (scenario_id,scenario_version)!=(snap.scenario_id,snap.scenario_version):reject('selected_version_mismatch','scenario_version','当前编辑版本与所选运行快照不同')
        with self.lock:
            self.root.mkdir(exist_ok=True)
            folder=self.root/ref.sha256
            try:folder.mkdir()
            except FileExistsError:reject('duplicate_submission','snapshot','此快照已有任务或提交记录；不会重复运行，请查看任务状态')
            task=Submission(application_task_id=uuid4().hex,submitted_at=now(),workspace_path=str(self.path),workspace_id=disk.document.workspace_id,project_id=disk.document.m1_project_id,
                scenario_id=snap.scenario_id,scenario_version=snap.scenario_version,snapshot_id=snap.snapshot_id,
                saved_snapshot=ref,native_input=item.native,document_json=item.document.model_dump_json(),publication_json=item.document.publication.model_dump_json())
            p=folder/'submission.json';write_new(p,task.model_dump_json(indent=2).encode('utf-8'))
            receipt=ArtifactRef(artifact_id=task.application_task_id,path=str(p),version=task.schema_version,sha256=digest(p.read_bytes()))
            self._state(receipt,status='pending',stage='queued')
            write_new(self.root/('task-'+task.application_task_id+'.json'),receipt.model_dump_json(indent=2).encode('utf-8'))
            self.owned.add(task.application_task_id)
            return receipt

    def submission(self,receipt:ArtifactRef)->Submission:
        p=Path(receipt.path).resolve()
        if p.name!='submission.json' or p.parent.parent!=self.root:reject('task_path','task','任务路径越界')
        raw=p.read_bytes()
        if digest(raw)!=receipt.sha256:reject('task_changed','task','任务绑定指纹变化')
        t=Submission.model_validate(loads(raw.decode()))
        w=self.session().document
        if t.application_task_id!=receipt.artifact_id or t.workspace_path!=str(self.path) or t.workspace_id!=w.workspace_id or t.project_id!=w.m1_project_id:
            reject('task_project_mismatch','task','任务项目身份不一致')
        return t

    def _state(self,ref:ArtifactRef,**updates:Any)->TaskState:
        p=Path(ref.path).parent/'state.json'
        state=TaskState(application_task_id=ref.artifact_id,submission_sha256=ref.sha256,updated_at=now(),**updates)
        raw=state.model_dump_json(indent=2).encode();tmp=None
        try:
            with tempfile.NamedTemporaryFile(dir=p.parent,prefix='.state-',delete=False) as f:
                tmp=Path(f.name);f.write(raw);f.flush();os.fsync(f.fileno())
            if TaskState.model_validate_json(tmp.read_bytes())!=state:raise ValueError('state readback')
            os.replace(tmp,p);tmp=None
            if TaskState.model_validate_json(p.read_bytes())!=state:raise ValueError('state readback')
        finally:
            if tmp is not None and tmp.exists():tmp.unlink() # only our own temporary file
        return state

    def _register(self,t:Submission,result_path:Path)->ResultReference:
        session=self.session();api=ScenarioWorkspace(session)
        item=api.load(t.saved_snapshot)
        if item.document.model_dump_json()!=t.document_json or item.native!=t.native_input:reject('input_changed','snapshot','运行绑定已变化')
        if not api.validate(item.document).can_snapshot:
            reject('registration_preflight_failed','publication','登记前重新校验来源、适用性和确认未通过')
        ref,inspection=register_result(session.document,kind='m3_steady',title=f'稳态高斯 {t.scenario_id} v{t.scenario_version}',input_path=t.native_input.path,result_path=str(result_path),
            expected_identity={'scenario_id':t.scenario_id,'scenario_version':str(t.scenario_version),'snapshot_id':t.snapshot_id,'model_version':t.model_version,'input_schema_version':t.input_schema_version})
        pub=item.document.publication
        ref=ref.model_copy(update={'application_task_id':t.application_task_id,'basis_publication':(('bundle_id',pub.bundle_id),('project_version',str(pub.project_version)),('payload_sha256',pub.payload_sha256))})
        if inspect_reference(session.document,ref).capability=='unavailable':reject('registration_failed','result','P0-B登记复验失败')
        session.revise(result_refs=(*session.document.result_refs,ref));session.save()
        again=self.session()
        if ref not in again.document.result_refs:reject('registration_readback','result','引用未回读')
        return ref

    def execute(self,receipt:ArtifactRef)->TaskState:
        """Worker only. Fixed saved input; the only solver call in this module."""
        if receipt.artifact_id not in self.owned:reject('task_not_submitted','task','只接受本进程已提交任务；重启不会自动重跑')
        t=self.submission(receipt)
        stored=ArtifactRef.model_validate_json((self.root/('task-'+receipt.artifact_id+'.json')).read_bytes())
        if stored!=receipt:reject('task_receipt_mismatch','task','提交收据不同')
        # Duplicate refusal must never overwrite the original task state.
        # Claim IO failures, unlike a duplicate, belong to this first attempt.
        with self.lock:
            claim=Path(receipt.path).parent/'execution.claim'
            if receipt.artifact_id in self.attempted or claim.exists() or self.read(receipt).status!='pending':
                reject('duplicate_execution','task','已有执行或失败记录；不再次调用模型')
            self.attempted.add(receipt.artifact_id)
            try:write_new(claim,t.application_task_id.encode())
            except FileExistsError:reject('duplicate_execution','task','已有执行声明；不再次调用模型')
            except Exception as exc:return self._failure(receipt,'write_claim',None,exc)
        stage='preflight';native_id=None
        try:
            item,snap=self._preflight(self.session(),t.saved_snapshot,latest=False)
            if item.document.model_dump_json()!=t.document_json or item.native!=t.native_input or (snap.snapshot_id,snap.scenario_id,snap.scenario_version,snap.input_schema_version)!=(t.snapshot_id,t.scenario_id,t.scenario_version,t.input_schema_version):
                reject('input_changed','snapshot','提交后快照绑定发生变化')
            self._state(receipt,status='running',stage='model')
            stage='model'
            from modules.module3_dispersion.router import route_module3
            result=route_module3(STEADY,snap,execution_options=None)
            native_id=result.payload.run_id
            if result.run_status!='succeeded' or result.model_version!=STEADY:reject('model_failed','result',str(result.run_status))
            stage='write_result'
            p=Path(receipt.path).parent/'result.json'
            write_new(p,dumps(encoded(result.payload)).encode('utf-8'))
            stage='register_result';ref=self._register(t,p)
            return self._state(receipt,status='succeeded',stage='complete',native_run_id=native_id,result_reference=ref)
        except Exception as exc:
            return self._failure(receipt,stage,native_id,exc)

    def _failure(self,receipt:ArtifactRef,stage:str,native_id:str|None,exc:Exception)->TaskState:
        """Keep the first attempt isolated, including any partial claim/result.

        Never delete/reuse its directory. Even total IO failure is visible in
        this session; a new process treats orphan queues as unverified failures.
        """
        import traceback
        failure=TaskState(application_task_id=receipt.artifact_id,submission_sha256=receipt.sha256,status='failed',stage=stage,updated_at=now(),native_run_id=native_id,
            error_code=getattr(exc,'code',stage+'_failed'),error_message=str(exc),exception_type=type(exc).__name__)
        self.live_errors[receipt.artifact_id]=failure
        try:write_new(Path(receipt.path).parent/('failure-'+uuid4().hex+'.txt'),traceback.format_exc().encode('utf-8'))
        except OSError:pass # original failure is retained even if no diagnostic file is writable
        try:
            failure=self._state(receipt,**{k:v for k,v in failure.model_dump().items() if k not in ('schema_version','application_task_id','submission_sha256','updated_at')})
        except Exception as persist_error:
            failure=failure.model_copy(update={'stage':'state_persistence_failed',
                'error_message':f'状态无法持久化；原失败阶段 {stage}：{exc}；状态写盘失败：{type(persist_error).__name__}: {persist_error}。本任务已隔离，不可重试覆盖。'})
        self.live_errors[receipt.artifact_id]=failure
        return failure

    def read(self,receipt:ArtifactRef)->TaskState:
        t=self.submission(receipt)
        if receipt.artifact_id in self.live_errors:return self.live_errors[receipt.artifact_id]
        state=TaskState.model_validate_json((Path(receipt.path).parent/'state.json').read_bytes())
        if state.application_task_id!=t.application_task_id or state.submission_sha256!=receipt.sha256:reject('task_state_mismatch','task','状态与提交绑定不同')
        if state.status in ('pending','running') and t.application_task_id not in self.owned:
            folder=Path(receipt.path).parent;claim=folder/'execution.claim'
            try:
                registered=ArtifactRef.model_validate_json((self.root/('task-'+t.application_task_id+'.json')).read_bytes())
                if registered!=receipt:raise ValueError('任务收据与提交不一致')
                if not claim.exists():reason='孤立排队/运行记录：execution.claim缺失，无法确认是否在执行前中断或写盘失败'
                elif claim.read_bytes()!=t.application_task_id.encode():reason='execution.claim内容与任务身份不一致，可能是不完整写入'
                else:reason='execution.claim与任务身份一致，但原进程状态无法确认'
            except (ValueError,OSError) as error:reason='任务/claim一致性检查失败：'+str(error)
            return state.model_copy(update={'status':'failed','stage':'recovery_unverified','error_code':'process_contact_unverified','error_message':reason+'；本任务已隔离，不可认定待运行或成功，不会自动重跑；请保留工件诊断'})
        if state.status=='succeeded':
            ref=state.result_reference;session=self.session()
            if ref is None or ref not in session.document.result_refs or ref.application_task_id!=t.application_task_id or ref.input_file.path!=t.native_input.path or ref.input_file.sha256!=t.native_input.sha256 or dict(ref.native_identity).get('run_id')!=state.native_run_id:
                reject('result_binding_mismatch','result','任务与结果登记不一致')
            check=inspect_reference(session.document,ref)
            if check.capability=='unavailable':reject(check.code,'result','; '.join(check.reasons))
        return state

    def tasks(self)->list[tuple[ArtifactRef,TaskState|None,str]]:
        rows=[]
        if not self.root.exists():return rows
        for p in sorted(self.root.glob('task-*.json')):
            try:
                ref=ArtifactRef.model_validate_json(p.read_bytes());rows.append((ref,self.read(ref),''))
            except (ValueError,OSError,TypeError) as e:
                rows.append((None,None,f'{p.name}: {e}'))
        return rows
