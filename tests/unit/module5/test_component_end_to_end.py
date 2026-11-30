"""Synthetic publication -> effect -> frequency -> IR -> continuous Ns -> FN."""
import pytest
from modules.module5_risk.contracts import RiskRequest
from modules.module5_risk.results import RiskRunResult
from modules.module5_risk.service import calculate_risk
from modules.module5_risk.synthetic_adapter import ingest_synthetic_publication,SYNTHETIC_INTERFACE_NOTICE


def test_synthetic_end_to_end_and_json_null(make_case,tmp_path):
    r=make_case(values=(.4,),basis="death_probability")
    ingest_synthetic_publication(r.datasets[0])
    p=tmp_path/'input.json';r.to_json_file(p)
    out=calculate_risk(RiskRequest.from_json_file(p))
    assert out.execution_status=="succeeded"
    assert out.contributions[0].death_probability==.4 # No second Probit conversion.
    assert out.individual_risk[0].risk_a_inv==pytest.approx(4e-5)
    assert out.scenario_fatalities[0].expected_fatalities==pytest.approx(13.2)
    assert out.fn_curve[0].n_threshold==14
    assert out.fn_curve[0].exceedance_frequency_a_inv==1e-4
    assert any(i.message==SYNTHETIC_INTERFACE_NOTICE for i in out.issues)
    op=tmp_path/'output.json';out.to_json_file(op)
    assert RiskRunResult.from_json_file(op)==out
    unknown=make_case(values=(None,))
    out2=calculate_risk(unknown)
    assert RiskRunResult.model_validate_json(out2.model_dump_json()).individual_risk[0].risk_a_inv is None


def test_mismatched_upstream_pd_not_reprocessed(make_case):
    r=make_case(values=(.4,),basis="death_probability")
    r=r.model_copy(update={"datasets":(r.datasets[0].model_copy(update={"exposure_config_id":"wrong"}),)})
    out=calculate_risk(r)
    assert out.execution_status=="blocked"
    assert any(i.code=="traceability_mismatch" for i in out.issues)
