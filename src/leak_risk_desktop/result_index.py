"""P0-B readonly artifact boundary. No solver, publisher, export or directory discovery.

File hashes are integrity checks, not signatures or engineering approval. Identity
is re-derived on every access. Native IDs remain separate from UI task IDs.
"""
from __future__ import annotations
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
from typing import Annotated, Literal, Any
from uuid import uuid4
from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

Text=Annotated[str,StringConstraints(strict=True,min_length=1)]
Hash=Annotated[str,StringConstraints(strict=True,pattern='^[0-9a-f]{64}$')]
Kind=Literal['m3_steady','m3_dynamic','degadis','m3_vce_link','m4_publication','m4_distances','m5_risk','m6_display']
LABELS={'m3_steady':'M3 稳态H₂S节点','m3_dynamic':'M3 动态烟羽（元数据）','degadis':'M3 DEGADIS（诊断元数据）','m3_vce_link':'M3→VCE（元数据）','m4_publication':'M4 D09离散效应','m4_distances':'M4 阈值距离','m5_risk':'M5 V1.3风险','m6_display':'M6 已发布展示'}

class BrowseError(ValueError):
    def __init__(self,code: str,message: str):self.code=code;super().__init__(message)

class Immutable(BaseModel):
    model_config=ConfigDict(frozen=True,extra='forbid',revalidate_instances='always',allow_inf_nan=False)
    def model_copy(self,*,update=None,deep=False):
        data=self.model_dump();data.update(update or {});return type(self).model_validate(data)

class FileRef(Immutable):
    path: Text
    sha256: Hash
    @model_validator(mode='after')
    def absolute(self):
        if not Path(self.path).is_absolute():raise ValueError('必须指定绝对工件路径')
        return self

class ResultReference(Immutable):
    """Application index only; associations absent upstream are explicitly unverified."""
    reference_schema: Literal['ui_result_reference_v1.0']='ui_result_reference_v1.0'
    artifact_id: Text
    application_task_id: Text
    workspace_id: Text
    project_id: Text | None
    kind: Kind
    title: Text
    path: Text
    sha256: Hash
    version: Text
    input_file: FileRef
    source_result: FileRef | None=None
    source_kind: Kind | None=None
    manifest: FileRef | None=None
    native_identity: tuple[tuple[Text,Text],...]
    basis_publication: tuple[tuple[Text,Text],...]=()
    association: Literal['native_project_verified','explicit_workspace_association']
    crs_definition: Text | None=None
    @model_validator(mode='after')
    def check(self):
        FileRef(path=self.path,sha256=self.sha256)
        for rows in (self.native_identity,self.basis_publication):
            if len(dict(rows))!=len(rows):raise ValueError('重复身份字段')
        if self.kind=='m6_display' and (self.source_result is None or self.source_kind in (None,'m6_display') or self.manifest is None):raise ValueError('M6须明确原输入、原结果类型/路径和导出Manifest')
        return self

@dataclass(frozen=True)
class Inspection:
    capability: str
    code: str
    reasons: tuple[str,...]
    identity: tuple[tuple[str,str],...]=()
    original_status: str='未验证'
    quality: str='NOT_JUDGED'
    origin: str='unknown'
    views: tuple[Any,...]=()
    metadata: dict[str,Any]=field(default_factory=dict)
    # P0-B does not certify engineering datasets. These results stay in the
    # explicitly labelled limited/development lane even when runtime succeeds.
    lane: str='limited'

def sha(raw: bytes)->str:return hashlib.sha256(raw).hexdigest()
def json_data(raw: bytes):
    def pairs(items):
        d={}
        for k,v in items:
            if k in d:raise BrowseError('contract_mismatch','重复JSON字段: '+k)
            d[k]=v
        return d
    def bad(x):raise BrowseError('contract_mismatch','非法JSON常数: '+x)
    return json.loads(raw.decode('utf-8'),object_pairs_hook=pairs,parse_constant=bad)
def file_ref(path: str|Path)->FileRef:
    p=Path(path).resolve();return FileRef(path=str(p),sha256=sha(p.read_bytes()))
