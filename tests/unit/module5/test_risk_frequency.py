import math
import pytest
from modules.module5_risk.contracts import *
from modules.module5_risk.risk import *
from modules.module5_risk.service import calculate_risk,validate_risk_inputs


def test_independent_ir_and_ns():
    assert individual_risk(((1e-4,.2),(2e-5,.5)))==pytest.approx(3e-5,abs=1e-15)
    assert expected_fatalities(((33,.4),))==pytest.approx(13.2)
    assert fn_integer((13.2,),"ceil_after_scenario_total_candidate")==14
    assert fn_integer((.2,.2),"ceil_after_scenario_total_candidate")==1
    assert fn_integer((.2,.2),"ceil_per_grid_candidate")==2


@pytest.mark.parametrize("strategy,n",[("ceil_per_grid_candidate",28),("ceil_after_scenario_total_candidate",27)])
def test_continuous_ns_and_candidate_fn(make_case,strategy,n):
    r=make_case(values=(.4,.4),basis="death_probability").model_copy(update={"fn_strategy":strategy})
    out=calculate_risk(r)
    assert out.execution_status=="succeeded"
    assert out.scenario_fatalities[0].expected_fatalities==pytest.approx(26.4)
    assert out.fn_curve[0].n_threshold==n
    assert out.fn_curve[0].exceedance_frequency_a_inv==1e-4 # NOT Pd=.4
    assert out.societal_quality_status=="SCREENING_ONLY"


def test_three_conditional_leaves_and_conservation(case):
    s=case.scenarios[0]
    rows=tuple(s.model_copy(update={"scenario_id":f"S{i}","mutual_exclusion_group":f"MX{i}","conditional_probability":p,"annual_frequency":1e-3*p,"release_frequency_a_inv":1e-3,"probability_definition":"Explicit joint: imm .1; no-imm*delay .9*.2; neither .9*.8"}) for i,p in enumerate((.1,.18,.72)))
    r=case.model_copy(update={"scenarios":rows})
    assert not validate_risk_inputs(r)
    out=calculate_risk(r)
    assert out.individual_risk[0].risk_a_inv==pytest.approx(out.contributions[0].death_probability*1e-3,abs=1e-15)


@pytest.mark.parametrize("prob,passed",[(1+5e-13,False),(.9999999999995,True),(.999999999,False)])
def test_probability_tolerance(case,prob,passed):
    # Greater than 1 violates the single-probability domain before sum tolerance.
    if prob>1:
        with pytest.raises(ValueError):case.scenarios[0].model_copy(update={"conditional_probability":prob})
        return
    s=case.scenarios[0].model_copy(update={"conditional_probability":prob,"annual_frequency":prob*1e-4})
    assert (not validate_risk_inputs(case.model_copy(update={"scenarios":(s,)})))==passed


def test_variants_not_counted_twice(case):
    a=case.scenarios[0];b=a.model_copy(update={"model_variant_id":"alternative"})
    assert any(i.code=="duplicate_physical_event" for i in validate_risk_inputs(case.model_copy(update={"scenarios":(a,b)})))
    b=b.model_copy(update={"selected_for_risk":False})
    single=calculate_risk(case);selected=calculate_risk(case.model_copy(update={"scenarios":(a,b)}))
    assert selected.individual_risk==single.individual_risk
    assert len(selected.contributions)==len(single.contributions)


def test_same_event_second_group_blocked(case):
    s=case.scenarios[0];other=s.model_copy(update={"scenario_id":"other","mutual_exclusion_group":"other","frequency_allocation_group":"second"})
    assert calculate_risk(case.model_copy(update={"scenarios":(s,other)})).execution_status=="blocked"


def test_duplicate_factor_and_false_frequency(case):
    s=case.scenarios[0].model_copy(update={"factor_ids":("x","x"),"annual_frequency":.2})
    codes={i.code for i in validate_risk_inputs(case.model_copy(update={"scenarios":(s,)}))}
    assert {"probability_balance_error","risk_balance_error"}<=codes


def test_missing_population_keeps_ir(make_case):
    r=make_case(values=(.4,),basis="death_probability").model_copy(update={"population":None})
    out=calculate_risk(r)
    assert out.individual_risk[0].risk_a_inv==pytest.approx(4e-5)
    assert out.scenario_fatalities[0].expected_fatalities is None
    assert out.societal_quality_status=="INVALID" and out.fn_curve==()


