"""V1.3 service tests; unique basename avoids the historical M2 test module."""
import json
import math
import pytest
from pydantic import ValidationError
from modules.module5_risk import calculate_risk,validate_risk_inputs
from modules.module5_risk.phase2_contracts import RiskRequestV13,ExposureV13
from modules.module5_risk.phase2_service import calculate_risk_v13
from modules.module5_risk.phase2_policy import select_scenarios,selection_hash


def split_leaves(v13,selected=('S',)):
    d=v13.model_dump(mode='json')
    a=d['scenarios'][0]
    a.update(conditional_probability=.4,annual_frequency=4e-5,selected_for_risk='S' in selected)
    b=dict(a,scenario_id='S2',event_branch_id='LEAF2',mutual_exclusion_group='MX2',
        conditional_probability=.6,annual_frequency=6e-5,selected_for_risk='S2' in selected,result_dataset_id=None)
    d['scenarios']=[a,b]
    d['selected_scenario_ids']=selected
    return d


def test_valid_new_entry_and_json_roundtrip(v13,tmp_path):
    p=v13.to_json_file(tmp_path/'中文.json')
    restored=RiskRequestV13.from_json_file(p)
    assert restored==v13
    assert not validate_risk_inputs(v13)
    a,b=calculate_risk(v13),calculate_risk(restored.model_dump())
    assert a.execution_status=='succeeded'
    assert a.schema_version=='m5_risk_result_v1.3'
    assert a.physical_result_sha256==b.physical_result_sha256
    assert a.societal_quality_status=='SCREENING_ONLY'
    assert a.judgement_status=='NOT_JUDGED' and a.screening_comparison is not None
    assert a.scenario_fatalities[0].fatalities_for_fn==a.scenario_fatalities[0].fn_integer_fatalities


@pytest.mark.parametrize('value,people,expected_n', [(1e-100, 10, 1), (0., 10, 0),
                                                    (1e-100, 0, 0), (None, 10, None)])
def test_scenario_ceil_preserves_only_proven_positive_expectations(make_v13, value, people, expected_n):
    q = make_v13('toxic_dispersion', values=(value,), with_criteria=False)
    population = q.population[0].model_copy(update={'population_count': people})
    out = calculate_risk_v13(q.model_copy(update={'population': (population,)}))
    leaf = out.scenario_fatalities[0]
    assert leaf.fn_integer_fatalities == expected_n
    if expected_n == 1:
        assert leaf.expected_fatalities == 0. and leaf.expected_fatalities_underflow
        assert leaf.underflow_evidence == ((population.population_membership_id, 'P0'),)
        assert out.contributions[0].effect_result.probit < -100
        assert out.fn_curve[0].exceedance_frequency_a_inv == leaf.annual_frequency
        with pytest.raises(ValidationError):
            leaf.model_copy(update={'fn_integer_fatalities': 0})
    else:
        assert 'expected_fatalities_underflow' not in leaf.model_dump()
        assert not leaf.underflow_evidence


def test_subset_needs_no_omitted_consequence_and_keeps_frequency(v13):
    r=RiskRequestV13.model_validate(split_leaves(v13))
    out=calculate_risk(r)
    assert out.execution_status=='succeeded'
    assert out.selection.selected_frequency_a_inv==4e-5
    assert out.selection.omitted_physical_leaf_frequency_a_inv==6e-5
    assert out.selection.omitted[0].scenario_id=='S2'
    assert {c.scenario_id for c in out.contributions}=={'S'}
    assert {c.annual_frequency for c in out.contributions}=={4e-5}
    assert not out.selection.physical_leaf_coverage_complete


def test_full_tree_and_selected_subset_are_separate(v13):
    d=split_leaves(v13,('S','S2'));d['scenarios'][1]['result_dataset_id']='D'
    out=calculate_risk(d)
    assert out.execution_status=='succeeded' and out.selection.calculation_scope=='complete_set'
    assert len(out.scenario_fatalities)==2
    one=calculate_risk(split_leaves(v13))
    assert one.selection.scenario_selection_hash!=out.selection.scenario_selection_hash
    assert one.physical_result_sha256!=out.physical_result_sha256
    assert out.individual_risk[0].risk_a_inv==pytest.approx(one.individual_risk[0].risk_a_inv*2.5)


