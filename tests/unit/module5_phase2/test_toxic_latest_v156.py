import copy
from types import SimpleNamespace
import pytest
import json
from modules.module5_risk.scenario_frequency import evaluate,fields
from modules.module5_risk.builtin_h2s import profile
from modules.module5_risk.contracts import EffectConfig
from modules.module5_risk.phase2_contracts import ExposureV13
from modules.module5_risk.prepared_effect import PreparedEffect
from modules.module5_risk.effects import probit_to_probability,log_dose_probit
from leak_risk_desktop.latest_results import daily_rows,resolve_selection


def test_population_summary_is_compact_without_erasing_details():
    from leak_risk_desktop.trial_service import risk_population_summary
    rr={'issues':[{'code':'population_effect_missing','message':'完整位置与原因'} for _ in range(83)]+[{'code':'population_incomplete','message':'目标-1待确认'}]}
    before=copy.deepcopy(rr);text=risk_population_summary(rr)
    assert '83处' in text and '1项' in text and len(text)<100
    assert rr==before


def test_height_diagnostic_does_not_change_mapping(make_v13):
    from modules.module5_risk.coverage_diagnostics import explain_point
    d=make_v13('toxic_dispersion').datasets[0]
    points=[p.model_copy(update={'evaluation_height_m':3.}) for p in d.grid.points]
    d=d.model_copy(update={'model_version':'gaussian_briggs_v1.1','grid':d.grid.model_copy(update={'points':points})})
    p=points[0].model_copy(update={'evaluation_height_m':0.})
    mapped=SimpleNamespace(value=None,source_state='outside_coverage')
    reason=explain_point(d,p,mapped)
    assert reason['reason']=='height_mismatch'
    assert reason['source_height_m']==3 and reason['requested_height_m']==0
    assert mapped.value is None
    assert explain_point(d,points[0],mapped)['reason']=='outside_coverage'


def test_legacy_real_m3_marker_requires_full_adapter_match(make_v13,tmp_path,monkeypatch):
    from leak_risk_desktop.trial_service import TrialRuns,STEADY
    import leak_risk_desktop.result_index as index
    import modules.module5_risk.adapters as adapters
    from contracts.m3_input import M3InputSnapshot
    d=make_v13('toxic_dispersion').datasets[0].model_copy(update={'synthetic':False})
    task=tmp_path/'task';task.mkdir()
    file=task/'dataset.json';file.write_text(d.model_copy(update={'synthetic':True}).model_dump_json(),encoding='utf8')
    (task/'result.json').write_text('{"payload":{}}',encoding='utf8')
    before=file.read_bytes();calls=[]
    monkeypatch.setattr(M3InputSnapshot,'model_validate',lambda v:v)
    monkeypatch.setattr(index,'_steady',lambda v:v)
    monkeypatch.setattr(adapters,'adapt_steady_m3',lambda *a,**kw:calls.append(kw) or d)
    runs=SimpleNamespace(root=tmp_path,read=lambda t:({'kind':'m3','model':STEADY,'inputs':{}},{'status':'succeeded'}))
    assert TrialRuns.dataset(runs,'task')==d
    assert len(calls)==1 and file.read_bytes()==before
    wrong=d.model_copy(update={'synthetic':True,'source_run_id':'different'})
    file.write_text(wrong.model_dump_json(),encoding='utf8')
    with pytest.raises(ValueError,match='不一致'):TrialRuns.dataset(runs,'task')
    assert file.read_text('utf8')==wrong.model_dump_json()

@pytest.mark.parametrize('old',[None,'',0,1,.25,'invalid',float('nan')])
def test_legacy_delay_does_not_confirm_conditional_probability(old):
    row=dict(kind='toxic_dispersion',frequency=1.332375e-5,weather_probability=1,
        wind_probability=1,immediate_probability=.2,delayed_probability=old)
    assert 'delayed_probability' not in fields(row['kind'])
    with pytest.raises(ValueError,match='延迟点火概率'):evaluate(row)
    row['conditional_delayed_probability']=.25
    assert evaluate(row)[2]==pytest.approx(7.99425e-6)
    row['kind']='vce'
    if old is None or old in ('','invalid') or isinstance(old,float) and old!=old:
        with pytest.raises(ValueError):evaluate(row)
    else:assert evaluate(row)[2]==pytest.approx(1.332375e-5*.8*old)

@pytest.mark.parametrize('unit,value',[('mg/m³',4181.),('kg/m³',.004181)])
def test_builtin_real_formula_units_and_zero(make_v13,unit,value):
    d=make_v13('toxic_dispersion').datasets[0].model_copy(update={'unit':unit})
    p=profile();effect=EffectConfig.model_validate(p['effect']);exposure=ExposureV13.model_validate(p['exposure'])
    e=PreparedEffect(d,effect,exposure);e.duration=10.;e.seconds=600.
    answer=e.evaluate(value,'valid')
    assert answer.converted_intensity==pytest.approx(4181.)
    assert answer.death_probability==pytest.approx(probit_to_probability(log_dose_probit(4181.,10.,-11.5,1.,1.9)))
    assert e.evaluate(0,'exact_zero').death_probability==0
    with pytest.raises(ValueError):e.evaluate(value,'unknown')
    with pytest.raises(ValueError):PreparedEffect(d.model_copy(update={'species_id':'CH4'}),effect,exposure)

def test_latest_failure_partial_scene_sets_and_restore():
    def row(task,date,status='succeeded',scenes=('s1',),region='R',model='risk_v14'):
        base=dict(scenarios=[dict(scenario_id=s,consequence_type='vce') for s in scenes],selected_scenario_ids=list(scenes))
        r=dict(workspace_id='P',kind='m5',model=model,created_at=date,metadata={},inputs=dict(base=base,independent_grid=dict(grid_id='G',region_id=region)))
        return task,r,dict(status=status)
    records=[row('old','1'),row('new','2','failed'),row('partial','3','partial',('s2',)),row('combo','4',scenes=('s1','s2')),row('other','5',region='B')]
    runs=SimpleNamespace(list=lambda:list(reversed(records)),request=lambda t:next(r for task,r,s in records if task==t))
    assert {t for t,r,s in daily_rows(runs)}=={'new','partial','combo','other'}
    assert resolve_selection(runs,'old')=='new'
    assert next(s for t,r,s in daily_rows(runs) if t=='new')['status']=='failed'
    assert records[0][2]['status']=='succeeded'
