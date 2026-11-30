import math
import pytest
from pydantic import ValidationError
from modules.module5_risk.contracts import RiskError
from modules.module5_risk.results import PopulationContribution
from modules.module5_risk.phase2_contracts import (ScenarioFatalitiesV13,TargetClassification,CriteriaV13)
from modules.module5_risk.phase2_policy import (fatalities_for_fn,build_fn_v13,judge_ir_v13,
    compare_fn_v13,fn_bounds,select_scenarios,ignition_leaf_probabilities,fixed_installation_category1_probability)


def row(sid,parts,integer,freq=1e-4):
    cells=tuple(PopulationContribution(population_cell_id=f'C{i}',population_membership_id=f'M{i}',
        population_count=v,mean_death_probability=1,expected_fatalities=v,source_record_id='TEST',spatial_mapping_record_id='EXACT')
        for i,v in enumerate(parts))
    return ScenarioFatalitiesV13(scenario_id=sid,physical_event_id=sid,annual_frequency=freq,
        expected_fatalities=math.fsum(parts),population_in_scope=math.fsum(parts),fn_integer_fatalities=integer,
        fn_strategy='ceil_after_scenario_total',quality_status='SCREENING_ONLY',population_contributions=cells)


@pytest.mark.parametrize('value,expected',[(0,0),(.2,1),(1,1),(2.5,3),(13.2,14),(1.0000000000000002,2),(None,None)])
def test_scenario_rounding_exact(value,expected):
    assert fatalities_for_fn(value)==expected


def test_no_per_cell_ceil_and_ledger_validation():
    r=row('S',(.2,.2),1)
    assert build_fn_v13((r,))[0].included_scenario_ids==('S',)
    with pytest.raises(RiskError): build_fn_v13((r.model_copy(update={'fn_integer_fatalities':2}),))


def test_hardcoded_four_scenarios_fn():
    rows=(row('A',(.2,),1,1e-4),row('B',(2.5,),3,2e-5),row('C',(2.5,),3,3e-5),row('D',(0,),0,4e-5))
    curve=build_fn_v13(rows)
    assert len(curve)==1000
    assert [p.exceedance_frequency_a_inv for p in curve[:4]]==pytest.approx([1.5e-4,5e-5,5e-5,0],abs=1e-15)
    assert curve[1].included_scenario_ids==('B','C')
    assert sum(r.annual_frequency for r in rows)==pytest.approx(1.9e-4)
    assert all(a.exceedance_frequency_a_inv>=b.exceedance_frequency_a_inv for a,b in zip(curve,curve[1:]))


def test_unknown_and_duplicate_fatalities_not_dropped():
    r=row('S',(1,),1)
    with pytest.raises(RiskError): build_fn_v13((r,r))
    with pytest.raises(RiskError): build_fn_v13((r.model_copy(update={'expected_fatalities':None,'fn_integer_fatalities':None}),))
    with pytest.raises(RiskError): build_fn_v13(())


@pytest.mark.parametrize('category,limits',[
    ('高度敏感防护目标',(3e-7,3e-6)),('重要防护目标',(3e-7,3e-6)),
    ('一般防护目标一类',(3e-7,3e-6)),('一般防护目标二类',(3e-6,1e-5)),('一般防护目标三类',(1e-5,3e-5))])
@pytest.mark.parametrize('status,index',[('new',0),('existing',1)])
def test_all_ir_controls_and_adjacent_boundaries(criteria_v13,category,limits,status,index):
    target=TargetClassification(risk_point_id='P',target_category=category,facility_status=status,source_record_id='S')
    limit=limits[index]
    for value,expected in ((math.nextafter(limit,0),'acceptable'),(limit,'acceptable'),(math.nextafter(limit,math.inf),'unacceptable')):
        assert judge_ir_v13(value,target,criteria_v13,quality_status='FORMAL')==expected


def test_missing_target_or_status_not_judged(criteria_v13):
    for category,status in ((None,'new'),('重要防护目标',None)):
        t=TargetClassification(risk_point_id='P',target_category=category,facility_status=status,source_record_id=None)
        assert judge_ir_v13(0,t,criteria_v13,quality_status='FORMAL')=='NOT_JUDGED'
    assert judge_ir_v13(0,None,criteria_v13,quality_status='FORMAL')=='NOT_JUDGED'


def test_alias_is_explicit_conflict_fails():
    d=dict(risk_point_id='P',target_class='重要防护目标',facility_status='new',source_record_id='S')
    assert TargetClassification.model_validate(d).target_category=='重要防护目标'
    with pytest.raises(ValidationError): TargetClassification.model_validate(dict(d,target_category='一般防护目标三类'))


