import copy
from types import SimpleNamespace
import pytest
from modules.module5_risk.scenario_frequency import evaluate,fields
from modules.module5_risk.independent_grid import RiskGridConfig
from modules.module5_risk.v14 import calculate_risk_v14
from leak_risk_desktop.risk_page import RiskEvaluationPage
from leak_risk_desktop.risk_workspace import build_request
from leak_risk_desktop.risk_sources import current_sources,source_notice


def row(kind='vce',**kw):
    return dict(kind=kind,task='1'*32,frequency=1e-5,weather_probability=1,wind_probability=1,
                immediate_probability=.2,delayed_probability=.25,conditional_delayed_probability=.25,exposure_s=600,**kw)


@pytest.mark.parametrize('kind,fs,expected',[
    ('vce',1e-5,2e-6),('jet_fire',2.5e-6,5e-7),('fireball',1e-6,2e-7),('toxic_dispersion',1.332375e-5,7.99425e-6)])
def test_document_frequencies(kind,fs,expected):
    r=row(kind);r['frequency']=fs
    assert evaluate(r)[2]==pytest.approx(expected,rel=1e-14)


@pytest.mark.parametrize('value',['',None,-.1,1.1,float('nan'),float('inf'),True])
def test_invalid_probability(value):
    r=row();r['delayed_probability']=value
    with pytest.raises(ValueError,match='延迟点火概率'):evaluate(r)


def test_zero_and_hidden_fields():
    for kind in ('jet_fire','fireball'):
        r=row(kind);r['delayed_probability']='not a number'
        assert evaluate(r)[2]==pytest.approx(2e-6)
        r['immediate_probability']=0
        assert evaluate(r)[2]==0
    r=row();r.pop('weather_probability');r['probability']=.2
    with pytest.raises(ValueError,match='天气概率'):evaluate(r)


class Runs:
    def __init__(self,tmp_path,datasets):
        self.root=tmp_path;self.owner='TEST';self.records={};self.datasets=datasets
        for i,(task,dataset) in enumerate(datasets.items()):
            (tmp_path/task).mkdir();(tmp_path/task/'dataset.json').write_text('{}')
            self.records[task]=(dict(kind='m3' if dataset.consequence_type=='toxic_dispersion' else 'm4',
                model='gaussian_briggs_v1.1' if dataset.consequence_type=='toxic_dispersion' else dataset.consequence_type,
                inputs=dict(scenario_id=dataset.source_scenario_id,source_x_m=0,source_y_m=0,source_z_m=0),metadata=dict(name='same name',region_id='R',region_version=1),created_at=str(i)),dict(status='succeeded'))
    def list(self):return [(k,*v) for k,v in self.records.items()]
    def read(self,t):return self.records[t]
    def request(self,t):return self.read(t)[0]
    def dataset(self,t):return self.datasets[t]
    def session(self):return None


@pytest.fixture(autouse=True)
def synthetic_base_context(monkeypatch):
    monkeypatch.setattr('leak_risk_desktop.base_data_freshness.stale_base_reason',lambda session,request:'')
    # This unit factory predates M1 snapshot refresh (V155). Supply a labelled
    # empty synthetic region; real M1 population remains covered by UI tests.
    context=SimpleNamespace(region_id='R',version=1,targets=[],populations=[])
    monkeypatch.setattr('leak_risk_desktop.m6_gis_data.M1SpatialReader',lambda _:SimpleNamespace(list_regions=lambda:[('R','R','ok')],load=lambda _:context))
    monkeypatch.setattr('leak_risk_desktop.fire_adapter.FireSceneStore',lambda _:SimpleNamespace(items=lambda:[]))
    monkeypatch.setattr('leak_risk_desktop.trial_workspace.TrialScenarioWorkspace',lambda _:SimpleNamespace(items=lambda:[]))


