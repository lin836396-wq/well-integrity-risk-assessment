"""Consume frozen D09 artifacts; never rerun M4 to manufacture expected risk."""
from pathlib import Path
import importlib.util
import json
import math
import pytest

spec=importlib.util.spec_from_file_location('m5_phase2_support_integration',Path(__file__).resolve().parents[2]/'module5_phase2_support.py')
support=importlib.util.module_from_spec(spec)
spec.loader.exec_module(support)

from modules.module5_risk import calculate_risk,ingest_m4_publication
from modules.module5_risk.contracts import RiskRequest
from modules.module5_risk.phase2_contracts import RiskRequestV13
from modules.module5_risk.phase2_policy import selection_hash


@pytest.mark.parametrize('kind',['jet_fire','fireball','vce'])
def test_real_d09_published_json_to_v13_without_solver(kind,monkeypatch):
    import modules.module4_fire_explosion.router as router
    import modules.module4_fire_explosion.jet_fire as jet
    import modules.module4_fire_explosion.fireball as ball
    import modules.module4_fire_explosion.vce as vce
    import modules.module4_fire_explosion.publication as pub
    calls=[]
    def forbidden(*a,**k):
        calls.append(True)
        raise AssertionError('M5 must not call M4')
    for module,names in ((router,['route_module4']), (jet,['calculate_jet_fire','vertical_heat_flux_kw_m2','horizontal_heat_flux_kw_m2']),
                         (ball,['calculate_fireball','fireball_heat_flux_kw_m2']), (vce,['calculate_vce']), (pub,['publish_m4_effect_field'])):
        for name in names: monkeypatch.setattr(module,name,forbidden)
    r=support.d09_request(kind)
    path=support.PROJECT/f'04_计算与测试结果/46_D09空间效应发布与真实联调_V0.1/samples/{kind}/publication_m4_effect_field_v1.0.json'
    d=ingest_m4_publication(path)
    assert r.datasets[0]==d
    out=calculate_risk(r)
    assert out.execution_status=='succeeded' and not calls
    assert out.societal_quality_status=='SCREENING_ONLY' and out.ir_quality_status=='SCREENING_ONLY'
    for c,v in zip(out.contributions,d.values):
        y=-77.1+6.91*math.log(v.value) if kind=='vce' else -36.38+2.56*((4/3)*math.log(v.value)+math.log(20))
        pd=.5*(1+math.erf((y-5)/math.sqrt(2)))
        assert c.death_probability==pytest.approx(pd,abs=1e-14)
        assert c.individual_risk_a_inv==pytest.approx(pd*c.annual_frequency,abs=1e-18)
    legacy=RiskRequest.from_json_file(path.parent/'risk_request_development.json')
    previous=calculate_risk(legacy)
    assert previous.schema_version=='m5_risk_result_v1.2'
    assert previous.contributions==out.contributions
    assert previous.scenario_fatalities[0].expected_fatalities==out.scenario_fatalities[0].expected_fatalities


def test_d09_missing_target_is_not_interpolated_even_if_requested():
    r=support.d09_request('jet_fire');d=r.model_dump()
    p=d['risk_grid']['points'][0]
    p['global_x_m']=(p['global_x_m']+d['risk_grid']['points'][1]['global_x_m'])/2
    d['mapping_method']='bilinear_valid'
    out=calculate_risk(d)
    assert out.execution_status=='blocked'
    assert out.individual_risk[0].risk_a_inv is None
    assert any('republication' in i.message for i in out.issues)


@pytest.mark.parametrize('mutation',['hash','missing_value','unknown_mask','scenario','failed'])
def test_d09_tamper_cannot_succeed(mutation):
    d=support.d09_request('vce').model_dump();field=d['datasets'][0]
    if mutation=='hash':field['artifact_sha256']='0'*64
    elif mutation=='missing_value':field['values']=field['values'][1:]
    elif mutation=='unknown_mask':field['values'][0].update(value=None,value_status='unknown',source_state='outside')
    elif mutation=='scenario':d['scenarios'][0]['physical_event_id']='OTHER'
    else:field['execution_status']='failed'
    assert calculate_risk(d).execution_status=='blocked'


def test_external_pd_historically_replayable_but_not_new_business():
    legacy=support.old.make_request('jet_fire',(.2,.4),basis='death_probability')
    assert calculate_risk(legacy).execution_status=='succeeded'
    d=support.upgrade_development_request(legacy.model_dump(mode='json'))
    for grid in (d['risk_grid'],d['datasets'][0]['grid']):
        for p in grid['points']:p.update(evaluation_height_m=0,target_category=None)
    out=calculate_risk(d)
    assert out.execution_status=='blocked'
    assert 'unsupported_result_basis' in {i.code for i in out.issues}
    # New schema cannot be accidentally submitted as old data or auto-migrated.
    old_dict=legacy.model_dump(mode='json')
    old_dict['selected_scenario_ids']=['S']
    assert calculate_risk(old_dict).execution_status=='blocked'