def test_nonexhaustive_residual_explicit(v13):
    d=v13.model_dump();d['scenarios'][0].update(conditional_probability=.4,annual_frequency=4e-5)
    d['frequency_trees'][0].update(exhaustive=False,residual_probability=.6)
    out=calculate_risk(d)
    assert out.execution_status=='succeeded'
    assert out.selection.residual_frequency_a_inv==6e-5
    d['frequency_trees'][0]['residual_probability']=0
    assert 'probability_balance_error' in {i.code for i in validate_risk_inputs(d)}


@pytest.mark.parametrize('selection',[[],['S','S'],['missing']])
def test_invalid_selection(v13,selection):
    d=v13.model_dump();d['selected_scenario_ids']=selection
    assert calculate_risk(d).execution_status=='blocked'


def test_alternative_models_and_sequential_effects_rejected(v13):
    d=v13.model_dump(mode='json');d['scenarios'].append(dict(d['scenarios'][0],scenario_id='ALT',model_variant_id='OTHER'))
    d['selected_scenario_ids']=('S','ALT')
    assert 'duplicate_physical_event' in {i.code for i in validate_risk_inputs(d)}
    d['scenarios'][1]['selected_for_risk']=False;d['selected_scenario_ids']=('S',)
    out=calculate_risk(d)
    assert out.execution_status=='succeeded'
    assert out.selection.omitted_physical_leaf_frequency_a_inv==0
    assert out.selection.omitted[0].model_alternative_of_selected_leaf
    d['scenarios'][1].update(consequence_type='vce',mutual_exclusion_group='OTHER')
    assert 'duplicate_physical_event' in {i.code for i in validate_risk_inputs(d)}


def test_multiple_selected_subset_and_omitted_variant_group(v13):
    d=split_leaves(v13,('S','S2'));d['scenarios'][1]['result_dataset_id']='D'
    d['scenarios'][1].update(conditional_probability=.3,annual_frequency=3e-5)
    c=dict(d['scenarios'][1],scenario_id='S3',event_branch_id='LEAF3',mutual_exclusion_group='MX3',selected_for_risk=False,result_dataset_id=None)
    d['scenarios'].extend([c,dict(c,scenario_id='S3ALT',model_variant_id='ALT')])
    out=calculate_risk(d)
    assert out.execution_status=='succeeded' and out.selection.calculation_scope=='user_selected_subset'
    assert out.selection.selected_frequency_a_inv==pytest.approx(7e-5)
    assert out.selection.omitted_physical_leaf_frequency_a_inv==3e-5


def test_reordering_preserves_physical_result_and_selection(v13):
    d=split_leaves(v13,('S','S2'));d['scenarios'][1]['result_dataset_id']='D'
    a=calculate_risk(d)
    d['scenarios'].reverse();d['selected_scenario_ids']=list(reversed(d['selected_scenario_ids']))
    d['risk_grid']['points'].reverse();d['population'].reverse()
    b=calculate_risk(d)
    assert a.physical_result_sha256==b.physical_result_sha256
    assert a.selection==b.selection


def test_missing_population_does_not_erase_ir(v13):
    a=calculate_risk(v13)
    b=calculate_risk(v13.model_copy(update={'population':None}))
    assert b.execution_status=='succeeded' and b.societal_quality_status=='INVALID'
    assert a.individual_risk==b.individual_risk
    assert b.scenario_fatalities[0].expected_fatalities is None and not b.fn_curve


def test_unknown_or_missing_point_never_zero_or_success(v13):
    d=v13.model_dump();d['datasets'][0]['values'][0].update(value=None,value_status='unknown',source_state='domain_gap')
    out=calculate_risk(d)
    assert out.execution_status=='blocked'
    assert out.individual_risk[0].risk_a_inv is None
    assert out.scenario_fatalities[0].expected_fatalities is None
    d['datasets'][0]['values']=d['datasets'][0]['values'][1:]
    assert calculate_risk(d).execution_status=='blocked'


@pytest.mark.parametrize('bad',[True,'1',None,math.nan,math.inf,-math.inf,-1])
def test_strict_numbers_all_public_construction(v13,bad):
    d=v13.model_dump();d['scenarios'][0]['annual_frequency']=bad
    with pytest.raises(ValidationError): RiskRequestV13(**d)
    with pytest.raises(ValidationError): RiskRequestV13.from_dict(d)
    with pytest.raises(ValidationError): RiskRequestV13.model_validate_json(json.dumps(d))
    with pytest.raises(ValidationError): v13.model_copy(update={'scenarios':d['scenarios']})
    assert calculate_risk(d).execution_status=='blocked'