@pytest.mark.parametrize('overlay_enabled',[False,True])
@pytest.mark.parametrize('kind',['jet_fire','fireball','vce','toxic_dispersion'])
def test_actual_request_and_calculation_uses_shared_frequency(tmp_path,make_v13,kind,monkeypatch,overlay_enabled):
    from common import feature_flags
    from services.event_overlay import FrequencyBasis
    from leak_risk_desktop import risk_workspace
    monkeypatch.setattr(feature_flags,'EVENT_OVERLAY',overlay_enabled)
    assert risk_workspace.FrequencyBasis is FrequencyBasis
    base=make_v13(kind);d=base.datasets[0];r=row(kind);runs=Runs(tmp_path,{r['task']:d})
    config=RiskGridConfig(grid_id='G',revision=1,project_id='TEST',region_id='R',region_version=1,
        crs_definition=d.grid.crs_definition,xmin=-50,xmax=150,ymin=-50,ymax=50,dx=100,dy=100,height_m=0,confirmed=True)
    profile=dict(effect=base.effects[0].model_dump(),exposure=base.exposures[0].model_dump(),sources=[s.model_dump() for s in base.sources]) if kind=='toxic_dispersion' else None
    q=build_request(runs,config,[r],toxic_profile=profile)
    assert q.base.scenarios[0].annual_frequency==evaluate(r)[2]
    before=q.model_dump_json();out=calculate_risk_v14(q)
    assert out.status=='succeeded',out.model_dump()
    for c in out.result.contributions:
        assert c.individual_risk_a_inv==pytest.approx(c.death_probability*evaluate(r)[2])
    assert q.model_dump_json()==before
    if kind=='toxic_dispersion':
        assert q.toxic_exposures[0].input_time_s==600
        assert q.base.exposures[0]==base.exposures[0]
        assert out.result.exposure_audit[0].effective_duration_s==600
    elif kind in ('jet_fire','fireball'):
        assert out.result.exposure_audit[0].effective_duration_s==20


def test_catalogue_latest_success_failed_rerun_and_no_name_merge(tmp_path,make_v13):
    d=make_v13().datasets[0]
    ds={'1'*32:d,'2'*32:d,'3'*32:d.model_copy(update={'source_scenario_id':'other'})}
    runs=Runs(tmp_path,ds)
    rows=current_sources(runs,('R',1));assert len(rows)==2
    assert '1'*32 not in {r['task'] for r in rows}
    assert '更新记录' in source_notice(runs,['1'*32])
    runs.records['2'*32][1]['status']='failed'
    runs.records['2'*32][0]['inputs']['rate']=2
    rows=current_sources(runs,('R',1));latest=next(r for r in rows if r['task']=='2'*32)
    assert '计算失败' in latest['state'] and not any(r['task']=='1'*32 for r in rows)
    assert current_sources(runs,('different-region',1))==[]


@pytest.mark.parametrize('overlay_enabled',[False,True])
def test_desktop_submission_preserves_explicit_event_ledger(tmp_path,make_v13,monkeypatch,overlay_enabled):
    from common import feature_flags
    monkeypatch.setattr(feature_flags,'EVENT_OVERLAY',overlay_enabled)
    d=make_v13('vce').datasets[0];r=row();runs=Runs(tmp_path,{r['task']:d})
    grid=RiskGridConfig(grid_id='G',revision=1,project_id='TEST',region_id='R',region_version=1,
        crs_definition=d.grid.crs_definition,xmin=-50,xmax=150,ymin=-50,ymax=50,dx=100,dy=100,height_m=0,confirmed=True)
    q=build_request(runs,grid,[r]);captured={}
    def submit(kind,model,inputs,metadata):
        captured.update(kind=kind,model=model,inputs=inputs,metadata=metadata);return 'b'*32
    ui=SimpleNamespace(setEnabled=lambda v:None,setValue=lambda v:None,setFormat=lambda v:None)
    page=SimpleNamespace(save=lambda:None,host=SimpleNamespace(trial_runs=lambda:SimpleNamespace(submit=submit),start_task=lambda *a:None),
        context=SimpleNamespace(name='internal',region_id='R',version=1),run_button=ui,cancel_button=ui,progress=ui)
    RiskEvaluationPage.submit_request(page,q)
    assert captured['inputs']==q.model_dump(mode='json')
    assert q.base.scenarios[0].annual_frequency==evaluate(r)[2]
    if overlay_enabled:
        ledger=captured['metadata']['event_frequency_ledger'][0]
        assert ledger['annual_frequency_a_inv']==evaluate(r)[2]
        assert ledger['frequency_source_id'] and ledger['probability_source_id'] and ledger['version']
        assert ledger['included_factors']==['initial_accident_frequency','weather','wind_direction','ignition_branch']
    else:
        # V191 release policy forbids V190 event-overlay metadata writes.
        assert 'event_frequency_ledger' not in captured['metadata']
        assert 'ledger_version' not in captured['metadata']


