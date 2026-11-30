from dataclasses import replace
import hashlib
import math
import numpy as np
import pytest
from modules.module5_risk.contracts import *
from modules.module5_risk.adapters import *
from modules.module5_risk.mapping import map_value
from modules.module5_risk.criteria import judge_fn,judge_individual_risk
from modules.module5_risk.synthetic_adapter import ingest_synthetic_publication
from modules.module5_risk.service import calculate_risk


def test_real_steady_readonly_adapter(standard_data):
    from modules.module2_scenario.service import build_snapshot
    from modules.module3_dispersion.kernel import run_dispersion
    snapshot,_=build_snapshot(standard_data)
    result=run_dispersion(snapshot)
    raw=snapshot.model_dump_json().encode('utf-8')
    original=result.component_concentration_kg_m3.copy()
    d=adapt_steady_m3(result,snapshot,result_dataset_id="M3-D",source_record_id="S",input_bytes=raw)
    assert len(d.values)==861
    assert d.input_sha256==hashlib.sha256(raw).hexdigest()
    h2s=original[result.component_ids.index('H2S')].ravel()
    assert np.array_equal(np.array([v.value for v in d.values]),h2s)
    assert np.array_equal(result.component_concentration_kg_m3,original)
    assert d.grid.points[41].global_y_m>d.grid.points[0].global_y_m
    with pytest.raises(RiskError):adapt_steady_m3(replace(result,snapshot_id="wrong"),snapshot,result_dataset_id="x",source_record_id="s",input_bytes=raw)
    with pytest.raises(RiskError):adapt_steady_m3(replace(result,x_global_m=result.x_global_m.T),snapshot,result_dataset_id="x",source_record_id="s",input_bytes=raw)


def test_synthetic_and_real_m4_separation(case):
    d=case.datasets[0]
    assert ingest_synthetic_publication(d)==d
    with pytest.raises(RiskError):ingest_m4_publication(d)
    real=d.model_copy(update={"synthetic":False,"model_version":"m4_jet_fire_v1.0","source_schema_version":"m4_jet_fire_input_v1.0"})
    # V1.3 no longer treats a caller-labelled naked field as a publication.
    with pytest.raises(RiskError,match='full'):ingest_m4_publication(real)
    with pytest.raises(RiskError):ingest_synthetic_publication(real)


def test_existing_m4_radii_are_not_reverse_solved():
    from modules.module4_fire_explosion.contracts import VceResult
    r=VceResult(scenario_id="s",explosion_source_id="src",calculation_status="success",model_version="m4_vce_tno_v1.0",source_x_m=0,source_y_m=0,source_z_m=0,r0=1,flammable_volume_m3=1,combustion_energy_j=3500000,sachs_length_scale_m=3,cell_results=(),minor_injury_radius_m=10,severe_injury_radius_m=5,fatality_radius_m=1,tno_dataset_version="reference-only")
    with pytest.raises(RiskError) as exc:adapt_current_m4_result(r)
    assert exc.value.issue.code=="continuous_m4_interface_missing"


def test_bilinear_independent_and_unknown(case):
    points=tuple(RiskPoint(point_id=str(i),global_x_m=x,global_y_m=y,evaluation_height_m=1.5) for i,(x,y) in enumerate(((0,0),(10,0),(0,10),(10,10))))
    grid=case.risk_grid.model_copy(update={"points":points,"support_type":"node"})
    values=tuple(ConsequenceValue(point_id=str(i),value=v,value_status="valid" if v else "exact_zero",source_state="valid") for i,v in enumerate((0,10,20,30)))
    d=case.datasets[0].model_copy(update={"grid":grid,"values":values})
    p=RiskPoint(point_id="center",global_x_m=5,global_y_m=5,evaluation_height_m=1.5)
    assert map_value(d,p,grid,"bilinear_valid").value==15
    unknown=values[0].model_copy(update={"value":None,"value_status":"unknown","source_state":"unsolved_gap"})
    assert map_value(d.model_copy(update={"values":(unknown,*values[1:])}),p,grid,"bilinear_valid").value is None
    changed=values[0].model_copy(update={"source_state":"front_not_arrived"})
    assert map_value(d.model_copy(update={"values":(changed,*values[1:])}),p,grid,"bilinear_valid").source_state=="state_discontinuity"
    assert map_value(d,p.model_copy(update={"global_x_m":20}),grid,"bilinear_valid").value is None
    assert map_value(d,p.model_copy(update={"evaluation_height_m":2}),grid,"bilinear_valid").value is None