def read(ref: FileRef)->bytes:
    raw=Path(ref.path).read_bytes()
    if sha(raw)!=ref.sha256:raise BrowseError('content_changed','工件内容指纹变化: '+ref.path)
    return raw
def require(condition,code,message):
    if not condition:raise BrowseError(code,message)
def identity(**values):return tuple(sorted((k,str(v)) for k,v in values.items() if v is not None))

def _steady(data):
    """Explicit JSON projection of the frozen dataclass; no arbitrary object loading."""
    from dataclasses import fields
    import numpy as np
    from modules.module3_dispersion.results import DispersionResult,WarningMessage
    require(set(data)=={f.name for f in fields(DispersionResult)},'contract_mismatch','稳态原生JSON字段集合不一致')
    d=dict(data)
    names=('x_global_m','y_global_m','x_downwind_m','y_crosswind_m','mixture_concentration_kg_m3','component_concentration_kg_m3','component_concentration_mg_m3','component_concentration_ppmv')
    def numeric(x):
        if isinstance(x,list):return [numeric(y) for y in x]
        if x=={'nonfinite':'nan'}:return float('nan')
        require(type(x) in (int,float),'contract_mismatch','矩阵含非数值类型')
        return x
    for k in names:d[k]=np.array(numeric(d[k]),dtype=float)
    d['applicability_flag']=np.array(d['applicability_flag']);d['component_ids']=tuple(d['component_ids'])
    d['warnings']=tuple(WarningMessage(**w) for w in d['warnings'])
    shape=d['x_global_m'].shape
    require(len(shape)==2,'contract_mismatch','矩阵必须为[Ny,Nx]')
    for k in names:
        require(d[k].shape==((len(d['component_ids']),*shape) if k.startswith('component_') else shape),'contract_mismatch','矩阵形状不一致: '+k)
    return DispersionResult(**d)

