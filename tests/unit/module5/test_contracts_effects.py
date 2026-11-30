import json
import math
import numpy as np
import pytest
from pydantic import ValidationError
from modules.module5_risk.contracts import *
from modules.module5_risk.effects import *
from modules.module5_risk.service import calculate_risk,validate_risk_inputs


@pytest.mark.parametrize("kind",SUPPORTED_CONSEQUENCES)
def test_four_routes(kind,make_case):
    r=calculate_risk(make_case(kind,values=(2.0,4.0) if kind=="toxic_dispersion" else (10000.0,20000.0)))
    assert r.execution_status=="succeeded"
    assert all(c.death_probability is not None for c in r.contributions)
    assert r.quality_status=="SCREENING_ONLY" and r.judgement_status=="NOT_JUDGED"


@pytest.mark.parametrize("kind",["pool_fire","pool fire","池火","pool-fire","液池火灾","generic_unknown"])
def test_unsupported_types_localized(case,kind):
    data=case.model_dump();data["scenarios"][0]["consequence_type"]=kind
    result=calculate_risk(data)
    assert result.execution_status=="blocked"
    issue=next(i for i in result.issues if i.code=="unsupported_consequence_type")
    assert "scenarios.0" in issue.field and "不支持" in issue.message


@pytest.mark.parametrize("bad",[True,"1",float("nan"),float("inf"),-float("inf")])
def test_numeric_types_all_public_paths(case,bad):
    data=case.scenarios[0].model_dump();data["annual_frequency"]=bad
    for constructor in (lambda:RiskScenario(**data),lambda:RiskScenario.from_dict(data),lambda:RiskScenario.model_validate_json(json.dumps(data)),lambda:case.scenarios[0].model_copy(update={"annual_frequency":bad}),lambda:RiskScenario.model_construct(**data)):
        with pytest.raises((ValueError,TypeError)):constructor()


@pytest.mark.parametrize("bad",["true","false",0,1,None,[],{},np.bool_(True)])
def test_strict_bool(case,bad):
    with pytest.raises(ValidationError):case.scenarios[0].model_copy(update={"selected_for_risk":bad})


def test_immutable_nested_extra_and_roundtrip(case,tmp_path):
    p=tmp_path/'风险输入.json';case.to_json_file(p)
    assert RiskRequest.from_json_file(p)==case
    with pytest.raises(FileExistsError):case.to_json_file(p)
    with pytest.raises(ValidationError):case.datasets[0].values[0].value=3
    with pytest.raises(ValidationError):case.model_copy(update={"extra":1})
    data=case.model_dump();del data["datasets"][0]["unit"]
    assert calculate_risk(data).execution_status=="blocked"


@pytest.mark.parametrize("pr,p",[(4,.15865525393145707),(5,.5),(6,.8413447460685429),(-100,0),(100,1)])
def test_probit_independent(pr,p):assert probit_to_probability(pr)==pytest.approx(p,abs=1e-15)


def test_representable_lower_normal_tail_preserves_positive_probability():
    # Standard normal CDF at -10, tabulated to 15 significant digits.
    assert probit_to_probability(-5) == pytest.approx(7.61985302416047e-24, rel=1e-13, abs=0)


def test_logged_concentration_survives_mapping_conversion_and_export(make_case):
    q = make_case('toxic_dispersion', values=(0.,), unit='kg/m³')
    original = q.datasets[0].values[0]
    assert 'ln_value' not in original.model_dump()
    tail = original.model_copy(update={'value_status':'natural_underflow', 'ln_value':-750.})
    d = q.datasets[0].model_copy(update={'values':(tail,)})
    q = q.model_copy(update={'datasets':(d,)})
    assert RiskRequest.model_validate_json(q.model_dump_json()).datasets[0].values[0].ln_value == -750.
    out = calculate_risk(q)
    effect = out.contributions[0].effect_result
    log_c = -750. + math.log(1e6)
    assert effect.converted_intensity == math.exp(log_c) > 0
    assert effect.ln_converted_intensity == log_c
    assert effect.probit == pytest.approx(5 + 2 * log_c + math.log(60.))
    assert effect.death_probability == 0 and effect.value_status == 'natural_underflow'
    bounded = q.effects[0].model_copy(update={'concentration_min':1e-9})
    with pytest.raises(RiskError,match='适用范围'):
        evaluate_fatality(d, 0., value_status='natural_underflow', ln_value=-750., effect=bounded, exposure=q.exposures[0])
    with pytest.raises(ValidationError):
        tail.model_copy(update={'ln_value':-700.})


@pytest.mark.parametrize("v",[0,-1,True,"1",float("nan"),float("inf")])
def test_invalid_log_argument(v):
    with pytest.raises((ValueError,TypeError)):log_dose_probit(v,20,-36.38,2.56,4/3)


