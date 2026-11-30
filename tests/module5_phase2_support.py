"""Synthetic risk drivers, reusing existing phase-1 and frozen D09 inputs."""
from pathlib import Path
import importlib.util
import json

SOURCE = Path(__file__).resolve().parents[1]
PROJECT = SOURCE.parent
spec = importlib.util.spec_from_file_location('m5_phase1_test_factory',SOURCE/'tests/unit/module5/conftest.py')
old = importlib.util.module_from_spec(spec)
spec.loader.exec_module(old)

from modules.module5_risk.phase2_contracts import RiskRequestV13, CriteriaV13


def criteria():
    return CriteriaV13.from_json_file(SOURCE/'src/modules/module5_risk/data/criteria_owner_20260926_v1.3.json')


def upgrade_development_request(data):
    """EXPLICIT TEST-ONLY identity registration. Not an automatic production migration."""
    data = json.loads(json.dumps(data))
    data.update(schema_version='m5_risk_exchange_v1.3',fn_strategy='ceil_after_scenario_total',
                selected_scenario_ids=[s['scenario_id'] for s in data['scenarios'] if s['selected_for_risk']],
                target_classifications=[],ir_qualification=None)
    for s in data['scenarios']:
        s.update(release_scenario_id='TEST-RELEASE-'+s['physical_event_id'],
                 event_branch_id='TEST-LEAF-'+s['scenario_id'],met_bin_id='TEST-JOINT-MET')
    first = data['scenarios'][0]
    data['frequency_trees']=[dict(frequency_allocation_group=first['frequency_allocation_group'],
        release_scenario_id=first['release_scenario_id'],exhaustive=True,residual_probability=0,
        source_record_id=first['frequency_source_id'])]
    for e in data['exposures']:
        e['zero_exposure_evidence_id']=None
    return data


def make_v13(kind='jet_fire', values=(1000.,2000.), *, with_criteria=True):
    data = upgrade_development_request(old.make_request(kind,values).model_dump(mode='json'))
    for g in (data['risk_grid'],data['datasets'][0]['grid']):
        for p in g['points']:
            p.update(evaluation_height_m=0,target_category=None)
    if kind=='toxic_dispersion':
        data['effects'][0].update(a=-11.5,b=1,n=1.9,intensity_unit='mg/m³',time_unit='min',
                                  version='h2s-fixed-owner-profile',duration_max_s=1800)
    if with_criteria:
        config=criteria()
        data['criteria']=config.model_dump(mode='json')
        data['sources'].append(dict(record_id=config.source_record_id,version='test-source-v1',
            locator='Synthetic test driver for owner-approved criteria; not field approval',sha256_value='d'*64,
            approval_status='approved',approval_record_id='test-only'))
    return RiskRequestV13.model_validate(data)


def d09_request(kind):
    path=PROJECT/f'04_计算与测试结果/46_D09空间效应发布与真实联调_V0.1/samples/{kind}/risk_request_development.json'
    data=upgrade_development_request(json.loads(path.read_text(encoding='utf-8')))
    data['m4_publications_json']=[(path.parent/'publication_m4_effect_field_v1.0.json').read_text(encoding='utf-8')]
    return RiskRequestV13.model_validate(data)
