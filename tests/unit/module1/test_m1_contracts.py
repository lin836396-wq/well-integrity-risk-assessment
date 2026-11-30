"""M1-specific contract attacks and explicit fixed input expectations."""
import json
import math
import pytest
from pydantic import ValidationError
from module1_support import graph,source_data
from modules.module1_basic_data.contracts import (
    GasComponent,GasMixture,CoordinateSystem,RecordRef,SourceRecord,PublicationBundle,canonical,digest)

def component(**changes):
    return dict(component_id='H2S',component_name='硫化氢',mole_fraction=.1,molar_mass_kg_mol=.034081,property_source_id='s',**changes)

@pytest.mark.parametrize('bad',[True,False,'0.1',None,float('nan'),float('inf'),-float('inf'),[],{}])
def test_real_strict_at_all_construction_paths(bad):
    data=component();data['mole_fraction']=bad
    for build in (lambda:GasComponent(**data),lambda:GasComponent.from_dict(data),
                  lambda:GasComponent.model_construct(**data),
                  lambda:GasComponent(**component()).model_copy(update={'mole_fraction':bad})):
        with pytest.raises((ValueError,TypeError)):build()
    if not isinstance(bad,float) or math.isfinite(bad):
        with pytest.raises(ValueError):GasComponent.from_json(json.dumps(data))

def test_numpy_boolean_not_numeric():
    import numpy as np
    with pytest.raises(ValueError):GasComponent(**{**component(),'mole_fraction':np.bool_(True)})

@pytest.mark.parametrize('value',[True,'1',1.,0,-1])
def test_version_strict(value):
    with pytest.raises(ValueError):RecordRef(kind='well_record',record_id='w',version=value)

def test_nested_freeze_unknown_and_utf8(tmp_path):
    svc,_,b=graph(tmp_path/'m1.db')
    try:
        assert PublicationBundle.from_json(b.to_json())==b
        assert '硫化氢' in b.to_json()
        assert isinstance(b.payload.gas_mixture.components,tuple)
        with pytest.raises(ValidationError):b.payload.gas_mixture.components[0].mole_fraction=.2
        for extra in ('pool_fire','release_rate_kg_s','population_grid','calculation_mode'):
            with pytest.raises(ValueError):PublicationBundle(**{**b.model_dump(),extra:1})
        raw=b.model_dump();raw['payload']['gas_mixture']['components'][0]['mole_fraction']=True
        with pytest.raises(ValueError):PublicationBundle(**raw)
    finally:svc.repository.close()

@pytest.mark.parametrize('reader',[GasComponent.from_json,GasComponent.model_validate_json])
def test_duplicate_json_keys_and_nonfinite_rejected(reader):
    text=json.dumps(component())
    with pytest.raises(ValueError):reader(text[:-1]+',"mole_fraction":0.2}')
    with pytest.raises(ValueError):reader(text.replace('0.1','NaN'))

@pytest.mark.parametrize('edit',[
    {'composition_basis':'mol%'}, {'components':[]},
    {'components':[dict(component(),mole_fraction=1.1)]},
    {'components':[dict(component(),component_id='CH4',mole_fraction=1)]},
    {'components':[component(),component()]},
    {'components':[dict(component(),mole_fraction=.99)]},
    {'components':[dict(component(),mole_fraction=1,molar_mass_kg_mol=0)]},
])
def test_gas_semantic_rejections(edit):
    raw=dict(gas_mixture_id='g',version='1',mixture_name='测试',composition_basis='mole_fraction',components=[dict(component(),mole_fraction=1)])
    with pytest.raises(ValueError):GasMixture(**{**raw,**edit})

def test_no_normalization_and_explicit_zero_h2s():
    xs=[dict(component(),mole_fraction=0),dict(component(),component_id='CH4',mole_fraction=.9999995)]
    g=GasMixture(gas_mixture_id='g',version='1',mixture_name='零H2S明确记录',composition_basis='mole_fraction',components=xs)
    assert [x.component_id for x in g.components]==['CH4','H2S']
    assert g.components[0].mole_fraction==.9999995
    assert sum(x.mole_fraction for x in g.components)!=1

@pytest.mark.parametrize('changes',[{'length_unit':'ft'},{'length_unit':None},{'crs_type':'unknown'},
    {'origin_longitude_deg':181},{'origin_longitude_deg':100}, {'origin_elevation_m':20},
    {'transform_method':'guess'}, {'north_azimuth_deg':360},{'x_axis_direction':'N','y_axis_direction':'N'}])
def test_coordinate_no_implicit_units_or_transform(changes):
    raw=dict(coordinate_system_id='c',version='1',coordinate_system_name='c',crs_type='local_cartesian',
             length_unit='m',origin_description='explicit',x_axis_direction='E',y_axis_direction='N')
    with pytest.raises(ValueError):CoordinateSystem(**{**raw,**changes})

def test_source_approval_and_asset_metadata():
    raw=dict(source_data(),source_record_id='s',version='1')
    for change in ({'approved_at':None},{'approved_by':None},{'file_asset_id':'asset','sha256':None},
                   {'quality_origin':'FORMAL'},{'effective_period':['2026-02-01T00:00:00+08:00','2026-01-01T00:00:00+08:00']}):
        with pytest.raises(ValueError):SourceRecord(**{**raw,**change})

def test_rehashed_forged_publication_cannot_upgrade_quality(tmp_path):
    svc,_,b=graph(tmp_path/'m1.db')
    try:
        raw=b.model_dump();raw['payload']['quality_status']='formal'
        raw['payload']['content_sha256']=digest({k:v for k,v in raw['payload'].items() if k!='content_sha256'})
        raw['payload_sha256']=digest(raw['payload']);raw['validation_summary']['quality_status']='formal'
        with pytest.raises(ValueError):svc.verify_bundle(raw)
        raw=b.model_dump();raw['payload']['well_default']['x_m']=100.0
        raw['payload']['content_sha256']=digest({k:v for k,v in raw['payload'].items() if k!='content_sha256'})
        raw['payload_sha256']=digest(raw['payload'])
        with pytest.raises(ValueError,match='registered publication'):svc.verify_bundle(raw)
    finally:svc.repository.close()