def test_criteria_change_does_not_change_risk_values():
    r=support.make_v13()
    a=calculate_risk(r)
    d=r.model_dump();d['criteria']['config_version']='different-controlled-criteria'
    for point in d['criteria']['fn_control_points']:
        point['lower_a_inv']*=.01;point['upper_a_inv']*=.01
    b=calculate_risk(d)
    assert a.contributions==b.contributions and a.scenario_fatalities==b.scenario_fatalities and a.fn_curve==b.fn_curve
    assert a.screening_comparison.criteria_sha256!=b.screening_comparison.criteria_sha256
    assert a.physical_result_sha256==b.physical_result_sha256


def test_ir_and_social_quality_are_independent():
    # Synthetic contract test of qualification, NOT an engineering evidence grant.
    d=support.make_v13('toxic_dispersion',(100.,)).model_dump()
    d['datasets'][0].update(synthetic=False,model_version='gaussian_briggs_v1.1',source_schema_version='m3_input_v1.0',quality_status='FORMAL')
    r=RiskRequestV13.model_validate(d)
    d['ir_qualification']=dict(scenario_selection_hash=selection_hash(r),risk_grid_sha256=r.risk_grid.sha256(),
        scenario_set_version=r.scenario_set_version,applicability_source_id='SRC',mapping_validation_source_id='SRC',scope_approval_source_id='SRC')
    d['target_classifications']=[dict(risk_point_id='P0',target_category='重要防护目标',facility_status='new',source_record_id='SRC')]
    out=calculate_risk(d)
    assert out.execution_status=='succeeded'
    assert out.ir_quality_status=='FORMAL' and out.societal_quality_status=='SCREENING_ONLY'
    assert out.individual_risk[0].judgement_status=='acceptable'
    assert out.judgement_status=='NOT_JUDGED'
    d['population']=None
    unknown_pop=calculate_risk(d)
    assert unknown_pop.individual_risk==out.individual_risk
    assert unknown_pop.societal_quality_status=='INVALID'


def test_h2s_steady_adapter_read_only_existing_contract(monkeypatch):
    # Existing M3 adaptation is independently covered by the retained baseline;
    # this new-layer fixture checks the version boundary without solver imports.
    import modules.module3_dispersion.kernel as service
    def forbidden(*a,**k): raise AssertionError('M5 cannot solve dispersion')
    for name in ('run_snapshot','calculate_dispersion','run_dispersion'):
        if hasattr(service,name):monkeypatch.setattr(service,name,forbidden)
    r=support.make_v13('toxic_dispersion',(0.,100.))
    out=calculate_risk(r)
    assert out.execution_status=='succeeded'
    assert out.contributions[0].death_probability==0


def test_real_m3_steady_adapter_enters_restricted_phase2(standard_data,monkeypatch):
    from modules.module2_scenario.service import build_snapshot
    from modules.module3_dispersion.kernel import run_dispersion
    import modules.module3_dispersion.kernel as kernel
    from modules.module5_risk import adapt_steady_m3
    snapshot,_=build_snapshot(standard_data)
    result=run_dispersion(snapshot)  # producer-side test setup only
    d=adapt_steady_m3(result,snapshot,result_dataset_id='D',source_record_id='SRC',input_bytes=snapshot.model_dump_json().encode('utf-8'))
    chosen=next(p for p in d.grid.points if p.global_x_m==1000 and p.global_y_m==0)
    original=next(v.value for v in d.values if v.point_id==chosen.point_id)
    data=support.make_v13('toxic_dispersion',(100.,)).model_dump()
    data['datasets']=[d.model_dump()]
    data['risk_grid']=d.grid.model_copy(update={'points':(chosen,)}).model_dump()
    data['population'][0]['allocations']=[dict(risk_point_id=chosen.point_id,weight=1)]
    def forbidden(*a,**k): raise AssertionError('Consumer cannot recalculate M3')
    monkeypatch.setattr(kernel,'run_dispersion',forbidden)
    out=calculate_risk(data)
    assert out.execution_status=='succeeded'
    assert out.contributions[0].effect_result.converted_intensity==original*1e6
    assert out.contributions[0].source_value_keys[0].startswith('D:')
