"""Analytical mass/stoichiometry checks and strict legacy/version boundaries."""
from copy import deepcopy
import math
import pytest
from common.fuel_composition import FuelComposition,properties,MOLAR_MASS
from modules.module4_fire_explosion import JetFireInputSnapshot,FireballInputSnapshot,route_module4
from test_module4_router import jet_input,fireball_input


def composition(percent=None):
    return FuelComposition(composition_id='gas',composition_version=2,composition_sha256='a'*64,
        composition_name='analytical mixture',workspace_id='ws',region_id='region',region_version=1,
        station_ids=('station',),adopted_mol_percent=percent or {'C1':90.,'C2':5.,'N2':5.})


def multi_jet():
    c=composition();body=jet_input('vertical').model_dump()
    body.update(input_schema_version='m4_jet_fire_input_v1.1',model_version='m4_jet_fire_multicomponent_v1.1',
        ch4_mole_percent=90.,h2s_mole_percent=0.,fuel_composition=c.model_dump(),
        fuel_molar_coefficient=1/(1+(0.9*2+.05*3.5)/.21))
    return JetFireInputSnapshot.model_validate(body)


def test_whole_stream_weighted_mass_and_ct():
    p=composition().properties()
    assert p['molar_mass_g_mol']==pytest.approx(.9*16.0425+.05*30.069+.05*28.0134,abs=1e-12)
    assert p['oxygen_demand_mol_per_mol_fuel']==pytest.approx(1.975)
    s=multi_jet();r=route_module4('jet_fire',s)
    expected=s.nozzle_diameter_m*(5.3/s.fuel_molar_coefficient)*(s.flame_temperature_k/s.jet_temperature_k)**s.stoichiometric_parameter*math.sqrt(s.fuel_molar_coefficient+(1-s.fuel_molar_coefficient)*s.air_molar_mass_g_mol/p['molar_mass_g_mol'])
    assert r.payload.flame_length_m==pytest.approx(expected,abs=1e-12)
    assert r.payload.mixture_molar_mass_g_mol==p['molar_mass_g_mol']
    assert r.payload.model_version==s.model_version and r.warnings
    assert JetFireInputSnapshot.model_validate_json(s.model_dump_json())==s


@pytest.mark.parametrize('change',[{'fuel_composition':None},{'ch4_mole_percent':95.},
    {'fuel_molar_coefficient':.9},{'model_version':'m4_jet_fire_v1.0'},{'input_schema_version':'m4_jet_fire_input_v1.0'}])
def test_stale_or_falsely_labelled_input_rejected(change):
    with pytest.raises(ValueError):JetFireInputSnapshot.model_validate({**multi_jet().model_dump(),**change})


@pytest.mark.parametrize('v',[{'C1':99.},{'C1':True},{'C1':float('nan')},{'C1':float('inf')},
    {'C1':-1.,'N2':101.},{'C1':99.,'O2':1.},{'C1':90.,'C6+':10.},{'N2':100.},{'CH4':100.}])
def test_missing_unknown_and_oxidizer_do_not_fall_back(v):
    with pytest.raises(ValueError):composition(v)


def test_molar_masses_match_current_m1_library():
    from modules.module1_basic_data.gas_composition import PROPERTY_LIBRARY
    lookup={p.code:p.molar_mass_g_mol for p in PROPERTY_LIBRARY}
    assert all(lookup[k]==v for k,v in MOLAR_MASS.items())


def test_fireball_source_is_explicit_without_inferred_properties():
    old=fireball_input();body=old.model_dump()
    linked=FireballInputSnapshot.model_validate({**body,'input_schema_version':'m4_fireball_input_v1.1',
        'fuel_source':'station_gas','fuel_composition':composition().model_dump()})
    assert route_module4('fireball',linked).payload==route_module4('fireball',old).payload
    for change in ({'fuel_source':'independent_material'},{'fuel_composition':None},{'fuel_property_basis':'  '}):
        with pytest.raises(ValueError):FireballInputSnapshot.model_validate({**linked.model_dump(),**change})
