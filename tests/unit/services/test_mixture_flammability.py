import math
import pytest
from contracts.m3_input import GasComponent
from services.mixture_flammability import mixture_limits, mixture_trace, VERSION
from services.flammable_volume import calculate_ch4_h2s_mixture_limits, M3VceLinkError

def components(values):
    return tuple(GasComponent(component_id=k,component_name=k,mole_fraction=v,molar_mass_kg_mol=.02) for k,v in values.items())

def test_binary_is_exactly_legacy():
    cs=components({'CH4':.95,'H2S':.05})
    assert mixture_limits(cs)==calculate_ch4_h2s_mixture_limits(cs)

def test_real_nine_component_concentration_basis():
    values={'C2':.0004,'CH4':.9375,'CO2':.0389,'H2':.0046,'H2S':.0031,'He':.0004,'N2':.0141,'iC4':.0003,'nC4':.0007}
    r=mixture_limits(components(values))
    # Independent reciprocal sums; original fractions include all three inerts.
    assert r.lfl_vol_percent==pytest.approx(1/(.0004/3+.9375/5+.0046/4+.0031/4+.001/1.6))
    assert r.ufl_vol_percent==pytest.approx(1/(.0004/12.5+.9375/15+.0046/75+.0031/44+.001/8.4))
    assert r.dataset_version==VERSION and '未模拟' in r.source_summary
    assert sum(values.values())==pytest.approx(1)

def test_dilution_is_not_renormalized_or_treated_as_fuel():
    pure=mixture_limits(components({'CH4':1.}))
    diluted=mixture_limits(components({'CH4':.96,'CO2':.04}))
    assert diluted.lfl_vol_percent==pytest.approx(pure.lfl_vol_percent/.96)
    assert diluted.ufl_vol_percent==pytest.approx(pure.ufl_vol_percent/.96)

@pytest.mark.parametrize('values,code',[({'CH4':.9,'C6+':.1},'unsupported_composition'),
    ({'CH4':.9,'O2':.1},'unsupported_composition'),({'N2':1.},'no_combustible_components'),
    ({'CH4':.8,'H2S':.1},'composition_error'),({'CH4':.001,'N2':.999},'flammability_limits_invalid')])
def test_fail_closed(values,code):
    with pytest.raises(M3VceLinkError) as e:mixture_limits(components(values))
    assert e.value.code==code

@pytest.mark.parametrize('bad',[math.nan,math.inf,-.1,True])
def test_unvalidated_nonfinite_or_wrong_type_is_rejected(bad):
    c=GasComponent.model_construct(component_id='CH4',component_name='CH4',mole_fraction=bad,molar_mass_kg_mol=.016)
    with pytest.raises(M3VceLinkError):mixture_limits([c])

def test_duplicate_ids_are_not_silently_collapsed():
    with pytest.raises(M3VceLinkError):mixture_limits(components({'CH4':.5,'ch4':.5}))

@pytest.mark.parametrize('component,lower,upper',[('C3',2.1,9.5),('iC5',1.4,7.6),('nC5',1.5,7.8),('nC6',1.1,7.5)])
def test_extended_fixed_component_data(component,lower,upper):
    result=mixture_limits(components({component:.8,'N2':.2}))
    assert result.lfl_vol_percent==pytest.approx(lower/.8)
    assert result.ufl_vol_percent==pytest.approx(upper/.8)
