"""Existing artifacts only. No fixture invokes a physical solver."""
from pathlib import Path
import json
import sys
import pytest
from leak_risk_desktop.workspace import Workspace,WorkspaceSession,parse_workspace
from leak_risk_desktop.result_index import (register_result,inspect_reference,list_results,
    ResultReference,BrowseError,file_ref,sha)

ROOT=Path(__file__).resolve().parents[4]
R=ROOT/'04_计算与测试结果'
RAW=R/'53_模块6结果展示第一阶段_V0.1/样例原始模型结果'
VIEWS=R/'54_模块6人工展示验收修订_V0.1/展示样例_最终'
PUB=R/'46_D09空间效应发布与真实联调_V0.1/samples'

def workspace(project_id=None):return Workspace(workspace_id='P0B-TEST',name='只读开发验证',m1_project_id=project_id)
def steady(w=None):return register_result(w or workspace(),kind='m3_steady',title='现有稳态',input_path=str(RAW/'steady_input.json'),result_path=str(RAW/'steady_result.json'))
def write(p,d):p.write_text(json.dumps(d,ensure_ascii=False,allow_nan=False),encoding='utf-8');return str(p)

def test_p0b_restart_roundtrip_and_original_unchanged(tmp_path):
    paths=[RAW/'steady_input.json',RAW/'steady_result.json'];before=[p.read_bytes() for p in paths]
    session=WorkspaceSession();session.create('test');ref,state=steady(session.document)
    session.revise(result_refs=(ref,));session.save(tmp_path/'index.json')
    other=WorkspaceSession();other.open(session.path)
    assert other.document==session.document and isinstance(other.document.result_refs[0],ResultReference)
    assert inspect_reference(other.document,ref)==state
    assert before==[p.read_bytes() for p in paths]
    assert dict(ref.native_identity)['run_id']!=ref.application_task_id

@pytest.mark.parametrize('kind',['jet_fire','fireball','vce'])
def test_p0b_d09_real_publications_preserve_values(kind):
    p=PUB/kind;ref,s=register_result(workspace(),kind='m4_publication',title=kind,input_path=str(p/'input.json'),result_path=str(p/'publication_m4_effect_field_v1.0.json'))
    d=json.loads((p/'publication_m4_effect_field_v1.0.json').read_bytes())['dataset']
    assert [x.value for x in s.views[0].samples]==[v['value'] for v in d['values']]
    assert s.origin=='development_synthetic' and s.quality=='SCREENING_ONLY' and s.capability=='partial'
    assert dict(ref.native_identity)['event_id'] and dict(ref.native_identity)['publication_id']

def test_p0b_risk_real_input_hash_quality_and_unknown():
    q=json.loads((RAW/'risk_input.json').read_bytes());w=workspace(q['project_id'])
    ref,s=register_result(w,kind='m5_risk',title='风险',input_path=str(RAW/'risk_input.json'),result_path=str(RAW/'risk_result.json'))
    assert len(s.views)==2 and s.views[-1].display_id=='D5S'
    assert s.views[-1].trace.quality_status=='SCREENING_ONLY'
    assert len(s.views[0].samples)==9 and len(s.views[-1].fn_points)==1000
    assert sum(f>0 for n,f in s.views[-1].fn_points)==1
    assert not list_results(w.model_copy(update={'result_refs':(ref,)}))

@pytest.mark.parametrize('name,kind,stem',[
    ('D31_稳态H2S','m3_steady','steady'),('D5I_个人风险','m5_risk','risk'),('D5S_FN筛查','m5_risk','risk')])
def test_p0b_m6_exact_sources_and_manifest(name,kind,stem):
    d=VIEWS/name;inp=RAW/(stem+'_input.json');w=workspace(json.loads(inp.read_bytes()).get('project_id'))
    ref,s=register_result(w,kind='m6_display',title=name,input_path=str(inp),result_path=str(d/'view.json'),source_path=str(RAW/(stem+'_result.json')),source_kind=kind,manifest_path=str(d/'manifest.json'))
    assert s.capability=='partial' and s.metadata['manifest_verified']
    assert s.views[0].model_dump(mode='json')==json.loads((d/'view.json').read_bytes())
    if name=='D5I_个人风险':
        assert s.metadata['auxiliary_markers_status']=='unverified_metadata_only'
        assert any('不绘制' in reason for reason in s.reasons)

@pytest.mark.parametrize('kind',['jet_fire','fireball','vce'])
def test_p0b_m6_d4_exact_sources(kind):
    d=VIEWS/('D4_'+kind);p=PUB/kind
    ref,s=register_result(workspace(),kind='m6_display',title=kind,input_path=str(p/'input.json'),result_path=str(d/'view.json'),source_path=str(p/'publication_m4_effect_field_v1.0.json'),source_kind='m4_publication',manifest_path=str(d/'manifest.json'))
    assert s.views[0].metric==kind and s.capability=='partial'

