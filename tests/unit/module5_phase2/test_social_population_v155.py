import math
import pytest
from test_object_population import planned_request
from modules.module5_risk.independent_grid import RiskTarget
from modules.module5_risk.v14 import RiskRequestV14,calculate_risk_v14
from modules.module5_risk.social_population import POLICY,population_account

def target(**kw):
    return RiskTarget(**dict(dict(target_id='T',name='目标50',x_m=0,y_m=0,height_m=0,
        population_inclusion='not_included_separate',population_count=50.,population_source_version='1:1:sha'),**kw))

def extended(targets=(),counts=None):
    q=planned_request(counts or {'cell:0:0':66.})
    data=q.model_dump(mode='json');data['population_policy']=POLICY;data['targets']=[t.model_dump(mode='json') for t in targets]
    data['base']['risk_grid']=q.independent_grid.definition(targets)[0].model_dump(mode='json')
    _,extra,_=population_account(q.independent_grid,q.population_plan,(),targets)
    for pid,(n,point,t) in extra.items():
        p=dict(data['base']['population'][0]);p.update(population_cell_id=pid,population_membership_id=t.target_id,
            population_count=n,allocations=[dict(risk_point_id=point,weight=1.)]);data['base']['population'].append(p)
    return RiskRequestV14.model_validate(data)

def test_independent_target_counted_once_and_ir_not_changed():
    plain=calculate_risk_v14(extended());q=extended([target()]);out=calculate_risk_v14(q)
    assert plain.result.individual_risk==out.result.individual_risk
    leaf=out.result.scenario_fatalities[0];old=plain.result.scenario_fatalities[0]
    assert leaf.population_in_scope==116
    assert leaf.expected_fatalities==pytest.approx(old.expected_fatalities+50*out.result.contributions[0].death_probability)
    assert leaf.fn_integer_fatalities==math.ceil(leaf.expected_fatalities)
    assert RiskRequestV14.model_validate_json(q.model_dump_json()).sha256()==q.sha256()

def test_no_targets_still_computes_social():
    out=calculate_risk_v14(extended())
    assert out.result.societal_quality_status=='SCREENING_ONLY'
    assert out.result.scenario_fatalities[0].expected_fatalities is not None

def test_included_explicit_id_dedup_no_name_or_proximity_inference():
    q=extended();oid=q.population_plan.objects[0].object_id
    t=target(population_inclusion='included_no_repeat',included_population_id=oid)
    out=calculate_risk_v14(extended([t]));assert out.result.scenario_fatalities[0].population_in_scope==66
    assert out.result.scenario_fatalities[0].expected_fatalities==calculate_risk_v14(q).result.scenario_fatalities[0].expected_fatalities
    bad=calculate_risk_v14(extended([t.model_copy(update={'included_population_id':None})]))
    assert bad.result.scenario_fatalities[0].expected_fatalities is None
    assert any('请选择' in i.message or '选择已包含对象' in i.message for i in bad.result.issues)

@pytest.mark.parametrize('kw',[{'population_count':None},{'population_inclusion':'uncertain_confirm_later'}, {'population_source_issue':'原对象已移除'}])
def test_specific_missing_target_does_not_block_ir(kw):
    r=calculate_risk_v14(extended([target(**kw)]))
    assert all(p.risk_a_inv is not None for p in r.result.individual_risk)
    assert r.result.scenario_fatalities[0].expected_fatalities is None
    assert any('目标50' in i.message for i in r.result.issues)

def test_zero_people_unknown_effect_vs_occupied_unknown():
    q=extended();data=q.model_dump(mode='json')
    data['base']['datasets'][0]['values'][1].update(value=None,value_status='unknown',source_state='unknown')
    r=calculate_risk_v14(data)
    assert r.status=='partial' and any(p.risk_a_inv is None for p in r.result.individual_risk)
    assert r.result.scenario_fatalities[0].expected_fatalities is not None
    q=extended(counts={'cell:0:1':66.});data=q.model_dump(mode='json')
    data['base']['datasets'][0]['values'][1].update(value=None,value_status='unknown',source_state='unknown')
    r=calculate_risk_v14(data)
    assert r.result.scenario_fatalities[0].expected_fatalities is None
    assert any(i.code=='population_effect_missing' for i in r.result.issues)

def test_true_zero_deaths_fn_is_valid_zero_not_missing():
    data=extended().model_dump(mode='json')
    for v in data['base']['datasets'][0]['values']:v.update(value=0.,value_status='exact_zero',source_state='valid')
    out=calculate_risk_v14(data)
    assert out.result.scenario_fatalities[0].expected_fatalities==0
    assert out.result.scenario_fatalities[0].fn_integer_fatalities==0
    assert out.result.fn_curve and all(p.exceedance_frequency_a_inv==0 for p in out.result.fn_curve)

def test_legacy_serialization_unchanged():
    q=planned_request({'cell:0:0':66})
    assert 'population_policy' not in q.model_dump(mode='json')
    assert 'population_count' not in target().model_copy(update={'population_count':None}).model_dump(mode='json')
