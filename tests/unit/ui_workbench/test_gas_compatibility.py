import copy
import pytest
from leak_risk_desktop.gas_compatibility import *

def rows(a=90,b=10):
    return [dict(component_id='CH4',mole_fraction=a/100,molar_mass_kg_mol=.0160425),
            dict(component_id='H2S',mole_fraction=b/100,molar_mass_kg_mol=.034081)]

@pytest.mark.parametrize('kind',['order','unit','zero','alias','float','description'])
def test_equivalent_representation(kind):
    a=rows();b=copy.deepcopy(a);unit='mol/mol'
    if kind=='order':b.reverse()
    if kind=='unit':
        unit='mol%'
        for x in b:x['mol_percent']=x.pop('mole_fraction')*100
    if kind=='zero':b.append(dict(component_id='CO2',mole_fraction=0))
    if kind=='alias':b[0]['component_id']='C1'
    if kind=='float':b[0]['mole_fraction']+=1e-16
    if kind=='description':b[0].update(component_name='显示名变化',notes='说明',saved_at='2026')
    assert compare_components(a,b,historical_unit=unit).status=='compatible'

@pytest.mark.parametrize('delta',[1e-6,.01,2])
def test_physical_methane_h2s_changes_are_blocked(delta):
    c=compare_components(rows(90-delta,10+delta),rows())
    assert c.status=='mismatch' and len(c.differences)==2

def test_other_components_and_molar_mass_are_physics():
    a=rows();a[1]['component_id']='N2';b=copy.deepcopy(a);b[1]['component_id']='CO2'
    assert compare_components(a,b).status=='mismatch'
    b=copy.deepcopy(a);b[1]['molar_mass_kg_mol']+=1e-7
    assert '摩尔质量' in compare_components(a,b).message

def test_c6plus_is_not_nhexane_and_alias_merges():
    a=rows();a[1]['component_id']='C6+';b=copy.deepcopy(a);b[1]['component_id']='C6plus'
    assert compare_components(a,b).status=='compatible'
    b[1]['component_id']='nC6';assert compare_components(a,b).status=='mismatch'
    b=rows(45,10);b.append(dict(b[0],component_id='C1'))
    assert compare_components(rows(),b).status=='compatible'

@pytest.mark.parametrize('bad',[None,[],[{'component_id':'CH4','mole_fraction':.9}],rows(80,10),rows(float('nan'),10)])
def test_missing_or_invalid_history_is_unverifiable(bad):
    c=compare_components(rows(),bad)
    assert c.status=='unverifiable' and '无法确认' in c.message
    assert '不一致，不能' not in c.message

def test_units_never_guessed_and_current_invalid_not_normalised():
    assert compare_components(rows(1,0),rows()).status=='unverifiable'
    assert compare_components(rows(),rows(),historical_unit='unknown').status=='unverifiable'
    assert canonical_components(rows())['normalisation']=='none'

def test_historical_input_recovery_without_new_metadata():
    # Comparison authority is the immutable vector, not a newer fingerprint field.
    old=dict(inputs=dict(components=rows()),metadata={})
    c=compare_components(rows(),old['inputs']['components'])
    assert c.status=='compatible' and c.provenance=='由历史计算输入核对'
    assert 'gas_physical_identity' not in old['metadata']