@pytest.mark.parametrize('bad',['true',1,None,[],{}])
def test_strict_bool(v13,bad):
    d=v13.model_dump();d['frequency_trees'][0]['exhaustive']=bad
    assert calculate_risk(d).execution_status=='blocked'


def test_unknown_schema_extra_and_old_candidate_rejected(v13):
    d=v13.model_dump();d['schema_version']='m5_risk_exchange_v9'
    assert calculate_risk(d).execution_status=='blocked'
    d=v13.model_dump();d['extra']=1
    assert calculate_risk(d).execution_status=='blocked'
    with pytest.raises(ValidationError): v13.model_copy(update={'fn_strategy':'ceil_per_grid_candidate'})
    with pytest.raises(ValidationError): RiskRequestV13.model_construct(**d)


def test_non_ground_failed_source_and_pool_rejected(v13):
    for patch in ('height','failed','pool'):
        d=v13.model_dump()
        if patch=='height':d['risk_grid']['points'][0]['evaluation_height_m']=1.5
        elif patch=='failed':d['datasets'][0]['execution_status']='failed'
        else:d['datasets'][0]['consequence_type']='pool_fire'
        assert calculate_risk(d).execution_status=='blocked'


def test_stale_qualification_and_duplicate_population_fail(v13):
    d=v13.model_dump(mode='json');d['population'].append(d['population'][0])
    assert 'population_double_count' in {i.code for i in validate_risk_inputs(d)}
    d=v13.model_dump();d['ir_qualification']=dict(scenario_selection_hash='0'*64,risk_grid_sha256='0'*64,
        scenario_set_version='old',applicability_source_id='SRC',mapping_validation_source_id='SRC',scope_approval_source_id='SRC')
    assert 'traceability_mismatch' in {i.code for i in validate_risk_inputs(d)}


def test_h2s_fixed_formula_and_minute_conversion(make_v13):
    r=make_v13('toxic_dispersion',(100.,))
    out=calculate_risk(r)
    expected_pr=-11.5+1.9*math.log(100)+math.log(1)
    expected_pd=.5*(1+math.erf((expected_pr-5)/math.sqrt(2)))
    assert out.execution_status=='succeeded'
    assert out.contributions[0].death_probability==pytest.approx(expected_pd,abs=1e-15)
    assert out.contributions[0].effect_result.probit==pytest.approx(expected_pr,abs=1e-14)
    assert out.exposure_audit[0].raw_duration_s==60


def test_h2s_cap_no_missing_default_and_zero_evidence(make_v13):
    d=make_v13('toxic_dispersion',(100.,)).model_dump();d['exposures'][0]['exposure_time_s']=3600
    capped=calculate_risk(d)
    assert capped.exposure_audit[0].raw_duration_s==3600
    assert capped.exposure_audit[0].effective_duration_s==1800
    assert capped.exposure_audit[0].reason=='h2s_30min_model_cap'
    d['exposures'][0]['exposure_time_s']=1800
    assert calculate_risk(d).contributions==capped.contributions
    d['exposures'][0]['exposure_time_s']=0
    assert calculate_risk(d).execution_status=='blocked'
    d['exposures'][0]['zero_exposure_evidence_id']='SRC'
    zero=calculate_risk(d)
    assert zero.execution_status=='succeeded' and zero.contributions[0].death_probability==0
    d['exposures']=[]
    assert calculate_risk(d).execution_status=='blocked'


@pytest.mark.parametrize('change',['dynamic','pd','dose','other_species','wrong_n','wrong_unit','wrong_definition','negative_duration'])
def test_unsupported_effect_paths_fail(make_v13,change):
    d=make_v13('toxic_dispersion',(100.,)).model_dump()
    if change=='dynamic':d['datasets'][0]['time_mode']='series'
    elif change in ('pd','dose'):d['datasets'][0]['result_basis']='death_probability' if change=='pd' else 'dose'
    elif change=='other_species':d['datasets'][0]['species_id']='CO'
    elif change=='wrong_n':d['effects'][0]['n']=2
    elif change=='wrong_unit':d['effects'][0]['time_unit']='s'
    elif change=='wrong_definition':d['datasets'][0]['physical_definition']='mixture_mass_concentration'
    else:d['exposures'][0]['exposure_time_s']=-1
    assert calculate_risk(d).execution_status=='blocked'


def test_kg_to_mg_same_toxicity(make_v13):
    r=make_v13('toxic_dispersion',(100.,));d=r.model_dump()
    d['datasets'][0]['unit']='kg/m³';d['datasets'][0]['values'][0]['value']=.0001
    assert calculate_risk(d).contributions[0].death_probability==calculate_risk(r).contributions[0].death_probability