def _load(kind: str, raw_input: bytes, raw_result: bytes, crs: str|None)->Inspection:
    from modules.module6_visualization import adapters as a
    s=json_data(raw_input);r=json_data(raw_result)
    if kind=='m3_steady':
        from contracts.m3_input import M3InputSnapshot
        snap=M3InputSnapshot.model_validate(s);result=_steady(r)
        require(result.run_status=='succeeded','run_failed','稳态运行未成功')
        view=a.adapt_steady_h2s(result,snap,input_bytes=raw_input,unit='kg/m³')
        ids=identity(scenario_id=snap.scenario_id,scenario_version=snap.scenario_version,snapshot_id=snap.snapshot_id,run_id=result.run_id,model_version=result.model_version,input_schema_version=result.input_schema_version,result_contract='DispersionResult')
        return Inspection('partial','quality_limited',('只读H₂S kg/m³原始节点；无正式伤害阈值；来源未获工程资格证明。','原合同未保存项目/发布包ID，工作区关联不构成后台归属证明；原输入版本不会跟随顶部选择变化。'),ids,'succeeded',view.trace.quality_status,view.trace.origin,(view,),{'source_data_versions':s['source_data_versions'],'coordinate_system':s['coordinate_system']})
    if kind=='m4_publication':
        from modules.module5_risk.publication_boundary import read_verified_publication
        pub=read_verified_publication(r)
        require(json_data(pub.input_snapshot_json.encode())==s,'input_mismatch','原输入与发布信封嵌入输入不同')
        d=pub.dataset;t=d.m4_publication_trace
        require(d.execution_status=='succeeded','run_failed','M4运行未成功')
        view=a.adapt_m4_publication(pub)
        ids=identity(scenario_id=d.source_scenario_id,event_id=t.physical_event_id,model_variant_id=t.model_variant_id,publication_id=t.publication_id,run_id=d.source_run_id,model_version=d.model_version,input_schema_version=d.source_schema_version,result_contract=pub.schema_version)
        return Inspection('partial','quality_limited',('D09限定地面支持域；离散效应点不是连续二维伤害场；未提供后台项目/场景版本绑定。',),ids,d.execution_status,d.quality_status,t.input_data_origin,(view,))
    if kind=='m4_distances':
        from modules.module4_fire_explosion.contracts import JetFireInputSnapshot,JetFireResult,FireballInputSnapshot,FireballResult,VceInputSnapshot,VceResult
        pairs={'m4_jet_fire_input_v1.0':(JetFireInputSnapshot,JetFireResult),'m4_fireball_input_v1.0':(FireballInputSnapshot,FireballResult),'m4_vce_input_v1.0':(VceInputSnapshot,VceResult)}
        pairs.update({'m4_jet_fire_input_v1.1':(JetFireInputSnapshot,JetFireResult),'m4_fireball_input_v1.1':(FireballInputSnapshot,FireballResult)})
        schema=s.get('input_schema_version',s.get('schema_version'))
        require(schema in pairs,'contract_mismatch','未知M4输入合同')
        sc,rc=pairs[schema];snap=sc.model_validate(s);res=rc.model_validate(r)
        require(crs is not None,'coordinate_missing','独立M4阈值结果没有坐标系字段；须明确登记原坐标依据')
        view=a.adapt_m4_distances(snap,res,crs_definition=crs,origin='unverified_external_context')
        return Inspection('partial','quality_limited',('仅阈值距离表；坐标依据由调用方明确登记，未证明工程来源。',),identity(scenario_id=snap.scenario_id,model_version=res.model_version,input_schema_version=schema,result_contract=rc.__name__),'succeeded','NOT_JUDGED','unknown',(view,))
    if kind=='m5_risk':
        from modules.module5_risk.phase2_contracts import RiskRequestV13,RiskResultV13
        from modules.module5_risk.publication_boundary import verified_request_publications
        request=RiskRequestV13.model_validate(s);result=RiskResultV13.model_validate(r)
        verified_request_publications(request)
        require(result.execution_status=='succeeded','run_failed','风险运行失败/被阻断；不展示为可用结果')
        views=tuple(a.adapt_risk(result,request,kind='D5I',height_m=z) for z in sorted({p.evaluation_height_m for p in request.risk_grid.points}))+(a.adapt_risk(result,request,kind='D5S'),)
        ids=identity(project_id=request.project_id,run_id=result.calculation_run_id,model_version=result.implementation_version,input_schema_version=request.schema_version,result_contract=result.schema_version,scenario_ids='|'.join(views[0].trace.scenario_ids))
        return Inspection('partial','quality_limited',('社会风险仍为筛查；未知值不补零；个人风险质量以原始结果为准，不由UI升级。',),ids,result.execution_status,str(result.ir_quality_status),'risk_inputs_not_engineering_approval',views)
    if kind=='m3_dynamic':
        from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
        snap=GaussianTransientPlumeInputSnapshot.model_validate(s)
        if set(r)=={'frames','receptor_time_series','summary'}:q=r['summary']
        else:
            # Controlled-export run_summary.json can be indexed as metadata,
            # never confused with a complete validated concentration collection.
            from dataclasses import fields
            from modules.module3_dispersion.gaussian_transient_plume.dynamic_results import DynamicRunSummary
            require(set(r)=={f.name for f in fields(DynamicRunSummary)},'contract_mismatch','不是DynamicRunCollection或受控导出运行摘要')
            q=r
        require(q['snapshot_id']==snap.snapshot_id and q['model_version']==snap.model_version and q['input_schema_version']==snap.input_schema_version,'input_mismatch','动态摘要与原输入身份不一致')
        ids=identity(snapshot_id=snap.snapshot_id,scenario_id=s.get('scenario_id'),scenario_version=s.get('scenario_version'),model_version=snap.model_version,input_schema_version=snap.input_schema_version,result_contract='DynamicRunCollection')
        return Inspection('unavailable','loader_missing',('原生动态集合没有冻结完整JSON反序列化入口；摘要已绑定，不认可帧数值或成功资格，不作时高近邻替代。',),ids,metadata={'summary':q})
    if kind=='degadis':
        from modules.module3_dispersion.degadis.project_input import DiagnosticProjectInput
        snap=DiagnosticProjectInput.from_dict(s)
        if r.get('task_version')=='DEGADIS_project_input_single_phase_integration_v0.1':
            require(r['project_input']==s and r['diagnostic_only'] is True,'input_mismatch','诊断成果包原输入不一致')
            runs=r['controlled_runs']
            require(bool(runs) and len(r['controlled_run_ids'])==len(runs),'contract_mismatch','诊断运行清单缺失')
            for run in runs:
                require(run['project_input']==s and run['workflow_version']=='degadis_project_diagnostic_workflow_v0.1','input_mismatch','诊断受控运行输入/版本不一致')
                require(run['status']=='succeeded','run_failed','诊断受控运行未成功')
            ids=identity(case_id=snap.case_id,trace_id=snap.trace_id,run_ids='|'.join(r['controlled_run_ids']),model_version='degadis_diagnostic_v0.1.2',input_schema_version='DiagnosticProjectInput',result_contract=r['task_version'])
            return Inspection('unavailable','loader_missing',('历史诊断包绑定已核对；无正式二维结果读取合同，不认可二维展示或工程资格。',),ids,'succeeded','diagnostic_only','diagnostic_only',metadata={'claims':r['claims']})
        require(r['project_input']==s and r['workflow_version']=='degadis_project_diagnostic_workflow_v0.1','input_mismatch','DEGADIS输入/工作流不匹配')
        require(r['status']=='succeeded','run_failed','DEGADIS运行未成功')
        ids=identity(case_id=snap.case_id,trace_id=snap.trace_id,model_version='degadis_diagnostic_v0.1.2',input_schema_version='DiagnosticProjectInput',result_contract=r['workflow_version'])
        return Inspection('unavailable','loader_missing',('仅登记诊断运行元数据；无正式二维结果合同和M6 DEGADIS适配器。',),ids,str(r['status']),metadata={'workflow_version':r['workflow_version'],'errors':r['errors']})
    if kind=='m3_vce_link':
        from contracts.m3_input import M3InputSnapshot
        snap=M3InputSnapshot.model_validate(s)
        q=r['summary']
        require(q['source_snapshot_id']==snap.snapshot_id and q['source_scenario_id']==snap.scenario_id and q['source_model_version']=='gaussian_briggs_v1.1' and q['source_input_schema_version']==snap.input_schema_version,'input_mismatch','联动摘要来源不匹配')
        return Inspection('unavailable','loader_missing',('联动原生JSON无完整只读加载合同；不调用联动计算补造结果。',),identity(scenario_id=snap.scenario_id,scenario_version=snap.scenario_version,snapshot_id=snap.snapshot_id,run_id=q['source_run_id'],link_version=q['link_version'],model_version='gaussian_briggs_v1.1',input_schema_version=snap.input_schema_version,result_contract='M3VceLinkResult'),metadata={'result_keys':sorted(r),'summary':q})
    raise BrowseError('contract_mismatch','不在结果白名单中')

