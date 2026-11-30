"""Real Qt input/save/submit/reopen and M4/M5 publication on synthetic fixtures."""
import pytest
from test_fire_linked_controls import ctx,app,fill
from test_jet_fuel_auto import mix
from leak_risk_desktop.jet_fuel import resolve_gas
from leak_risk_desktop.m1_gas import GasCompositionManager
from leak_risk_desktop.fire_drafts import save_drafts
from modules.module5_risk.adapters import check_supported_source
from modules.module5_risk.contracts import ConsequenceDataset
from leak_risk_desktop.trial_service import loads


def set_multi(w,p):
    record=resolve_gas(w.session,p.region.currentData(),p.well.currentData())
    values=mix(C1=93.75,C2=.04,H2S=.31,CO2=3.89,H2=.46,He=.04,N2=1.41,iC4=.03,nC4=.07)
    return GasCompositionManager(w.session).save(region_id=record.region_record_id,region_version=record.region_version,
        name=record.name,sample_period=record.sample_period,data_source=record.data_source,notes=record.notes,
        raw_mol_percent=values,adopted_mol_percent=values,normalized=False,
        c6_plus_molar_mass_g_mol=None,c6_plus_source=None,station_scope=record.station_scope,
        station_ids=record.station_ids,composition_id=record.composition_id,version=record.version,expected_etag=record.etag)


def submit_sync(w,p):
    calls=[]
    original=w.start_task
    w.start_task=lambda runs,task:calls.append(task)
    try:task=p.run_linked()
    finally:w.start_task=original
    assert calls==[task]
    runs=w.trial_runs();runs.execute(task)
    request,state=runs.read(task)
    p._active_task=None;p._set_running(False)
    assert state['status']=='succeeded',state
    assert request['metadata']['input_origin']=='auto_saved_current_editor'
    assert request['metadata']['saved_scene_ref']
    check_supported_source(ConsequenceDataset.model_validate(loads((runs.root/task/'dataset.json').read_bytes())))
    return task,request


def test_multicomponent_jet_full_pipeline_and_twice(ctx,app):
    w,path,_=ctx;p=w.fire_page;fill(p);record=set_multi(w,p)
    saved=p.save_linked()
    assert saved['inputs']['fuel_composition']['adopted_mol_percent']==record.adopted_mol_percent
    assert 'CO2=3.89' in p.composition_summary.text()
    first,req1=submit_sync(w,p)
    p.editors['mass_flow_rate_kg_s'].setText('3.5')
    second,req2=submit_sync(w,p)
    assert first!=second and req1['inputs']['mass_flow_rate_kg_s']!=req2['inputs']['mass_flow_rate_kg_s']==3.5
    assert req2['metadata']['scene_revision']==req1['metadata']['scene_revision']+1
    save_drafts(w.session,p.export_editor());w.open_project(str(path));w.navigate(4);p=w.fire_page
    assert p.prepare_body()['metadata']['composition_source']['record']['content_sha256']==record.content_sha256
    assert p.prepare_body()['inputs']['mass_flow_rate_kg_s']==3.5


def test_fireball_independent_linked_switch_and_restore(ctx,app):
    from test_composition_source_rules import custom
    w,path,_=ctx;p=w.fire_page;fill(p,'fireball');set_multi(w,p)
    base=p.save_linked();assert base['metadata']['composition_source']['source_mode']=='current_base_data'
    custom(p,{'C3':100.})
    task,request=submit_sync(w,p)
    assert request['inputs']['fuel_source']=='custom_composition'
    assert request['inputs']['fuel_composition']['adopted_mol_percent']['C3']==100.
    save_drafts(w.session,p.export_editor());p.mode.setCurrentIndex(p.mode.findData('vce'));p.restore_project_editor()
    assert p.composition_source.currentData()=='custom_composition'
    assert p.prepare_body()['inputs']['fuel_composition']==request['inputs']['fuel_composition']
    p.load_body(base)
    assert p.composition_source.currentData()=='current_base_data'
    assert p.prepare_body()['inputs']==base['inputs']


def test_invalid_full_gas_preflight_does_not_submit(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p);p._composition_snapshot=p.effective_composition();p._composition_snapshot['station_id']='missing-record'
    from dataclasses import replace
    p.well.setItemData(p.well.currentIndex(),replace(p.well.currentData(),station_id='missing-record'))
    with pytest.raises(ValueError):p.run_linked()
    assert p.failure_detail.text() and p._active_task is None


def test_error_and_success_status_do_not_cross_modes_or_edits(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p,'fireball')
    p.show_calculation_failure('火球测试失败')
    p.mode.setCurrentIndex(p.mode.findData('jet_fire'))
    assert not p.failure_detail.text() and not p.failure_detail.isVisible()
    p._set_progress('计算完成',100)
    p.editors['mass_flow_rate_kg_s'].setText('4.2')
    assert p.progress.value()==0 and '尚未重新计算' in p.stage.text()
    p.show_calculation_failure('喷射火测试失败')
    p.editors['mass_flow_rate_kg_s'].setText('4.3')
    assert not p.failure_detail.text()
