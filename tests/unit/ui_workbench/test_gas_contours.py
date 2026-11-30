"""Engineering display units/levels: no dispersion solver calls."""
from types import SimpleNamespace
from dataclasses import replace
import numpy as np
import pytest
from leak_risk_desktop.gas_contours import (cloud_data, display_data, gas_conversion_warning,
    gas_levels, gas_notice, gas_metadata, volume_factor)
from leak_risk_desktop.m6_result_layers import ConcentrationGrid
from leak_risk_desktop.m6_view_state import ViewPreferences


@pytest.mark.parametrize('unit,factor',[('vol%',1),('ppmv',1e-4),('volume_fraction',100),('mole_fraction',100)])
def test_volume_units(unit,factor):assert volume_factor(unit)==factor


def test_mass_conversion_uses_bound_mixture_and_conditions():
    s=SimpleNamespace(components=[SimpleNamespace(mole_fraction=.9,molar_mass_kg_mol=.0160425),
                                 SimpleNamespace(mole_fraction=.1,molar_mass_kg_mol=.034081)],
                      ambient_temperature_k=298.15,ambient_pressure_pa=101325.)
    from modules.module4_fire_explosion.vce import mass_concentration_to_volume_percent
    mass=.9*.0160425+.1*.034081
    expected=mass_concentration_to_volume_percent(1.,298.15,mass,101325.)
    assert volume_factor('kg/m³',s)==expected
    assert volume_factor('mg/m³',s)==pytest.approx(expected*1e-6)
    with pytest.raises(ValueError):volume_factor('kg/m³')
    with pytest.raises(ValueError):volume_factor('ppm') # ambiguous mass vs volume


def test_low_levels_bounds_and_count_policy():
    z=np.array([[0.,2.],[4.,9.]])
    assert gas_levels(z).tolist()==[1,3,5,7]
    assert gas_levels(z,3).tolist()==[1,3,7]
    assert gas_levels(z,5).tolist()==[.5,1,3,5,7]
    assert gas_levels(np.array([[0.,2.],[3.,4.2]])).tolist()==[1,3]
    assert not len(gas_levels(z*.01))
    assert len(gas_levels(z*.01,5))>0
    assert '低于默认等值线下限1 vol%' in gas_notice(z*.01,4,None)
    for n in range(3,13):
        levels=gas_levels(z,n)
        assert len(levels)<=n and np.all((levels>0)&(levels<9))
    assert not len(gas_levels(np.ones((3,3))))
    assert not len(gas_levels(np.full((2,2),np.nan)))
    masked=np.ma.array([[0,100],[0,4.2]],mask=[[0,1],[0,0]])
    assert gas_levels(masked).tolist()==[1,3]


def test_exact_lfl_from_existing_service():
    from contracts.m3_input import GasComponent
    s=SimpleNamespace(components=[GasComponent(component_id='CH4',component_name='甲烷',mole_fraction=.9,molar_mass_kg_mol=.0160425),
        GasComponent(component_id='H2S',component_name='硫化氢',mole_fraction=.1,molar_mass_kg_mol=.034081)],
        ambient_temperature_k=298.15,ambient_pressure_pa=101325.,snapshot_id='saved-original')
    factor,lfl,basis=gas_metadata(s)
    assert lfl==1/(.9/5+.1/4)
    assert f'{lfl:.3f}'=='4.878'
    assert 'saved-original' in basis


def test_native_monitor_data_not_converted_or_h2s_mislabeled():
    x,y=np.meshgrid([0,1],[0,1]);v=np.array([[0.,1.],[np.nan,2.]])
    gas=ConcentrationGrid('gas','天然气','kg/m³',x,y,v,'original',100.,4.878,'saved')
    display,unit,volume=display_data(gas)
    assert volume and unit=='vol%'
    np.testing.assert_equal(display,v*100)
    assert gas.unit=='kg/m³' and gas.values is v
    assert gas.volume_percent_values is display and not display.flags.writeable
    cloud,cloud_unit=cloud_data(gas)
    assert cloud is v and cloud_unit=='kg/m³'
    warning=gas_conversion_warning(gas,'task-123456789')
    assert '200 vol%' in warning and '2 kg/m³' in warning and 'task-123' in warning
    h2s=replace(gas,layer_id='h2s',unit='mg/m³')
    data,unit,volume=display_data(h2s)
    assert data is v and unit=='mg/m³' and not volume
    assert gas_conversion_warning(h2s,'task')==''


def test_defaults_and_saved_counts_are_independent(tmp_path):
    s=SimpleNamespace(path=tmp_path/'p.json',document=SimpleNamespace(workspace_id='test'))
    s.saved=s.document
    s.path.write_text('{}',encoding='utf-8')
    p=ViewPreferences(s)
    assert p.contour_count('r','gas')==4 and p.contour_count('r','h2s')==5
    p.set_contour_count('r','gas',8);p.layers('r')['contour_labels']['visible']=False
    assert p.save()=='显示设置已保存。'
    restored=ViewPreferences(s)
    assert restored.contour_count('r','gas')==8 and not restored.layers('r')['contour_labels']['visible']