def test_immediate_branch_duplicate_rejected(tmp_path,make_v13):
    a=make_v13('jet_fire').datasets[0];b=make_v13('fireball').datasets[0]
    # Same actual initial event identity, different consequence model; neither
    # two result records nor their names authorise a probability split.
    runs=Runs(tmp_path,{'1'*32:a,'2'*32:b})
    from leak_risk_desktop import risk_sources
    from unittest.mock import patch
    config=RiskGridConfig(grid_id='G',revision=1,project_id='TEST',region_id='R',region_version=1,crs_definition=a.grid.crs_definition,
        xmin=-50,xmax=150,ymin=-50,ymax=50,dx=100,dy=100,height_m=0,confirmed=True)
    r1=row('jet_fire');r2=row('fireball');r2['task']='2'*32
    with patch.object(risk_sources,'source_notice',return_value=''):
        with pytest.raises(ValueError,match='重复占用立即点火分支'):build_request(runs,config,[r1,r2])


def test_legacy_request_canonical_hash_unchanged():
    import hashlib,json
    from test_v14_grid import request
    from modules.module5_risk.v14 import RiskRequestV14
    old=request().model_dump(mode='json');old.pop('toxic_exposures',None)
    expected=hashlib.sha256(json.dumps(old,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(',',':')).encode()).hexdigest()
    assert RiskRequestV14.model_validate(old).sha256()==expected


def test_automatic_h2s_profile_full_chain(tmp_path,make_v13):
    base=make_v13('toxic_dispersion',values=(4181.,4181.));r=row('toxic_dispersion');r['delayed_probability']=''
    runs=Runs(tmp_path,{r['task']:base.datasets[0]})
    g=RiskGridConfig(grid_id='G',revision=1,project_id='TEST',region_id='R',region_version=1,
        crs_definition=base.risk_grid.crs_definition,xmin=-50,xmax=150,ymin=-50,ymax=50,dx=100,dy=100,height_m=0,confirmed=True)
    q=build_request(runs,g,[r]);out=calculate_risk_v14(q)
    assert out.status=='succeeded'
    assert q.base.effects[0].version=='h2s_owner_v14_builtin_20261017'
    assert all(c.effect_result.formula_unit=='mg/m³' for c in out.result.contributions)
    assert out.result.contributions[0].death_probability>0.9
    assert all(c.individual_risk_a_inv==pytest.approx(c.death_probability*6e-6) for c in out.result.contributions)


@pytest.mark.parametrize('seconds',[0.,60.,1800.,3600.])
def test_toxic_explicit_duration_cap_and_approved_profile_unchanged(tmp_path,make_v13,seconds):
    from modules.module5_risk.effects import log_dose_probit,probit_to_probability
    base=make_v13('toxic_dispersion',values=(1000.,1000.));d=base.datasets[0]
    r=row('toxic_dispersion');r['exposure_s']=seconds
    runs=Runs(tmp_path,{r['task']:d})
    g=RiskGridConfig(grid_id='G',revision=1,project_id='TEST',region_id='R',region_version=1,crs_definition=d.grid.crs_definition,
        xmin=-50,xmax=150,ymin=-50,ymax=50,dx=100,dy=100,height_m=0,confirmed=True)
    profile=dict(effect=base.effects[0].model_dump(),exposure=base.exposures[0].model_dump(),sources=[s.model_dump() for s in base.sources]);before=copy.deepcopy(profile)
    if seconds<=0 or seconds>1800:
        with pytest.raises(ValueError,match='暴露时间'):build_request(runs,g,[r],toxic_profile=profile)
        return
    q=build_request(runs,g,[r],toxic_profile=profile);out=calculate_risk_v14(q)
    assert profile==before and q.base.exposures[0]==base.exposures[0]
    assert out.result.exposure_audit[0].raw_duration_s==seconds
    assert out.result.exposure_audit[0].effective_duration_s==min(seconds,1800.)
    expected=probit_to_probability(log_dose_probit(1000.,min(seconds,1800.)/60,-11.5,1,1.9)) if seconds else 0
    assert out.result.contributions[0].death_probability==pytest.approx(expected)
    # No created approval record for an engineering/user input.
    assert not any(s.record_id.startswith('risk-duration:') for s in q.base.sources)