def _manifest(ref: FileRef, view_path: str)->dict:
    m=json_data(read(ref));root=Path(ref.path).parent.resolve()
    require(m.get('status')=='complete','run_failed','M6导出未完成')
    require(m.get('null_token')=='NULL' and isinstance(m.get('files'),dict),'contract_mismatch','M6导出Manifest格式错误')
    required={'view.json','display.png','details.html','samples.csv','series.csv','fn.csv','table.csv','display_diagnostics.json','sampled_arrivals.json'}
    require(required<=set(m['files']),'contract_mismatch','M6导出Manifest缺少完整工件')
    require(Path(view_path).resolve()==root/'view.json','input_mismatch','Manifest不属于指定view.json')
    for name,h in m['files'].items():
        p=(root/name).resolve()
        require(p.parent==root,'contract_mismatch','禁止Manifest路径越界')
        read(FileRef(path=str(p),sha256=h))
    return m

def _inspect(ref: ResultReference)->Inspection:
    raw=read(FileRef(path=ref.path,sha256=ref.sha256));inp=read(ref.input_file)
    if ref.kind!='m6_display':return _load(ref.kind,inp,raw,ref.crs_definition)
    from modules.module6_visualization.contracts import DisplayView
    from modules.module6_visualization.adapters import digest
    _manifest(ref.manifest,ref.path)
    view=DisplayView.model_validate(json_data(raw));source=read(ref.source_result)
    native=_load(ref.source_kind,inp,source,ref.crs_definition)
    ids=identity(**dict(native.identity),display_id=view.display_id,display_schema=view.schema_version)
    if not native.views:return Inspection('unavailable','loader_missing',native.reasons+view.reasons,ids,metadata={'trace':view.trace.model_dump(mode='json'),'original_display_capability':view.capability,'original_display_reasons':view.reasons})
    candidates=[v for v in native.views if (v.display_id,v.height_m,v.time_s,v.unit,v.metric)==(view.display_id,view.height_m,view.time_s,view.unit,view.metric)]
    # D31 default display unit is mg/m³; construct only a read-only unit selection.
    if not candidates and ref.source_kind=='m3_steady':
        from contracts.m3_input import M3InputSnapshot
        from modules.module6_visualization.adapters import adapt_steady_h2s
        v=adapt_steady_h2s(_steady(json_data(source)),M3InputSnapshot.model_validate(json_data(inp)),input_bytes=inp,unit=view.unit)
        candidates=[v] if (v.display_id,v.height_m,v.time_s)==(view.display_id,view.height_m,view.time_s) else []
    require(len(candidates)==1,'input_mismatch','展示时间/高度/单位/受体无精确原结果对应')
    v=candidates[0]
    for name in ('samples','series','fn_points','table','receptor_id','receptor_xyz_m','m4_distance_reference'):
        require(getattr(v,name)==getattr(view,name),'content_mismatch','展示数据与原结果不一致: '+name)
    for name in ('scenario_ids','run_id','model_version','input_version','source_version','quality_status','crs_definition','origin','warnings'):
        require(getattr(v.trace,name)==getattr(view.trace,name),'identity_mismatch','展示追溯不一致: '+name)
    # Export views sometimes fingerprint normalized native input bytes, rather
    # than pretty-printed JSON. Both representations are explicitly checked.
    allowed={f.role:{f.sha256_value} for f in v.trace.fingerprints}
    if ref.source_kind=='m3_steady':
        from contracts.m3_input import M3InputSnapshot
        snapshot=M3InputSnapshot.model_validate(json_data(inp))
        allowed['input'].add(sha(snapshot.model_dump_json().encode()))
        # Additive V210 source facts are absent from frozen V1.0 inputs.  Rebuild
        # the exact historical compact representation so published M6 views
        # retain their original trace fingerprint without rewriting artifacts.
        legacy=snapshot.model_dump(mode='json')
        for key in ('release_area_m2','release_diameter_m','gas_temperature_k',
                    'release_duration_s','surface_roughness_length_m'):
            if key not in json_data(inp):legacy.pop(key,None)
        allowed['input'].add(sha(json.dumps(legacy,ensure_ascii=False,separators=(',',':')).encode()))
    require(len(view.trace.fingerprints)==len(allowed) and {f.role for f in view.trace.fingerprints}==set(allowed) and all(f.sha256_value in allowed[f.role] for f in view.trace.fingerprints),'input_mismatch','M6原生来源指纹或角色绑定无法核实')
    # M6 may add explicitly sourced locating markers absent from a physical
    # result. Keep these as published metadata, never as verified engineering
    # locations or affected targets. They are not drawn by this browser.
    extra_markers=view.markers!=v.markers
    marker_reason=('附加定位标记仅通过原展示合同校验，未核实工程来源；本浏览器不绘制或据此判断受影响目标。',) if extra_markers else ()
    return Inspection('partial' if native.capability!='available' or view.capability!='available' else 'available','quality_limited',native.reasons+view.reasons+marker_reason,ids,native.original_status,view.trace.quality_status,view.trace.origin,(view,),{'manifest_verified':True,'auxiliary_markers_status':'unverified_metadata_only' if extra_markers else 'matches_source'})

