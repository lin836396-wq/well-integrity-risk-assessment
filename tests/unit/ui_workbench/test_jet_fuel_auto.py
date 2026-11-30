"""Automatic CT: stoichiometry, immutable history, actual editor/save boundary."""
from copy import deepcopy
import math
from types import SimpleNamespace
import pytest
from leak_risk_desktop.jet_fuel import fuel_coefficient,assemble_jet_fuel,OXYGEN_DEMAND
from modules.module1_basic_data.gas_composition import COMPONENT_CODES
from test_fire_linked_controls import ctx,app,fill,frozen
from modules.module4_fire_explosion import JetFireInputSnapshot,route_module4
from leak_risk_desktop.fire_drafts import save_drafts
from leak_risk_desktop.workspace import digest


def mix(**values):
    return {code:values.get(code,0.) for code in COMPONENT_CODES}


@pytest.mark.parametrize('methane',[0.,40.,90.,100.])
def test_exact_stoichiometry(methane):
    trace=fuel_coefficient(mix(C1=methane,H2S=100-methane))
    oxygen=(methane*2+(100-methane)*1.5)/100
    assert trace['oxygen_demand_mol_per_mol_fuel']==pytest.approx(oxygen,abs=1e-15)
    assert trace['fuel_molar_coefficient']==1/(1+trace['oxygen_demand_mol_per_mol_fuel']/.21)
    if methane==90:
        assert trace['fuel_molar_coefficient']==pytest.approx(0.09722222222222222,abs=1e-16)
        assert f"{trace['fuel_molar_coefficient']:.4f}"=='0.0972'


@pytest.mark.parametrize('code,oxygen',list(OXYGEN_DEMAND.items()))
def test_all_actual_component_codes(code,oxygen):
    values=mix(**{code:100.})
    if oxygen==0:
        with pytest.raises(ValueError,match='没有可燃'):fuel_coefficient(values)
    else:assert fuel_coefficient(values)['oxygen_demand_mol_per_mol_fuel']==oxygen


@pytest.mark.parametrize('value,reason',[(None,'不存在'),({},'不存在'),(mix(C1=99.),'100 mol'),
    (mix(C1=math.nan),'有限'),(mix(C1=-1.,H2S=101.),'有限'),(mix(C1=90.,**{'C6+':10.}),'C6\\+'),
    ({'mystery':100.},'mystery'),(mix(N2=100.),'没有可燃')])
def test_invalid_gas_never_uses_default(value,reason):
    with pytest.raises(ValueError,match=reason):fuel_coefficient(value)


def test_new_composition_requires_traceable_identity():
    # A detached vector without its immutable M1 identity is not a new fuel input.
    with pytest.raises(AttributeError):
        assemble_jet_fuel({},SimpleNamespace(adopted_mol_percent=mix(C1=90.,C2=10.)))


def test_actual_editor_legacy_ct_ignored_and_saved(ctx,app,tmp_path):
    w,path,_=ctx;p=w.fire_page;fill(p)
    assert 'fuel_molar_coefficient' not in p.editors
    db=path.parent / w.session.document.m1_database
    before=digest(db.read_bytes())
    p._native_extra['fuel_molar_coefficient']=.8
    body=p.prepare_body();ct=body['inputs']['fuel_molar_coefficient']
    assert ct==pytest.approx(7/72,abs=1e-16)
    assert body['metadata']['jet_fuel_stoichiometry']['adopted_mol_percent']==mix(C1=90.,H2S=10.)
    assert p.editors['ch4_mole_percent'].isReadOnly()
    saved=p.save_linked();legacy=deepcopy(saved);legacy['inputs']['fuel_molar_coefficient']=.1234
    p.load_body(legacy)
    assert legacy['inputs']['fuel_molar_coefficient']==.1234
    assert p.prepare_body()['inputs']['fuel_molar_coefficient']==ct
    draft=p.export_editor();assert 'fuel_molar_coefficient' not in draft['models']['jet_fire']['editors']
    assert 'fuel_molar_coefficient' not in draft['models']['jet_fire']['native_extra']
    save_drafts(w.session,draft)
    p.mode.setCurrentIndex(p.mode.findData('fireball'));p.restore_project_editor()
    assert p.prepare_body()['inputs']['fuel_molar_coefficient']==ct
    from leak_risk_desktop import project_transfer
    package=project_transfer.export_project(path,tmp_path/'CT项目包.wsrproject',editor_state=draft)
    imported=project_transfer.import_project(package,tmp_path/'导入 CT 项目')
    # Reopen through the real main-window project restoration path.
    w.open_project(str(imported));w.navigate(4);p=w.fire_page
    assert p.prepare_body()['inputs']['fuel_molar_coefficient']==ct
    assert digest(db.read_bytes())==before


def test_frozen_solver_exact_equivalence_and_rounded_history(ctx):
    w,_,_=ctx;p=w.fire_page;old=fill(p)
    current=JetFireInputSnapshot.model_validate(p.prepare_body()['inputs'])
    reference=JetFireInputSnapshot.model_validate({**current.model_dump(),'fuel_molar_coefficient':1/(1+1.95/.21)})
    got=route_module4('jet_fire',current).payload
    assert got==route_module4('jet_fire',reference).payload
    # New complete inputs reject a hand-rounded CT. Historical binary inputs remain readable.
    with pytest.raises(ValueError):route_module4('jet_fire',current.model_copy(update={'fuel_molar_coefficient':.0972}))
    assert route_module4('jet_fire',old.model_copy(update={'fuel_molar_coefficient':.0972})).payload


def test_saved_gas_version_changes_ct_not_historical_input(ctx):
    from leak_risk_desktop.jet_fuel import resolve_gas
    from leak_risk_desktop.m1_gas import GasCompositionManager
    w,_,_=ctx;p=w.fire_page;fill(p);saved=p.save_linked();original_saved=deepcopy(saved)
    record=resolve_gas(w.session,p.region.currentData(),p.well.currentData(),p._jet_gas_id)
    composition=mix(C1=80.,H2S=20.)
    updated=GasCompositionManager(w.session).save(region_id=record.region_record_id,region_version=record.region_version,
        name=record.name,sample_period=record.sample_period,data_source=record.data_source,notes=record.notes,
        raw_mol_percent=composition,adopted_mol_percent=composition,normalized=False,
        c6_plus_molar_mass_g_mol=None,c6_plus_source=None,station_scope=record.station_scope,
        station_ids=record.station_ids,composition_id=record.composition_id,version=record.version,expected_etag=record.etag)
    # V189 refreshes inherited M1 data when preparing a NEW input.
    assert p.prepare_body()['inputs']['fuel_molar_coefficient']==pytest.approx(1/(1+1.9/.21))
    p.adopt_current_composition()
    body=p.prepare_body()
    assert body['inputs']['fuel_molar_coefficient']==pytest.approx(1/(1+1.9/.21))
    assert body['metadata']['jet_fuel_stoichiometry']['composition_version']==updated.version
    assert body['metadata']['composition_source']['record']['content_sha256']==updated.content_sha256!=record.content_sha256
    assert saved==original_saved
    assert p.editors['ch4_mole_percent'].text()=='80.0'


def test_missing_binding_cannot_use_legacy_ct_or_manual_percent(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p)
    p._composition_snapshot=p.effective_composition()
    p._composition_snapshot['station_id']='not-in-this-project'
    p._native_extra['fuel_molar_coefficient']=.0972
    from dataclasses import replace
    p.well.setItemData(p.well.currentIndex(),replace(p.well.currentData(),station_id='not-in-this-project'))
    with pytest.raises(ValueError,match='井站已移除'):
        p.prepare_body()