@pytest.mark.parametrize('delay,immediate,expected',[(.3,.2,7e-7),(0,.2,1e-6),(1,.2,0),(.3,1,0)])
def test_steady_joint_frequency(delay,immediate,expected):
    r=row('toxic_dispersion')
    r.update(weather_probability=.5,wind_probability=.25,immediate_probability=immediate,
             conditional_delayed_probability=delay)
    assert evaluate(r)[2]==pytest.approx(expected,rel=1e-14,abs=0)


@pytest.mark.parametrize('invalid',[None,'',-1,1.1,float('inf'),float('nan'),'invalid',True])
def test_steady_delay_is_required_and_finite(invalid):
    r=row('toxic_dispersion')
    r['conditional_delayed_probability']=invalid
    with pytest.raises(ValueError,match='延迟点火概率'):evaluate(r)


def test_steady_fixed_effect_frequency_contributions_and_replay(tmp_path,make_v13):
    d=make_v13('toxic_dispersion',values=(4181.,4181.)).datasets[0]
    r=row('toxic_dispersion')
    r.update(weather_probability=.5,wind_probability=.25,exposure_s=1800)
    runs=Runs(tmp_path,{r['task']:d})
    box=dict(xmin=-50,xmax=150,ymin=-50,ymax=50)
    grid=RiskGridConfig(grid_id='G',revision=1,project_id='TEST',region_id='R',region_version=1,
        crs_definition=d.grid.crs_definition,dx=100,dy=100,height_m=0,confirmed=True,**box)
    atoms=[dict(atom_id='A',source_id='S',region_id='R',region_version=1,people=10,basis='测试人口',**box)]
    outcomes=[]
    for delay,frequency in [(0,1e-6),(.3,7e-7),(1,0)]:
        r['conditional_delayed_probability']=delay
        q=build_request(runs,grid,[r],atoms=atoms)
        scene=q.base.scenarios[0]
        assert len(q.steady_factors[scene.scenario_id])==5
        out=calculate_risk_v14(q).result
        assert out.exposure_audit[0].effective_duration_s==1800
        assert out.scenario_fatalities[0].expected_fatalities>0
        assert out.fn_curve and all(p.exceedance_frequency_a_inv==pytest.approx(frequency if p.n_threshold<=out.scenario_fatalities[0].fn_integer_fatalities else 0,rel=1e-14,abs=0) for p in out.fn_curve)
        for c in out.contributions:
            assert c.individual_risk_a_inv==pytest.approx(c.death_probability*frequency,rel=1e-14,abs=0)
        outcomes.append(([c.death_probability for c in out.contributions],out.scenario_fatalities[0].expected_fatalities))
    assert outcomes[0]==outcomes[1]==outcomes[2]
    for seconds in (0,-1,1801,float('nan'),'invalid'):
        raw=q.model_dump(mode='json')
        raw['toxic_exposures'][0]['input_time_s']=seconds
        with pytest.raises(ValueError):calculate_risk_v14(raw)
    raw=q.model_dump(mode='json');raw['steady_factors'][scene.scenario_id]['conditional_delayed_probability']=.3
    with pytest.raises(ValueError,match='联合频率'):calculate_risk_v14(raw)