@pytest.mark.parametrize('n,lo,hi',[(1,1e-5,1e-3),(10,1e-6,1e-4),(100,1e-7,1e-5),(1000,1e-8,1e-6)])
def test_fn_control_equality_and_zero(criteria_v13,n,lo,hi):
    assert fn_bounds(n,criteria_v13)==(lo,hi)
    for f,region in ((0,'acceptable'),(lo,'acceptable'),((lo+hi)/2,'tolerable_subject_to_controls'),(hi,'unacceptable')):
        comp=compare_fn_v13((row('S',(n,),n,f),),criteria_v13)
        assert comp.points[n-1].region==region
        assert comp.judgement_status=='NOT_JUDGED'


def test_plateau_between_breakpoints_is_scanned(criteria_v13):
    # Single severity 100, F=1e-5: lower crossed at N=2, upper reached at 100.
    comp=compare_fn_v13((row('S',(100,),100,1e-5),),criteria_v13)
    assert len(comp.points)==1000
    assert comp.points[0].region=='acceptable'
    assert comp.points[1].region=='tolerable_subject_to_controls'
    assert comp.points[99].region=='unacceptable'
    assert comp.points[100].region=='acceptable'
    assert fn_bounds(20,criteria_v13)==pytest.approx((5e-7,5e-5),rel=1e-14)


def test_reciprocal_noncontrol_integer_boundaries_no_ulp_tolerance(criteria_v13):
    for n in range(1,1001):
        if n not in (1,10,100,1000):
            assert fn_bounds(n,criteria_v13)==(1e-5/n,1e-3/n)
    for n in (3,30,300):
        lo,hi=1e-5/n,1e-3/n
        for f,expected in ((lo,'acceptable'),(math.nextafter(lo,math.inf),'tolerable_subject_to_controls'),(hi,'unacceptable')):
            c=compare_fn_v13((row('S',(n,),n,f),),criteria_v13)
            assert c.points[n-1].region==expected


def test_out_of_domain_retains_frequency_and_severity(criteria_v13):
    r=row('S',(1001,),1001,1e-4)
    curve=build_fn_v13((r,))
    assert len(curve)==1001 and curve[-1].n_threshold==1001
    assert all(p.exceedance_frequency_a_inv==1e-4 for p in curve)
    c=compare_fn_v13((r,),criteria_v13)
    assert c.overall_status=='criterion_out_of_domain' and c.judgement_status=='NOT_JUDGED'
    assert c.out_of_domain_scenario_ids==('S',)


@pytest.mark.parametrize('n',[0,-1,1001,True,1.0,'1',math.nan,math.inf])
def test_fn_domain_is_strict(criteria_v13,n):
    with pytest.raises(ValueError): fn_bounds(n,criteria_v13)


def test_bad_criteria_rejected(criteria_v13):
    d=criteria_v13.model_dump()
    d['fn_control_points'][0]['lower_a_inv']=.01
    with pytest.raises(ValidationError): CriteriaV13.model_validate(d)
    with pytest.raises(ValidationError): criteria_v13.model_copy(update={'upper_equality':'tolerable_subject_to_controls'})
    assert compare_fn_v13((row('S',(1,),1),),None) is None
    assert compare_fn_v13((row('S',(1,),1),),criteria_v13.model_copy(update={'approval_status':'draft'})) is None


def test_conditional_ignition_is_not_double_applied():
    assert ignition_leaf_probabilities(.065,.2)==pytest.approx((.065,.187,.748),abs=1e-15)
    # V1.3 §7 explicitly permits 1e-12 probability arithmetic closure.
    assert abs(math.fsum(ignition_leaf_probabilities(.065,.2))-1)<=1e-12
    assert fixed_installation_category1_probability(installation_type='fixed_installation',flammable_category='1',applicability_record_id='TEST')==.065
    with pytest.raises(RiskError): fixed_installation_category1_probability(installation_type='jet_fire',flammable_category='1',applicability_record_id='TEST')
    with pytest.raises(RiskError): fixed_installation_category1_probability(installation_type='fixed_installation',flammable_category='1',applicability_record_id='')


@pytest.mark.parametrize('bad',[True,'0.2',None,float('nan'),float('inf'),-0.1,1.1])
def test_invalid_probability_fails(bad):
    with pytest.raises(ValueError): ignition_leaf_probabilities(bad,.2)