@pytest.mark.parametrize('kind,stem',[('m3_dynamic','dynamic'),('m3_vce_link','linked')])
def test_p0b_no_native_loader_is_explicit(kind,stem):
    ref,s=register_result(workspace(),kind=kind,title=kind,input_path=str(RAW/(stem+'_input.json')),result_path=str(RAW/(stem+'_result.json')))
    assert s.capability=='unavailable' and s.code=='loader_missing' and not s.views

@pytest.mark.parametrize('change,code',[
    ({'workspace_id':'OTHER'},'project_mismatch'),({'project_id':'OTHER'},'project_mismatch'),
    ({'version':'wrong'},'contract_mismatch'),({'sha256':'0'*64},'content_changed'),
    ({'association':'native_project_verified'},'identity_mismatch')])
def test_p0b_reference_tampering_fails(change,code):
    ref,_=steady();s=inspect_reference(workspace(),ref.model_copy(update=change))
    assert s.capability=='unavailable' and s.code==code and not s.views

def test_p0b_missing_file_reasons(tmp_path):
    ref,_=steady();s=inspect_reference(workspace(),ref.model_copy(update={'path':str(tmp_path/'absent.json')}))
    assert s.code=='file_missing' and not s.views

def test_p0b_changed_input_and_rehashed_wrong_version(tmp_path):
    ref,_=steady();d=json.loads((RAW/'steady_input.json').read_bytes());d['scenario_version']+=1
    p=Path(write(tmp_path/'input.json',d))
    s=inspect_reference(workspace(),ref.model_copy(update={'input_file':file_ref(p)}))
    assert s.code=='identity_mismatch' and not s.views

@pytest.mark.parametrize('field,value',[('snapshot_id','OTHER'),('scenario_id','OTHER'),('input_schema_version','bad'),('run_status','failed'),('model_version','wrong')])
def test_p0b_wrong_identity_contract_and_failed_result(tmp_path,field,value):
    d=json.loads((RAW/'steady_result.json').read_bytes());d[field]=value
    with pytest.raises((ValueError,TypeError)):
        register_result(workspace(),kind='m3_steady',title='bad',input_path=str(RAW/'steady_input.json'),result_path=write(tmp_path/'bad.json',d))

def test_p0b_explicit_scene_expectation_does_not_override():
    with pytest.raises(BrowseError,match='scenario_version'):
        register_result(workspace(),kind='m3_steady',title='bad',input_path=str(RAW/'steady_input.json'),result_path=str(RAW/'steady_result.json'),expected_identity={'scenario_version':'999'})

def test_p0b_wrong_risk_project_rejected():
    with pytest.raises(BrowseError,match='项目'):
        register_result(workspace('OTHER'),kind='m5_risk',title='bad',input_path=str(RAW/'risk_input.json'),result_path=str(RAW/'risk_result.json'))

def test_p0b_filter_and_switch_no_cross_project():
    w=workspace();ref,_=steady(w);w=w.model_copy(update={'result_refs':(ref,)})
    assert len(list_results(w,lane='limited',query='SCN-TEST',kind='m3_steady'))==1
    assert not list_results(w,lane='limited',query='absent') and not list_results(w)
    changed=w.model_copy(update={'workspace_id':'OTHER'})
    assert list_results(changed,lane='limited')[0][1].code=='project_mismatch'
    assert not list_results(workspace('OTHER'),lane='limited')

def test_p0b_old_publication_selection_never_rebinds():
    from leak_risk_desktop.workspace import PublicationRef
    p=PublicationRef(bundle_id='A',project_id='P',project_version=1,payload_sha256='a'*64)
    p2=p.model_copy(update={'bundle_id':'B','project_version':2})
    w=workspace('P').model_copy(update={'m1_database':str(RAW/'not-opened.sqlite'),'publications':(p,p2),'selected_bundle_id':'A'})
    ref,s=steady(w);old=ref.model_dump_json()
    w=w.model_copy(update={'result_refs':(ref,),'selected_bundle_id':'B'})
    assert inspect_reference(w,ref)==s and ref.model_dump_json()==old
    assert dict(ref.native_identity)['scenario_version']=='1' and not ref.basis_publication

def test_p0b_no_execution_during_registration_browse_and_filter():
    calls=[]
    forbidden={'run_steady_gaussian_vce_link','publish_m4_effect_field','run_dispersion','route_module3','route_module4','calculate_risk_v13','collect_transient_plume_run','run_project_diagnostic_case','run_prepared_native_case','export_view'}
    def profile(frame,event,arg):
        if event=='call' and frame.f_code.co_name in forbidden:calls.append(frame.f_code.co_name)
    old=sys.getprofile();sys.setprofile(profile)
    try:
        ref,_=steady();w=workspace().model_copy(update={'result_refs':(ref,)})
        for _ in range(2):inspect_reference(w,ref);list_results(w,lane='limited');list_results(w,lane='limited',query='SCN')
        p=PUB/'vce';register_result(workspace(),kind='m4_publication',title='VCE',input_path=str(p/'input.json'),result_path=str(p/'publication_m4_effect_field_v1.0.json'))
    finally:sys.setprofile(old)
    assert calls==[]