def test_population_conservative_weights_and_duplicates(make_case):
    r=make_case(values=(.1,.2),basis="death_probability")
    pop=r.population[0].model_copy(update={"population_count":100,"allocations":(PopulationAllocation(risk_point_id="P0",weight=.25),PopulationAllocation(risk_point_id="P1",weight=.75))})
    result=calculate_risk(r.model_copy(update={"population":(pop,)}))
    assert result.scenario_fatalities[0].expected_fatalities==pytest.approx(17.5)
    bad=r.model_copy(update={"population":(pop,pop)})
    assert calculate_risk(bad).execution_status=="blocked"


def test_fn_monotone_zero_and_empty(make_case):
    r=make_case(values=(.2,),basis="death_probability")
    d=r.datasets[0];s=r.scenarios[0]
    ds=[];ss=[]
    for i,pd in enumerate((.2,.5,0)):
        ds.append(d.model_copy(update={"result_dataset_id":f"D{i}","values":(d.values[0].model_copy(update={"value":pd,"value_status":"exact_zero" if pd==0 else "valid"}),)}))
        ss.append(s.model_copy(update={"physical_event_id":f"E{i}","scenario_id":f"S{i}","result_dataset_id":f"D{i}","frequency_allocation_group":f"A{i}","mutual_exclusion_group":f"M{i}"}))
    out=calculate_risk(r.model_copy(update={"datasets":tuple(ds),"scenarios":tuple(ss)}))
    assert [p.n_threshold for p in out.fn_curve]==[7,17]
    assert [p.exceedance_frequency_a_inv for p in out.fn_curve]==[2e-4,1e-4]
    assert build_fn((),r.fn_strategy)==()
    zero=s.model_copy(update={"annual_frequency":0,"release_frequency_a_inv":0})
    assert calculate_risk(r.model_copy(update={"scenarios":(zero,)})).fn_curve[0].exceedance_frequency_a_inv==0
    assert calculate_risk(r.model_copy(update={"scenarios":()})).execution_status=="blocked"


def test_group_trace_and_order_invariance(case):
    a=case.scenarios[0];b=a.model_copy(update={"scenario_id":"B","physical_event_id":"B","frequency_allocation_group":"B","mutual_exclusion_group":"B","annual_frequency":2e-4,"release_frequency_a_inv":2e-4})
    x=calculate_risk(case.model_copy(update={"scenarios":(a,b)}));y=calculate_risk(case.model_copy(update={"scenarios":(b,a)}))
    assert x.individual_risk==y.individual_risk and x.contributions==y.contributions
    assert {g.group_kind for g in x.grouped_risk}=={"scenario","physical_event","consequence_type"}
    assert x.input_sha256 and x.traceability


def test_scenario_id_cannot_alias_two_independent_events(case):
    s=case.scenarios[0]
    other=s.model_copy(update={"physical_event_id":"OTHER","model_variant_id":"OTHER","mutual_exclusion_group":"OTHER","frequency_allocation_group":"OTHER"})
    result=calculate_risk(case.model_copy(update={"scenarios":(s,other)}))
    assert result.execution_status=="blocked"
    assert any(i.code=="duplicate_physical_event" and i.field=="scenario_id" for i in result.issues)


def test_derived_overflow_is_structured_failure(make_case):
    r=make_case(values=(1,1),basis="death_probability")
    populations=tuple(p.model_copy(update={"population_count":1e308}) for p in r.population)
    out=calculate_risk(r.model_copy(update={"population":populations}))
    assert out.execution_status=="failed"
    assert any(i.code=="numerical_error" for i in out.issues)


def test_population_unknown_and_natural_underflow_are_distinct(make_case):
    r=make_case(values=(0,),basis="death_probability")
    d=r.datasets[0]
    d=d.model_copy(update={"values":(d.values[0].model_copy(update={"value_status":"natural_underflow"}),)})
    out=calculate_risk(r.model_copy(update={"datasets":(d,),"population":(r.population[0].model_copy(update={"population_count":None}),)}))
    assert out.individual_risk[0].risk_a_inv==0
    assert out.scenario_fatalities[0].expected_fatalities is None
    assert out.fn_curve==()
    assert {"natural_underflow","population_incomplete"}<={i.code for i in out.issues}
    assert any(t.key=="population[0]" for t in out.traceability)