def test_zero_and_natural_underflow_remain_traceable(make_v13):
    d=make_v13('jet_fire',(0.,0.)).model_dump()
    d['datasets'][0]['values'][1]['value_status']='natural_underflow'
    out=calculate_risk(d)
    assert [p.risk_a_inv for p in out.individual_risk]==[0,0]
    assert [c.effect_result.value_status for c in out.contributions]==['exact_zero','natural_underflow']


@pytest.mark.parametrize('kind',['jet_fire','fireball'])
def test_thermal_fixed20_no_short_actual_duration(make_v13,kind):
    r=make_v13(kind,(1000.,));out=calculate_risk(r)
    expected=-36.38+2.56*((4/3)*math.log(1000)+math.log(20))
    assert out.contributions[0].effect_result.probit==pytest.approx(expected)
    assert out.exposure_audit[0].effective_duration_s==20
    d=r.model_dump();d['exposures']=[dict(exposure_config_id='SHORT',version='test',exposure_time_s=2,
        duration_source_id='SRC',approval_status='approved',zero_exposure_evidence_id=None)]
    d['scenarios'][0]['exposure_config_id']='SHORT'
    assert calculate_risk(d).execution_status=='blocked'


def test_vce_pressure_semantics_and_formula(make_v13):
    r=make_v13('vce',(10000.,));out=calculate_risk(r)
    assert out.contributions[0].effect_result.probit==pytest.approx(-77.1+6.91*math.log(10000))
    for field,value in [('pressure_basis','absolute'),('pressure_orientation','reflected'),('pressure_statistic','impulse')]:
        d=r.model_dump();d['datasets'][0][field]=value
        assert calculate_risk(d).execution_status=='blocked'


def test_numpy_bool_forged_nested_and_overflow_fail_closed(v13):
    import numpy as np
    d=v13.model_dump();d['frequency_trees'][0]['exhaustive']=np.bool_(True)
    assert calculate_risk(d).execution_status=='blocked'
    forged=v13.model_copy(deep=True)
    object.__setattr__(forged.scenarios[0],'annual_frequency',True)
    assert calculate_risk(forged).execution_status=='blocked'
    d=v13.model_dump();d['population'][0]['population_count']=1e308
    d['population'][1]['population_count']=1e308
    assert calculate_risk(d).execution_status=='failed'


def test_criteria_absent_or_target_missing_only_not_judged(v13):
    a=calculate_risk(v13)
    b=calculate_risk(v13.model_copy(update={'criteria':None}))
    assert a.individual_risk==b.individual_risk and a.fn_curve==b.fn_curve
    assert b.screening_comparison is None
    assert all(p.judgement_status=='NOT_JUDGED' for p in b.individual_risk)


def test_duplicate_factors_and_missing_frequency_not_normalized(v13):
    d=v13.model_dump();d['scenarios'][0]['factor_ids']=['met','met']
    assert 'probability_balance_error' in {i.code for i in validate_risk_inputs(d)}
    d=v13.model_dump();d['scenarios'][0]['annual_frequency']=None
    assert calculate_risk(d).execution_status=='blocked'
    d=v13.model_dump();d['scenarios'][0]['annual_frequency']=.5e-4
    assert 'risk_balance_error' in {i.code for i in validate_risk_inputs(d)}


def test_qualifications_change_does_not_make_synthetic_formal(v13):
    d=v13.model_dump();d['ir_qualification']=dict(scenario_selection_hash=selection_hash(v13),
        risk_grid_sha256=v13.risk_grid.sha256(),scenario_set_version=v13.scenario_set_version,
        applicability_source_id='SRC',mapping_validation_source_id='SRC',scope_approval_source_id='SRC')
    out=calculate_risk(d)
    assert out.ir_quality_status=='SCREENING_ONLY'
    assert all(p.judgement_status=='NOT_JUDGED' for p in out.individual_risk)


def test_population_allocation_conserves_expected_count(v13):
    d=v13.model_dump()
    d['population']=[dict(d['population'][0],population_count=100,allocations=[
        dict(risk_point_id='P0',weight=.25),dict(risk_point_id='P1',weight=.75)])]
    out=calculate_risk(d)
    probabilities=[c.death_probability for c in out.contributions]
    expected=math.fsum((25*probabilities[0],75*probabilities[1]))
    assert out.scenario_fatalities[0].population_in_scope==100
    assert out.scenario_fatalities[0].expected_fatalities==pytest.approx(expected,abs=1e-12)