def test_p0b_strict_reference_no_unknown_or_unsafe_json():
    from leak_risk_desktop.result_index import json_data
    ref,_=steady()
    for update in ({'quality':'FORMAL'},{'kind':'pool_fire'},{'path':'relative.json'}):
        with pytest.raises(ValueError):ref.model_copy(update=update)
    for raw in (b'{"x":NaN}',b'{"x":1,"x":2}'):
        with pytest.raises(ValueError):json_data(raw)

def test_p0b_legacy_refs_not_misrepresented():
    from leak_risk_desktop.workspace import ArtifactRef
    w=workspace().model_copy(update={'result_refs':(ArtifactRef(artifact_id='legacy',path=str(RAW/'steady_result.json'),version='old',sha256='0'*64),)})
    assert list_results(w,lane='limited')[0][1].code=='legacy_reference'

def test_p0b_m6_unbound_view_rejected():
    with pytest.raises(ValueError):
        register_result(workspace(),kind='m6_display',title='bad',input_path=str(RAW/'steady_input.json'),result_path=str(VIEWS/'D31_稳态H2S/view.json'))

def test_p0b_existing_degadis_is_metadata_only():
    d=R/'07_DEGADIS项目输入生成与单气相联调_V0.1'
    ref,s=register_result(workspace(),kind='degadis',title='DEGADIS',input_path=str(d/'诊断算例项目输入.json'),result_path=str(d/'端到端运行结果.json'))
    assert s.capability=='unavailable' and s.quality=='diagnostic_only' and not s.views
    assert dict(ref.native_identity)['run_ids']

@pytest.mark.parametrize('kind',['jet_fire','fireball','vce'])
def test_p0b_distance_only_does_not_infer_field(kind,tmp_path):
    p=PUB/kind;d=json.loads((p/'publication_m4_effect_field_v1.0.json').read_bytes())
    path=write(tmp_path/'radius.json',json.loads(d['upstream_result_json']))
    ref,s=register_result(workspace(),kind='m4_distances',title='距离',input_path=str(p/'input.json'),result_path=path,crs_definition=d['dataset']['grid']['crs_definition'])
    assert s.capability=='partial' and len(s.views[0].table)==3 and not s.views[0].samples

@pytest.mark.parametrize('damage',['value','coordinate','manifest','outside','failed','origin','fingerprint_role'])
def test_p0b_m6_mutations_never_make_available(damage,tmp_path):
    view=json.loads((VIEWS/'D31_稳态H2S/view.json').read_bytes())
    if damage=='value':view['samples'][-1]['value']=123.0
    if damage=='coordinate':view['trace']['crs_definition']='FORGED'
    if damage=='origin':view['trace']['origin']='engineering_approved'
    if damage=='fingerprint_role':
        first,second=view['trace']['fingerprints'][:2]
        first['role'],second['role']=second['role'],first['role']
    write(tmp_path/'view.json',view)
    # Small attack fixture, not copies of historical PNGs/artifacts.
    names=['details.html','display.png','display_diagnostics.json','samples.csv','series.csv','fn.csv','table.csv','sampled_arrivals.json']
    for name in names:(tmp_path/name).write_bytes(b'test-only')
    files={name:sha((tmp_path/name).read_bytes()) for name in [*names,'view.json']}
    if damage=='manifest':files['view.json']='0'*64
    if damage=='outside':files['../outside']='0'*64
    write(tmp_path/'manifest.json',dict(status='failed' if damage=='failed' else 'complete',null_token='NULL',files=files))
    with pytest.raises((ValueError,OSError)):
        register_result(workspace(),kind='m6_display',title='攻击',input_path=str(RAW/'steady_input.json'),result_path=str(tmp_path/'view.json'),source_path=str(RAW/'steady_result.json'),source_kind='m3_steady',manifest_path=str(tmp_path/'manifest.json'))

def test_p0b_d09_ground_domain_cannot_be_bypassed(tmp_path):
    from contracts.m4_effect_field import field_digest
    from modules.module5_risk.contracts import ConsequenceDataset
    d=json.loads((PUB/'jet_fire/publication_m4_effect_field_v1.0.json').read_bytes())
    inp=json.loads(d['input_snapshot_json']);inp['source_z_m']=100
    write(tmp_path/'input.json',inp)
    # Mismatch alone is sufficient: UI cannot discard the full envelope.
    with pytest.raises(ValueError):register_result(workspace(),kind='m4_publication',title='bad',input_path=str(tmp_path/'input.json'),result_path=str(PUB/'jet_fire/publication_m4_effect_field_v1.0.json'))

def test_p0b_m5_failed_result_does_not_show_success(tmp_path):
    d=json.loads((RAW/'risk_result.json').read_bytes());d['execution_status']='failed'
    q=json.loads((RAW/'risk_input.json').read_bytes())
    with pytest.raises(ValueError):register_result(workspace(q['project_id']),kind='m5_risk',title='bad',input_path=str(RAW/'risk_input.json'),result_path=write(tmp_path/'failed.json',d))
