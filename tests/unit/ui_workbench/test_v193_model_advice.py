from copy import deepcopy
import json
import pytest
from leak_risk_desktop import model_advice as a
from leak_risk_desktop.scenario_workspace import DEGADIS,STEADY,TRANSIENT,loads,plain
from modules.module3_dispersion.degadis.project_input import fixed_v01_heavy_diagnostic_input
from test_ui_trial import app,ctx,sources,parameters


def conditions():
    return dict(site=True,uniform_wind=True,supported_release=True,single_gas=True,post_release=True,precision=True)


def heavy():return fixed_v01_heavy_diagnostic_input().to_dict()


def test_heavy_reuses_existing_properties_and_does_not_change_inputs():
    v=heavy();original=deepcopy(v);r=a.assess(v,conditions(),mode=DEGADIS)
    assert r['status']==a.HEAVY and r['recommended_model']==DEGADIS
    assert r['density_ratio']>1 and v==original
    assert r['gas_density_kg_m3']/r['air_density_kg_m3']==r['density_ratio']
    assert 'components' not in r and 'components' not in r['conditions']


def test_methane_90_h2s_10_is_not_heavy_by_species_name():
    v=heavy();v.update(case_id='V02_EXISTING_TEST_GAS_LIGHT',source_temperature_k=298.15,
        ambient_temperature_k=298.15,surface_temperature_k=298.15,relative_humidity_percent=50.)
    v['components']=[dict(component_id='CH4',mole_fraction=.9),dict(component_id='H2S',mole_fraction=.1)]
    r=a.assess(v,conditions(),mode=DEGADIS)
    assert r['status']==a.LIGHT and r['density_ratio']<1 and r['recommended_model'] is None


@pytest.mark.parametrize('key',['source_temperature_k','ambient_temperature_k','ambient_pressure_pa_a','components'])
def test_missing_is_not_zero(key):
    v=heavy();v.pop(key);r=a.assess(v,conditions(),mode=DEGADIS)
    assert r['status']==a.MISSING and r['recommended_model'] is None
    assert r['density_ratio'] is None or r['preliminary']


def test_pipeline_pressure_is_never_used():
    v=heavy();v.pop('source_temperature_k');v['pipeline_pressure_pa']=30e6
    r=a.assess(v,conditions())
    assert r['status']==a.MISSING and r['preliminary'] and r['state']['ambient_pressure_pa']==101325


@pytest.mark.parametrize('key',['site','uniform_wind','supported_release','single_gas'])
def test_unconfirmed_and_excluded_scope(key):
    c=conditions();c[key]=None
    assert a.assess(heavy(),c)['status']==a.MISSING
    c[key]=False;r=a.assess(heavy(),c)
    assert r['status']==a.OUTSIDE and a.SCOPE_NOTICE in r['evidence']


def test_precision_and_near_boundary():
    c=conditions();c['precision']=None
    assert a.assess(heavy(),c)['status']==a.BOUNDARY
    # The rounding decision has an explicit displayed rule, not a hidden band.
    assert a.density_advice(1.00000001,True)==a.BOUNDARY
    assert a.density_advice(.99999999,True)==a.BOUNDARY
    assert a.density_advice(1.24,True)==a.HEAVY
    assert a.density_advice(.7,True)==a.LIGHT


def test_unregistered_state_and_two_phase_are_excluded():
    v=heavy();v['source_temperature_k']=301
    assert a.assess(v,conditions())['status']==a.OUTSIDE
    v=heavy();v['contains_liquid']=True
    assert a.assess(v,conditions())['status']==a.OUTSIDE


def test_stale_source_prevents_recommendation():
    c=conditions();c['source_current']=False
    assert a.assess(heavy(),c)['status']==a.MISSING


def make_scene(p):
    p.dirty=False;p.select_mode(DEGADIS);p.new()
    p.doc=p.api.edit(p.doc,name='模型建议测试',parameters=parameters(DEGADIS));p.render()
    for box in p.advice_conditions.values():box.setCurrentIndex(box.findData(True))


def test_manual_choice_and_adoption_are_explicit(ctx,app):
    w,_,_=ctx;p=w.scenarios;make_scene(p)
    p.judge_model();assert p.mode.currentData()==DEGADIS
    assert p.advice_record['status']==a.HEAVY
    p.apply_model_advice();assert p.mode.currentData()==DEGADIS
    assert p.advice_record['selection']=='recommendation'
    p.mode.setCurrentIndex(p.mode.findData(STEADY));app.processEvents()
    assert p.mode.currentData()==STEADY
    assert p.advice_record['selection']=='manual'
    assert '当前选择与适用性建议不同' in p.advice_result.text()
    # The original heavy draft is preserved, not relabelled or erased.
    assert p.drafts[DEGADIS].scenario.calculation_mode==DEGADIS
    p.dirty=False