def test_crs_mismatch_and_missing_field(case):
    changed=case.risk_grid.model_copy(update={"crs_definition":"another origin"})
    assert calculate_risk(case.model_copy(update={"risk_grid":changed})).execution_status=="blocked"
    data=case.model_dump();del data['datasets'][0]['source_schema_version']
    assert calculate_risk(data).execution_status=="blocked"


@pytest.mark.parametrize("change",[{"model_version":"unregistered"},{"source_schema_version":"v99"},{"execution_status":"failed"}])
def test_upstream_gate(case,change):
    r=case.model_copy(update={"datasets":(case.datasets[0].model_copy(update=change),)})
    assert calculate_risk(r).execution_status=="blocked"


def test_synthetic_cannot_claim_formal_quality(case):
    r=case.model_copy(update={"datasets":(case.datasets[0].model_copy(update={"quality_status":"FORMAL"}),)})
    assert calculate_risk(r).execution_status=="blocked"


def criteria(approval="draft"):
    return RiskCriteriaConfig(criteria_config_id="C",config_version="test-v1",standard_name="SYNTHETIC NOT GB",standard_version="test-only",applicability="Synthetic target only",source_record_id="SRC",approval_status=approval,approval_record_id="TEST" if approval=="approved" else None,ir_thresholds=(IRThreshold(target_category="test_target",value_a_inv=1e-5),),fn_control_points=(FNCriterionPoint(n=1,lower_a_inv=1e-4,upper_a_inv=1e-3),FNCriterionPoint(n=100,lower_a_inv=1e-6,upper_a_inv=1e-5)),interpolation_method="log_log_linear",ir_equality="acceptable",lower_equality="acceptable",upper_equality="unacceptable",out_of_range_policy="NOT_JUDGED",fn_strategy="ceil_after_scenario_total_candidate")


def test_criteria_external_approval_quality_and_equality(case,tmp_path):
    c=criteria();p=tmp_path/'criteria.json';c.to_json_file(p)
    assert RiskCriteriaConfig.from_json_file(p)==c
    assert judge_individual_risk(1e-6,"test_target",c,quality_status="FORMAL")=="NOT_JUDGED"
    approved=criteria("approved")
    assert judge_individual_risk(1e-5,"test_target",approved,quality_status="FORMAL")=="acceptable"
    assert judge_individual_risk(1e-6,"test_target",approved,quality_status="SCREENING_ONLY")=="NOT_JUDGED"
    assert judge_individual_risk(1e-6,"unknown_category",approved,quality_status="FORMAL")=="NOT_JUDGED"
    out=calculate_risk(case.model_copy(update={"criteria":approved}))
    assert out.judgement_status=="NOT_JUDGED" and all(p.judgement_status=="NOT_JUDGED" for p in out.individual_risk)


def test_fn_log_control_points_no_extrapolation():
    c=criteria("approved");kwargs=dict(quality_status="FORMAL",fn_strategy="ceil_after_scenario_total_candidate")
    assert judge_fn(10,5e-5,c,**kwargs)=="tolerable_subject_to_controls"
    assert judge_fn(1,1e-3,c,**kwargs)=="unacceptable"
    assert judge_fn(101,1e-6,c,**kwargs)=="NOT_JUDGED"
    with pytest.raises(ValueError):c.model_copy(update={"fn_control_points":tuple(reversed(c.fn_control_points))})


def test_m5_never_calls_upstream_routes(case,monkeypatch):
    import modules.module3_dispersion.router as m3
    import modules.module4_fire_explosion.router as m4
    def fail(*a,**kw):raise AssertionError("Risk processing must not call a consequence solver")
    monkeypatch.setattr(m3,'route_module3',fail);monkeypatch.setattr(m4,'route_module4',fail)
    out=calculate_risk(case)
    assert out.execution_status=="succeeded"
