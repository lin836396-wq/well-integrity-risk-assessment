import copy
import pytest
from services.event_overlay import EventContribution,FrequencyBasis,overlay_events

def event(sid='a',rate=.02,ps=(.1,.5),n=2):
    return dict(project_id='internal-fixture',scenario_id=sid,result_id='result-'+sid,version='fixture1',
                frequency=dict(frequency_a_inv=rate,source_id='internal-hand-check',initial_frequency_included=True,included=['weather','wind_direction','ignition_branch']),
                crs={'id':'explicit-test-local'},evaluation_height_m=0.,points=[['0',0.,0.],['1',1.,0.]],death_probabilities=ps,
                fatalities_n=n,fatalities_basis='internal manually counted test only')

def test_independent_hand_calculation_and_immutability():
    a,b=event(),event('b',.03,(.4,.2),5);before=copy.deepcopy([a,b]);r=overlay_events([a,b])
    assert [p['risk_a_inv'] for p in r['individual_risk']]==pytest.approx([.014,.016])
    assert r['fn_curve']==[dict(n=1,f_a_inv=.05),dict(n=2,f_a_inv=.05),dict(n=5,f_a_inv=.03)]
    assert [a,b]==before and r['mapping_method']=='identity_exact_grid'

@pytest.mark.parametrize('key',['scenario_id','result_id','version','frequency','crs','evaluation_height_m','points','fatalities_basis'])
def test_legacy_missing_fields_blocked(key):
    a=event();a.pop(key)
    with pytest.raises(ValueError):overlay_events([a])

@pytest.mark.parametrize('key,value',[('crs',{'id':'other'}),('evaluation_height_m',1.),('points',[['0',0.,0.],['1',2.,0.]]),('project_id','other')])
def test_incompatible_spatial_inputs_rejected(key,value):
    a,b=event(),event('b');b[key]=value
    with pytest.raises(ValueError,match='不兼容'):overlay_events([a,b])

@pytest.mark.parametrize('key',['scenario_id','result_id'])
def test_duplicate_identity_rejected(key):
    a,b=event(),event('b');b[key]=a[key]
    with pytest.raises(ValueError,match='重复'):overlay_events([a,b])

def test_factor_ledger_multiplication_and_duplicate_guard():
    ledger=dict(frequency_a_inv=.1,source_id='fixture',initial_frequency_included=True,included=['weather','wind_direction'],
                remaining=[dict(kind='ignition_branch',factor_id='p',value=.2,source_id='fixture')])
    assert FrequencyBasis.model_validate(ledger).annual()==pytest.approx(.02)
    ledger['included'].append('ignition_branch')
    with pytest.raises(ValueError,match='重复'):FrequencyBasis.model_validate(ledger)
    ledger['included']=[]
    with pytest.raises(ValueError,match='缺少'):FrequencyBasis.model_validate(ledger)

@pytest.mark.parametrize('value',[-.01,1.01,float('nan'),float('inf')])
def test_invalid_probability_rejected(value):
    a=event(ps=(value,.2))
    with pytest.raises(ValueError):overlay_events([a])

def test_unknown_does_not_become_zero():
    a,b=event(ps=(None,0)),event('b',ps=(.1,.2),n=None)
    r=overlay_events([a,b]);assert r['individual_risk'][0]['risk_a_inv'] is None
    assert r['individual_risk'][1]['risk_a_inv']==pytest.approx(.004)
    assert r['fn_curve'] is None