def test_adopt_recommendation_switches_dropdown(ctx,app):
    w,_,_=ctx;p=w.scenarios;make_scene(p);p.judge_model()
    p.mode.setCurrentIndex(p.mode.findData(STEADY));app.processEvents()
    # A directly applicable current assessment is required; stale advice rejected.
    if p.advice_record.get('stale'):
        with pytest.raises(ValueError):p.apply_model_advice()
    p.select_mode(DEGADIS);p.doc=p.drafts[DEGADIS];p.render();p.judge_model()
    p.apply_model_advice();assert p.mode.currentText()=='重气扩散'
    p.dirty=False


def test_optional_trace_saved_reopened_and_not_in_solver_inputs(tmp_path,app):
    from leak_risk_desktop.trial_window import TrialMainWindow
    w,path,*_=sources._build_project(tmp_path,app);p=w.scenarios;make_scene(p)
    before=plain(p.doc.scenario.model_parameters.values)
    # Old document has no advice and is readable without generating a record.
    old=p.doc.model_dump();old.pop('model_advice_json')
    from leak_risk_desktop.scenario_workspace import ScenarioDocument,APP
    legacy=ScenarioDocument.model_validate(old)
    assert loads(legacy.model_advice_json) is None
    baseline,_=APP.create_snapshot(legacy.scenario)
    p.judge_model();p.apply_model_advice();p.save();w.save_project()
    record=loads(p.doc.model_advice_json)
    assert record['final_model']==DEGADIS and record['selection']=='recommendation'
    assert plain(p.doc.scenario.model_parameters.values)==before
    after,_=APP.create_snapshot(p.doc.scenario)
    assert baseline.to_dict()==after.to_dict()
    sources._close(w,app)
    other=TrialMainWindow()
    try:
        assert other.open_project(str(path));q=other.scenarios;q.reload_history();q.history.setCurrentRow(0);q.open_selected()
        assert q.mode.currentText()=='重气扩散' and q.mode.currentData()=='degadis_diagnostic_v0.1.2'
        assert q.advice_record==record
        assert plain(q.doc.scenario.model_parameters.values)==before
        assert q.advice_temperature.isEnabled() is False
        q.advice_conditions['site'].setCurrentIndex(0)
        assert q.advice_record['stale'] and not q.adopt_advice_button.isEnabled()
        q.dirty=False
    finally:sources._close(other,app)


def test_new_run_has_no_secondary_applicability_confirmation(ctx,monkeypatch):
    from leak_risk_desktop.model_advice_panel import confirm_before_run
    from PySide6.QtWidgets import QMessageBox
    w,_,_=ctx;p=w.scenarios;make_scene(p);p.advice_conditions['site'].setCurrentIndex(2);p.judge_model()
    seen=[]
    monkeypatch.setattr(QMessageBox,'question',lambda *args:(seen.append(args[2]) or QMessageBox.StandardButton.No))
    assert confirm_before_run(p,p.doc)
    assert seen == []
    p.dirty=False


def test_current_m1_heavy_gas_advice_switches_from_gaussian(ctx,app):
    from modules.module1_basic_data.gas_composition import COMPONENT_CODES
    w,_,region=ctx;p=w.scenarios;sources._select_sources(p)
    # V205 defaults only unchosen NEW scenes. This test exercises an explicit
    # Gaussian choice followed by the existing released-state advice workflow.
    p.mode.activated.emit(p.mode.findData(STEADY))
    raw={code:0. for code in COMPONENT_CODES};raw.update(C1=20.,H2S=80.)
    w.m1_data.gas_page.manager.save(region_id=region.aggregate_id,region_version=region.version,
        name='重气固定测试气质',sample_period=None,data_source='内部固定夹具',notes=None,
        raw_mol_percent=raw,adopted_mol_percent=raw,normalized=False,c6_plus_molar_mass_g_mol=None,
        c6_plus_source=None,station_scope='all_region',station_ids=())
    p._reapply_gas()
    p._set_parameter('ambient_temperature_k',310.)
    p._set_parameter('ambient_pressure_pa',101325.)
    p._set_parameter('source_height_m',0.)
    p._set_parameter('release_rate_kg_s',130.)
    for box in p.advice_conditions.values():box.setCurrentIndex(box.findData(True))
    p.advice_temperature.setText('26.85')
    p.advice_extras['surface_temperature_k'].setText('36.85')
    p.advice_extras['relative_humidity_percent'].setText('30')
    p.judge_model()
    assert p.mode.currentData()==STEADY
    assert p.advice_record['status']==a.HEAVY,p.advice_record
    assert '重气固定测试气质' in p.advice_record['source']
    original=p.doc
    p.apply_model_advice();app.processEvents()
    assert p.mode.currentData()==DEGADIS and p.mode.currentText()=='重气扩散'
    assert p.doc.scenario.scenario_id!=original.scenario.scenario_id
    assert p.drafts[STEADY].scenario.calculation_mode==STEADY
    assert p.advice_record['selection']=='recommendation'
    assert p.doc.scenario.model_parameters.values['components'][1]['mole_fraction']==.8
    p.dirty=False