def inspect_reference(workspace,ref: ResultReference)->Inspection:
    """No trust cache. Missing/changed/failed records retain reasons, not data."""
    try:
        ref=ResultReference.model_validate(ref.model_dump())
        require(ref.workspace_id==workspace.workspace_id,'project_mismatch','引用属于另一个工作区')
        require(ref.project_id==workspace.m1_project_id,'project_mismatch','M1项目绑定不一致')
        result=_inspect(ref)
        require(result.identity==ref.native_identity,'identity_mismatch','场景/版本/模型/合同/原始运行标识不一致')
        require(dict(result.identity).get('result_contract')==ref.version,'contract_mismatch','结果合同版本不一致')
        native_project=dict(result.identity).get('project_id')
        if native_project:require(native_project==workspace.m1_project_id,'project_mismatch','原结果项目与工作区M1项目不符')
        expected='native_project_verified' if native_project else 'explicit_workspace_association'
        require(ref.association==expected,'identity_mismatch','项目归属证据级别被篡改')
        if ref.basis_publication:
            p=dict(ref.basis_publication)
            require(any(str(x.project_version)==p.get('project_version') and x.bundle_id==p.get('bundle_id') and x.payload_sha256==p.get('payload_sha256') for x in workspace.publications),'publication_mismatch','原发布版本引用不再存在；不会改绑当前顶部版本')
        return result
    except (OSError,ValueError,TypeError,KeyError,AttributeError) as e:
        code='file_missing' if isinstance(e,FileNotFoundError) else getattr(e,'code','contract_mismatch')
        return Inspection('unavailable',code,(str(e),))