@pytest.mark.parametrize("kind",["jet_fire","fireball"])
def test_thermal_fixed20_and_kw_conversion(kind,make_case):
    request=make_case(kind,values=(10,),unit="kW/m²")
    result=calculate_risk(request);e=result.contributions[0].effect_result
    pr=-36.38+2.56*math.log(10000**(4/3)*20)
    expected=.5*(1+math.erf((pr-5)/math.sqrt(2)))
    assert e.exposure_time_s==20 and e.converted_intensity==10000 and e.conversion_factor==1000
    assert e.death_probability==pytest.approx(expected,abs=1e-15)
    exp=ExposureConfig(exposure_config_id="E",version="v",exposure_time_s=2,duration_source_id="SRC",approval_status="approved")
    with pytest.raises(RiskError,match="20"):evaluate_fatality(request.datasets[0],10,value_status="valid",exposure=exp)


def test_steady_toxicity_and_minute_conversion(make_case):
    r=make_case("toxic_dispersion",values=(.002,),unit="kg/m³")
    r=r.model_copy(update={"effects":(r.effects[0].model_copy(update={"time_unit":"min"}),)})
    out=calculate_risk(r);e=out.contributions[0].effect_result
    assert e.probit==pytest.approx(5+math.log(2000**2)) # .002 kg/m3 = 2000 mg/m3; 60s = 1min
    assert e.conversion_factor==1e6


def test_positive_unit_conversion_underflow_is_not_zero(make_case):
    r=make_case("toxic_dispersion",values=(5e-324,))
    e=r.effects[0].model_copy(update={"intensity_unit":"kg/m³"})
    out=calculate_risk(r.model_copy(update={"effects":(e,)}))
    assert out.individual_risk[0].risk_a_inv is None
    assert any(i.code=="numerical_error" for i in out.issues)


def test_upstream_thermal_pd_cannot_bypass_twenty_seconds(make_case):
    r=make_case("fireball",values=(.5,),basis="death_probability")
    out=calculate_risk(r.model_copy(update={"exposures":(r.exposures[0].model_copy(update={"exposure_time_s":5}),)}))
    assert out.execution_status=="blocked"
    assert any(i.code=="thermal_exposure_mismatch" for i in out.issues)
    assert out.traceability


@pytest.mark.parametrize("change",[{"time_mode":"series"},{"model_version":"gaussian_transient_plume_v0.1"}])
def test_dynamic_toxicity_blocked(make_case,change):
    r=make_case("toxic_dispersion",values=(2,));r=r.model_copy(update={"datasets":(r.datasets[0].model_copy(update=change),)})
    out=calculate_risk(r)
    assert out.execution_status=="blocked" and any(i.code=="dynamic_toxicity_not_enabled" for i in out.issues)


@pytest.mark.parametrize("field,value",[("pressure_basis","absolute"),("pressure_orientation","reflected"),("pressure_phase","negative"),("pressure_statistic","impulse"),("unit","unknown")])
def test_vce_reject_semantics(make_case,field,value):
    r=make_case("vce");r=r.model_copy(update={"datasets":(r.datasets[0].model_copy(update={field:value}),)})
    assert calculate_risk(r).execution_status=="blocked"


def test_vce_pa_independent(make_case):
    r=make_case("vce",values=(20,),unit="kPa");out=calculate_risk(r)
    e=out.contributions[0].effect_result
    assert e.probit==pytest.approx(-77.1+6.91*math.log(20000),abs=1e-13)
    assert e.formula_unit=="Pa"


def test_known_zero_not_log_unknown_not_zero(make_case):
    r=calculate_risk(make_case(values=(0,None)))
    assert r.individual_risk[0].risk_a_inv==0
    assert r.individual_risk[1].risk_a_inv is None
    assert r.scenario_fatalities[0].expected_fatalities is None and not r.fn_curve
    assert r.quality_status=="INVALID"
    assert 'null' in r.model_dump_json()


def test_unapproved_and_out_of_range_toxicity(make_case):
    r=make_case("toxic_dispersion",values=(2,))
    no=r.model_copy(update={"effects":(r.effects[0].model_copy(update={"approval_status":"draft"}),)})
    assert calculate_risk(no).execution_status=="blocked"
    range_case=r.model_copy(update={"effects":(r.effects[0].model_copy(update={"concentration_max":1}),)})
    out=calculate_risk(range_case)
    assert out.individual_risk[0].risk_a_inv is None
    assert any(i.code=="effect_out_of_range" for i in out.issues)


def test_forged_nested_object_rechecked(case):
    bad=case.model_copy();object.__setattr__(bad.scenarios[0],"annual_frequency",float('nan'))
    assert calculate_risk(bad).execution_status=="blocked"