def test_selected_cases_actual_request_ir_and_fn(tmp_path, make_v13):
    first = make_v13('jet_fire', values=(1e8, 0.)).datasets[0]
    second = make_v13('jet_fire', values=(1e8, 1e8)).datasets[0].model_copy(update={
        'source_scenario_id':'second-event', 'result_dataset_id':'second-result',
        'source_record_id':'second-record', 'source_run_id':'second-run'})
    a, b = row('jet_fire'), row('jet_fire')
    a.update(frequency=4e-6, immediate_probability=.5)
    b.update(task='2'*32, frequency=6e-6, immediate_probability=.5)
    runs = Runs(tmp_path, {a['task']:first, b['task']:second})
    grid = RiskGridConfig(grid_id='grid', revision=1, project_id='TEST', region_id='R',region_version=1,
        crs_definition=first.grid.crs_definition,xmin=-50,xmax=150,ymin=-50,ymax=50,dx=100,dy=100,height_m=0,confirmed=True)
    atoms=[dict(atom_id=str(i),source_id='test',region_id='R',region_version=1,people=i+1,basis='test',
                xmin=-50+100*i,xmax=50+100*i,ymin=-50,ymax=50) for i in range(2)]
    def calculate(rows):
        request=build_request(runs,grid,rows,atoms=atoms)
        assert request==type(request).model_validate_json(request.model_dump_json())
        outcome=calculate_risk_v14(request)
        assert outcome.status=='succeeded',outcome.result.issues
        return outcome.result
    baseline=[d.model_dump_json() for d in runs.datasets.values()]
    single=calculate([a])
    merged=calculate([b,a])
    assert [p.risk_a_inv for p in single.individual_risk]==pytest.approx([2e-6,0])
    assert [p.risk_a_inv for p in merged.individual_risk]==pytest.approx([5e-6,3e-6])
    assert calculate([a,b]).individual_risk==merged.individual_risk
    assert calculate([a]).contributions==single.contributions
    b['frequency']=2e-6
    social=calculate([a,b])
    assert [p.expected_fatalities for p in social.scenario_fatalities]==[1,3]
    assert [p.population_in_scope for p in social.scenario_fatalities]==[3,3]
    assert [p.exceedance_frequency_a_inv for p in social.fn_curve[:4]]==pytest.approx([3e-6,1e-6,1e-6,0])
    assert [d.model_dump_json() for d in runs.datasets.values()]==baseline
    with pytest.raises(ValueError,match='重复'):build_request(runs,grid,[a,a])
    with pytest.raises(ValueError,match='至少选择'):build_request(runs,grid,[])


def test_selected_weather_joint_weight_and_parent_identity(tmp_path,make_v13):
    from leak_risk_desktop.weather_batch import WeatherCombination
    base=make_v13('toxic_dispersion').datasets[0]
    case=WeatherCombination(wind_direction_deg=90,wind_speed_m_s=2,wind_speed_bin='test-bin',
        stability_class='D',joint_probability=.25,calm_flag=False,source_id='fixture-table')
    current=base.model_copy(update={'source_scenario_id':base.source_scenario_id+':'+case.case_id})
    leaf=row('toxic_dispersion')
    leaf.update(weather_probability=.25,wind_probability=.25)
    runs=Runs(tmp_path,{'0'*32:base,leaf['task']:current})
    runs.request(leaf['task'])['metadata'].update(weather_case=case.model_dump(),weather_case_id=case.case_id,
        weather_batch_id='test-batch',source_task_id='0'*32)
    g=RiskGridConfig(grid_id='grid',revision=1,project_id='TEST',region_id='R',region_version=1,
        crs_definition=base.grid.crs_definition,xmin=-50,xmax=150,ymin=-50,ymax=50,dx=100,dy=100,height_m=0,confirmed=True)
    with pytest.raises(ValueError,match='避免重复计入'):build_request(runs,g,[leaf])
    leaf['wind_probability']=1.
    request=build_request(runs,g,[leaf])
    scene=request.base.scenarios[0]
    assert scene.physical_event_id==base.source_scenario_id
    assert scene.annual_frequency==pytest.approx(1e-5*.25*.8*.75)
    assert request.selection_basis[scene.scenario_id]['weather_case_id']==case.case_id
    leaf['frequency_basis']=dict(frequency_a_inv=scene.annual_frequency,source_id='annual-test',
        initial_frequency_included=True,included=['weather','wind_direction','ignition_branch'])
    with pytest.raises(ValueError,match='已有概率权重不能重复计入'):build_request(runs,g,[leaf])