def register_result(workspace,*,kind: Kind,title: str,input_path: str,result_path: str,
                    source_path: str|None=None,source_kind: Kind|None=None,
                    manifest_path: str|None=None,crs_definition: str|None=None,
                    expected_identity: dict[str,str]|None=None)->tuple[ResultReference,Inspection]:
    """Explicit file registration; never assigns current publication as historic basis.

    A result lacking embedded publication identity remains explicitly unbound.
    Caller expectations can reject an incorrect scenario/version, never override it.
    """
    inp=file_ref(input_path);out=file_ref(result_path)
    ref=ResultReference(artifact_id=uuid4().hex,application_task_id=uuid4().hex,
        workspace_id=workspace.workspace_id,project_id=workspace.m1_project_id,kind=kind,title=title,
        path=out.path,sha256=out.sha256,version='pending',input_file=inp,
        source_result=file_ref(source_path) if source_path else None,source_kind=source_kind,
        manifest=file_ref(manifest_path) if manifest_path else None,native_identity=(),
        association='explicit_workspace_association',crs_definition=crs_definition)
    result=_inspect(ref);ids=dict(result.identity)
    for k,v in (expected_identity or {}).items():require(ids.get(k)==v,'identity_mismatch','指定的场景/版本/事件与原工件不一致: '+k)
    if ids.get('project_id'):require(ids['project_id']==workspace.m1_project_id,'project_mismatch','原结果项目与工作区M1项目不符')
    ref=ref.model_copy(update={'native_identity':result.identity,'version':ids['result_contract'],
        'association':'native_project_verified' if ids.get('project_id') else 'explicit_workspace_association'})
    # Every byte is re-read before the reference is accepted, preventing a stale
    # acquisition from being persisted as verified.
    checked=inspect_reference(workspace,ref)
    require(checked.code in ('quality_limited','loader_missing'),checked.code,'登记复核失败: '+'; '.join(checked.reasons))
    return ref,checked

def list_results(workspace,*,query: str='',kind: str='',lane: str='ordinary'):
    rows=[]
    if workspace is None:return rows
    for ref in workspace.result_refs:
        if not isinstance(ref,ResultReference):
            if lane=='limited':rows.append((ref,Inspection('unavailable','legacy_reference',('P0-A占位引用没有原输入/合同/身份绑定，须显式重新登记。',))))
            continue
        state=inspect_reference(workspace,ref)
        if kind and ref.kind!=kind:continue
        if lane!=state.lane:continue
        text=' '.join([ref.title,ref.workspace_id,ref.project_id or '',*(v for k,v in ref.native_identity)])
        if query.casefold() not in text.casefold():continue
        rows.append((ref,state))
    return rows
