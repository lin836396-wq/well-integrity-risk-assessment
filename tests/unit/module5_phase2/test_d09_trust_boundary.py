"""Independent hostile-call regression. Expected decisions are literal policy.

Hashes are recomputed by TEST-SIDE hashlib/json, not a production gate. Inputs
come from archived D09 outputs; assertions of approval are test-only evidence.
"""
from pathlib import Path
import hashlib
import importlib.util
import json

import pytest
from pydantic import ValidationError

from modules.module5_risk import (calculate_risk, calculate_risk_v13,
    validate_risk_inputs, validate_risk_inputs_v13, ingest_m4_publication)
from modules.module5_risk.contracts import RiskError, ConsequenceDataset, RiskRequest
from modules.module5_risk.phase2_contracts import RiskRequestV13
from modules.module5_risk.phase2_policy import selection_hash

spec=importlib.util.spec_from_file_location('d09_trust_test_support',Path(__file__).resolve().parents[2]/'module5_phase2_support.py')
support=importlib.util.module_from_spec(spec);spec.loader.exec_module(support)
KINDS=('jet_fire','fireball','vce')


def source(kind):
    r=support.d09_request(kind).model_dump(mode='json')
    return r,json.loads(r['m4_publications_json'][0])


def fingerprint(d):
    raw=json.dumps({k:v for k,v in d.items() if k!='artifact_sha256'},ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def bind(r,p):
    p['dataset']['artifact_sha256']=fingerprint(p['dataset'])
    r['datasets']=[p['dataset']]
    r['m4_publications_json']=[json.dumps(p,ensure_ascii=False,allow_nan=False)]
    return r


def rewrite_artifacts(p,changes):
    for key in ('input_snapshot_json','upstream_result_json'):
        value=json.loads(p[key]);value.update(changes)
        p[key]=json.dumps(value,ensure_ascii=False,allow_nan=False)
    p['dataset']['input_sha256']=hashlib.sha256(p['input_snapshot_json'].encode()).hexdigest()
    p['upstream_result_sha256']=hashlib.sha256(p['upstream_result_json'].encode()).hexdigest()


def qualify(r):
    for s in r['sources']:
        s.update(approval_status='approved',approval_record_id='TEST-NOT-ENGINEERING-APPROVAL')
    obj=RiskRequestV13.model_validate(r);sid=r['sources'][0]['record_id']
    r['ir_qualification']=dict(scenario_selection_hash=selection_hash(obj),risk_grid_sha256=obj.risk_grid.sha256(),
        scenario_set_version=obj.scenario_set_version,applicability_source_id=sid,mapping_validation_source_id=sid,scope_approval_source_id=sid)


def assert_blocked(r,code=None):
    for validate in (validate_risk_inputs,validate_risk_inputs_v13):
        issues=validate(r)
        assert issues and all(i.field and i.code for i in issues)
        if code:assert code in {i.code for i in issues}
    for calculate in (calculate_risk,calculate_risk_v13):
        out=calculate(r)
        assert out.execution_status=='blocked'
        assert out.ir_quality_status!='FORMAL' and out.societal_quality_status!='FORMAL'
        assert not out.contributions and not out.individual_risk


@pytest.mark.parametrize('kind',KINDS)
def test_complete_envelope_all_public_risk_entries(kind,tmp_path):
    r,p=source(kind)
    path=tmp_path/'发布.json';path.write_text(json.dumps(p,ensure_ascii=False),encoding='utf-8')
    assert ingest_m4_publication(path)==ingest_m4_publication(p)==RiskRequestV13.model_validate(r).datasets[0]
    obj=RiskRequestV13.model_validate_json(json.dumps(r))
    assert not validate_risk_inputs(obj) and not validate_risk_inputs_v13(obj)
    a,b=calculate_risk(obj),calculate_risk_v13(r)
    assert a.execution_status==b.execution_status=='succeeded'
    assert a.contributions==b.contributions
    assert a.ir_quality_status==b.ir_quality_status=='SCREENING_ONLY'
    assert a.societal_quality_status==b.societal_quality_status=='SCREENING_ONLY'


@pytest.mark.parametrize('kind',KINDS)
@pytest.mark.parametrize('consistent_artifacts',[False,True])
def test_high_source_rehash_does_not_restore_admission(kind,consistent_artifacts):
    r,p=source(kind);p['dataset']['m4_publication_trace']['source_xyz_m'][2]=100.0
    if consistent_artifacts:rewrite_artifacts(p,{'source_z_m':100.0})
    bind(r,p)
    with pytest.raises((RiskError,ValidationError)):ingest_m4_publication(p)
    assert_blocked(r,'d09_domain_not_supported' if consistent_artifacts else 'd09_publication_invalid')


@pytest.mark.parametrize('kind',KINDS)
def test_bare_dataset_and_serialized_payload_never_replace_envelope(kind):
    r,p=source(kind)
    for naked in (p['dataset'],ConsequenceDataset.model_validate(p['dataset'])):
        with pytest.raises(RiskError) as e:ingest_m4_publication(naked)
        assert e.value.issue.code=='d09_publication_required'
    r['m4_publications_json']=[]
    assert_blocked(r,'d09_publication_required')
    r['m4_publications_json']=[json.dumps(p['dataset'])]
    assert_blocked(r,'d09_publication_invalid')


@pytest.mark.parametrize('kind',KINDS)
def test_non_ground_receiver_cannot_carry_valid_effect(kind):
    r,p=source(kind);p['dataset']['grid']['points'][0]['evaluation_height_m']=1.5
    bind(r,p)
    with pytest.raises(RiskError):ingest_m4_publication(p)
    assert_blocked(r,'d09_domain_not_supported')


def test_horizontal_jet_with_rebound_artifacts_is_not_radial_field():
    r,p=source('jet_fire')
    inp=json.loads(p['input_snapshot_json']);inp.update(jet_direction='horizontal',jet_azimuth_deg_clockwise_from_positive_y=0.0)
    # Frozen horizontal contract requires the source-to-leak distance semantics;
    # preserve the rest of the original input and leave original numeric result.
    p['input_snapshot_json']=json.dumps(inp)
    p['dataset']['input_sha256']=hashlib.sha256(p['input_snapshot_json'].encode()).hexdigest()
    res=json.loads(p['upstream_result_json']);res['jet_direction']='horizontal'
    p['upstream_result_json']=json.dumps(res)
    p['upstream_result_sha256']=hashlib.sha256(p['upstream_result_json'].encode()).hexdigest()
    bind(r,p)
    with pytest.raises(RiskError) as error:ingest_m4_publication(p)
    assert error.value.issue.code=='d09_domain_not_supported'
    assert_blocked(r,'d09_domain_not_supported')


@pytest.mark.parametrize('change',['pool','model','schema','unit','origin_missing','origin_unknown','digest','input','result','publisher','scenario','crs','duplicate'])
def test_publication_binding_and_identity_fail_closed(change):
    r,p=source('vce');d=p['dataset']
    if change=='pool':d['consequence_type']='pool_fire'
    elif change=='model':d['model_version']='m4_jet_fire_v1.0'
    elif change=='schema':p['schema_version']='m4_effect_field_v9'
    elif change=='unit':d['pressure_basis']='absolute'
    elif change=='origin_missing':del d['m4_publication_trace']['input_data_origin']
    elif change=='origin_unknown':d['m4_publication_trace']['input_data_origin']='unknown'
    elif change=='input':p['input_snapshot_json']='{}'
    elif change=='result':p['upstream_result_json']='{}'
    elif change=='publisher':d['implementation_revision']='invented'
    elif change=='scenario':d['m4_publication_trace']['scenario_id']='different'
    bind(r,p)
    if change=='digest':
        p['dataset']['artifact_sha256']='0'*64;r['datasets']=[p['dataset']];r['m4_publications_json']=[json.dumps(p)]
    elif change=='crs':r['datasets'][0]['grid']['crs_definition']='unbound coordinate system'
    elif change=='duplicate':r['m4_publications_json']*=2
    assert_blocked(r)


@pytest.mark.parametrize('kind',KINDS)
@pytest.mark.parametrize('label,qualification',[('FORMAL',False),('SCREENING_ONLY',True),('FORMAL',True)])
def test_development_origin_cannot_be_laundered(kind,label,qualification):
    r,p=source(kind);p['dataset']['quality_status']=label;bind(r,p)
    if qualification:qualify(r)
    if label=='FORMAL':assert_blocked(r,'d09_publication_invalid')
    else:
        for entry in (calculate_risk,calculate_risk_v13):
            out=entry(r)
            assert out.execution_status=='succeeded'
            assert out.ir_quality_status==out.societal_quality_status=='SCREENING_ONLY'
            assert all(x.quality_status=='SCREENING_ONLY' for x in out.individual_risk)


@pytest.mark.parametrize('origin',['synthetic','demo','test','fixture','unknown',''])
def test_unregistered_development_origin_not_formal(origin):
    r,p=source('fireball');qualify(r)
    p['dataset']['m4_publication_trace']['input_data_origin']=origin
    bind(r,p)
    assert_blocked(r,'input_contract_error')


@pytest.mark.parametrize('qualification',[False,True])
def test_engineering_supplied_d09_still_inherits_screening_ceiling(qualification):
    r,p=source('vce');p['dataset']['m4_publication_trace']['input_data_origin']='engineering_supplied'
    bind(r,p)
    if qualification:qualify(r)
    out=calculate_risk(r)
    assert out.execution_status=='succeeded'
    assert out.ir_quality_status==out.societal_quality_status=='SCREENING_ONLY'


@pytest.mark.parametrize('kind',KINDS)
def test_history_cannot_upgrade_or_mix_with_v13(kind):
    path=support.PROJECT/f'04_计算与测试结果/46_D09空间效应发布与真实联调_V0.1/samples/{kind}/risk_request_development.json'
    old=RiskRequest.from_json_file(path)
    out=calculate_risk(old)
    assert out.execution_status=='succeeded' and out.quality_status=='SCREENING_ONLY'
    assert any(t.key=='business_path' and 'historical_replay_only' in t.value for t in out.traceability)
    assert calculate_risk_v13(old.model_dump()).execution_status=='blocked'
    upgraded=support.upgrade_development_request(old.model_dump(mode='json'))
    assert_blocked(upgraded,'d09_publication_required')
    mixed=old.model_dump();mixed['m4_publications_json']=source(kind)[0]['m4_publications_json']
    assert calculate_risk(mixed).execution_status=='blocked'
    fake=old.model_dump(mode='json');fake['datasets'][0]['quality_status']='FORMAL'
    fake['datasets'][0]['artifact_sha256']=fingerprint(fake['datasets'][0])
    assert calculate_risk(fake).execution_status=='blocked'


@pytest.mark.parametrize('kind',['jet_fire','vce'])
@pytest.mark.parametrize('distance',['singular','out_of_domain'])
def test_finite_values_cannot_claim_singular_or_outside_domain(kind,distance):
    r,p=source(kind);d=p['dataset'];sx,sy,_=d['m4_publication_trace']['source_xyz_m']
    d['grid']['points'][0].update(global_x_m=sx+(0 if distance=='singular' else 1e12),global_y_m=sy)
    bind(r,p)
    with pytest.raises(RiskError) as e:ingest_m4_publication(p)
    assert e.value.issue.code=='d09_domain_not_supported'
    assert_blocked(r,'d09_domain_not_supported')


def test_forged_tno_domain_and_digest_cannot_broaden_domain():
    r,p=source('vce');p['normalized_distance_max']=1e100;bind(r,p)
    assert_blocked(r,'publication_binding_mismatch')


def test_null_remains_unknown_not_zero():
    r,p=source('fireball');d=p['dataset']
    d['values'][0].update(value=None,value_status='unknown',source_state='not_covered')
    d['m4_publication_trace']['completeness']='partial_at_requested_points';bind(r,p)
    assert ingest_m4_publication(p).values[0].value is None
    out=calculate_risk(r)
    assert out.execution_status=='blocked' and out.individual_risk[0].risk_a_inv is None
    assert out.societal_quality_status=='INVALID' and not out.fn_curve


def test_zero_is_distinct_from_missing_and_envelope_is_immutable():
    r,p=source('fireball');d=p['dataset']
    d['values'][0].update(value=0.0,value_status='exact_zero',source_state='test_explicit_zero')
    bind(r,p);obj=RiskRequestV13.model_validate(r)
    assert calculate_risk(obj).individual_risk[0].risk_a_inv==0
    with pytest.raises(ValidationError):obj.m4_publications_json=()
    altered=obj.model_copy(update={'m4_publications_json':()})
    assert calculate_risk(altered).execution_status=='blocked'


@pytest.mark.parametrize('kind',KINDS)
def test_forged_object_is_defensively_revalidated(kind):
    from contracts.m4_effect_field import M4EffectPublication
    r,p=source(kind)
    obj=M4EffectPublication.model_validate(p)
    object.__setattr__(obj.dataset.m4_publication_trace,'source_xyz_m',(0.,0.,100.))
    with pytest.raises((ValidationError,RiskError)):ingest_m4_publication(obj)
    req=RiskRequestV13.model_validate(r)
    object.__setattr__(req,'m4_publications_json',())
    assert_blocked(req,'d09_publication_required')


def test_domain_is_checked_even_if_global_unsupported_geometry_has_only_nulls():
    r,p=source('fireball');d=p['dataset']
    d['m4_publication_trace']['source_xyz_m'][2]=100.0
    rewrite_artifacts(p,{'source_z_m':100.0})
    for value in d['values']:value.update(value=None,value_status='unknown',source_state='unsupported_source_elevation')
    d['m4_publication_trace']['completeness']='no_valid_requested_points'
    bind(r,p)
    # Data reader may preserve publisher nulls, but V1.3 risk entry rejects domain.
    assert all(v.value is None for v in ingest_m4_publication(p).values)
    assert_blocked(r,'d09_domain_not_supported')


def test_internal_legacy_reader_is_not_a_v13_credential():
    import modules.module5_risk as api
    from modules.module5_risk.adapters import _ingest_m4_historical_dataset
    r,p=source('vce')
    d=_ingest_m4_historical_dataset(p['dataset'])
    assert '_ingest_m4_historical_dataset' not in api.__all__
    r['datasets']=[d.model_dump(mode='json')];r['m4_publications_json']=[]
    assert_blocked(r,'d09_publication_required')


def test_publication_context_cannot_be_rebound_to_different_source_scenario():
    r,p=source('vce');d=p['dataset']
    d['m4_publication_trace']['scenario_id']='other-scenario'
    r['scenarios'][0]['scenario_id']='other-scenario'
    r['selected_scenario_ids']=['other-scenario']
    bind(r,p)
    assert_blocked(r,'input_contract_error')


@pytest.mark.parametrize('change',['direction','time_mode','numeric_string','numeric_bool','nonfinite','huge_integer'])
def test_embedded_metadata_not_just_self_hashed(change):
    r,p=source('jet_fire');res=json.loads(p['upstream_result_json'])
    if change=='direction':res['jet_direction']='horizontal'
    elif change=='time_mode':p['dataset']['time_mode']='event_peak'
    elif change=='numeric_string':res['flame_length_m']='123.0'
    elif change=='numeric_bool':res['flame_length_m']=True
    elif change=='nonfinite':res['flame_length_m']=1e308
    elif change=='huge_integer':res['flame_length_m']=10**400
    p['upstream_result_json']=json.dumps(res)
    if change=='nonfinite':p['upstream_result_json']=p['upstream_result_json'].replace('1e+308','1e999')
    p['upstream_result_sha256']=hashlib.sha256(p['upstream_result_json'].encode()).hexdigest()
    bind(r,p)
    assert_blocked(r,'publication_binding_mismatch')
