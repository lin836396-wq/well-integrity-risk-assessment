"""Real saved compositions and editor paths; solver inputs are not recommendations."""
from types import SimpleNamespace
from pathlib import Path
import hashlib
import pytest
from PySide6.QtWidgets import QMessageBox
from leak_risk_desktop.model_advice import composition_advice, composition_mass_text
from leak_risk_desktop.scenario_workspace import STEADY, TRANSIENT, DEGADIS, plain
from test_ui_trial import app, ctx, sources, parameters
from test_ui_m1_gas_composition import _window, _close, _valid
from test_v194_gas_pdf import report, pages, fill


def record(values, mass=None):
    return SimpleNamespace(adopted_mol_percent=values, c6_plus_molar_mass_g_mol=mass)


@pytest.mark.parametrize('values,expected,heavy', [
    ({'C1':90.,'H2S':10.}, .9*16.0425+.1*34.081, False),
    ({'C1':20.,'H2S':80.}, .2*16.0425+.8*34.081, True),
    ({'CO2':100.},44.0095,True), ({'N2':100.},28.0134,False)])
def test_existing_property_library(values, expected, heavy):
    value=composition_advice(record(values))
    assert value['molar_mass_g_mol']==pytest.approx(expected,abs=1e-13)
    assert value['heavy'] is heavy
    assert value==composition_advice(record(dict(reversed(list(values.items())))))


@pytest.mark.parametrize('mass,heavy',[(28.969999,False),(28.97,False),(28.97000001,True)])
def test_full_precision_boundary_and_display(mass,heavy):
    value=composition_advice(record({'C6+':100.},mass))
    assert value['heavy'] is heavy
    if heavy:assert float(composition_mass_text(value['molar_mass_g_mol']))>28.97


@pytest.mark.parametrize('values,mass', [({},None),({'C1':90},None),({'C1':float('nan')},None),
    ({'C1':-1,'H2S':101},None),({'unknown':100},None),({'C6+':100},None)])
def test_incomplete_invalid_unknown_not_zero(values,mass):
    with pytest.raises((ValueError,KeyError)):composition_advice(record(values,mass))


@pytest.fixture
def notices(monkeypatch):
    seen=[]
    def show(dialog):
        if dialog.windowTitle()=='天然气组成提示':
            seen.append(dialog.text())
            assert [b.text() for b in dialog.buttons()]==['知道了']
        return 0
    monkeypatch.setattr(QMessageBox,'exec',show)
    return seen


def change(gas,c1,h2s):
    for edit in gas.inputs.values():edit.setText('')
    gas.inputs['C1'].setText(str(c1));gas.inputs['H2S'].setText(str(h2s))


def test_success_only_and_content_dedup(tmp_path,app,notices,monkeypatch):
    w,_,g=_window(tmp_path,app)
    try:
        _valid(g);assert g.save()=='saved';assert notices==[]
        change(g,20,80);assert notices==[]
        assert g.save()=='saved';assert len(notices)==1 and '30.47' in notices[0]
        original=g.current
        g.notes_edit.setText('无关备注');assert g.save()=='saved';assert len(notices)==1
        assert g.current==original
        g.refresh_context(force=True);assert len(notices)==1
        g._load(original);change(g,25,75);assert g.save()=='saved';assert len(notices)==2
        change(g,1,1);assert g.save()=='failed';assert len(notices)==2
        change(g,10,90)
        monkeypatch.setattr(g.manager,'save',lambda **kw: (_ for _ in ()).throw(OSError('测试保存失败')))
        assert g.save()=='failed';assert len(notices)==2
    finally:_close(w,app)


def save_heavy(w,region):
    manager=w.m1_data.gas_page.manager
    from modules.module1_basic_data.gas_composition import COMPONENT_CODES
    raw={code:0. for code in COMPONENT_CODES};raw.update(C1=20.,H2S=80.)
    return manager.save(region_id=region.aggregate_id,region_version=region.version,
        name='内部重气夹具',sample_period=None,data_source='测试',notes=None,
        raw_mol_percent=raw,adopted_mol_percent=raw,normalized=False,
        c6_plus_molar_mass_g_mol=None,c6_plus_source=None,station_scope='all_region',station_ids=())


def test_new_auto_manual_drafts_and_station_reset(ctx,app):
    w,path,region=ctx;p=w.scenarios;save_heavy(w,region)
    refs=w.session.document
    p.region_combo.setCurrentIndex(0)  # New drafts now inherit the active region.
    p.region_combo.setCurrentIndex(1)
    assert p.mode.currentData()==DEGADIS
    assert '该气体按重气处理，已自动选择重气扩散' in p.composition_hint.text()
    assert p.station_combo.isEnabled()
    assert w.session.document==refs
    assert not p.api.validate(p.doc).can_snapshot  # Recommendation cannot fill missing physics.
    before=plain(p.doc.scenario.model_parameters.values)
    p.render();assert p.mode.currentData()==DEGADIS
    assert plain(p.doc.scenario.model_parameters.values)==before
    p.station_combo.setCurrentIndex(0)
    assert p.mode.currentData()==STEADY  # No previous-station automatic default leaks.
    p.station_combo.setCurrentIndex(1);assert p.mode.currentData()==DEGADIS
    p.mode.setCurrentIndex(p.mode.findData(STEADY))
    assert p._selection()['selection']=='manual'
    p._set_parameter('release_rate_kg_s',12.)
    p.render();p._source_changed()
    assert p.mode.currentData()==STEADY
    p.dirty=False


def test_saved_scene_model_unchanged_and_new_heavy_trace_reopens(ctx,app):
    from leak_risk_desktop.trial_window import TrialMainWindow
    w,path,region=ctx;p=w.scenarios;sources._select_sources(p);p.collect();p.save()
    scene=p.doc;save_heavy(w,region)
    p.reload_history();p.history.setCurrentRow(0);p.open_selected()
    assert p.mode.currentData()==STEADY and p.doc.scenario.scenario_id==scene.scenario.scenario_id
    assert p.doc.scenario.scenario_version==scene.scenario.scenario_version
    p.new();p.region_combo.setCurrentIndex(1);assert p.mode.currentData()==DEGADIS
    p.name.setText('仅用于保存重开测试');p.save();w.save_project()
    final=p.doc
    p.dirty=False
    q=TrialMainWindow()
    try:
        assert q.open_project(str(path));s=q.scenarios;s.reload_history()
        row=next(i for i in range(s.history.count()) if '仅用于保存重开测试' in s.history.item(i).text())
        s.history.setCurrentRow(row);s.open_selected()
        assert s.mode.currentData()==DEGADIS
        assert s._selection()==p._selection()
        assert plain(s.doc.scenario.model_parameters.values)==plain(final.scenario.model_parameters.values)
        assert s.station_combo.currentData()==p._selection()['region']['station_id']
        s.dirty=False
    finally:sources._close(q,app)


def test_report_fill_uses_same_saved_hook(tmp_path,app,report,notices):
    w,_,g=_window(tmp_path,app)
    try:
        fill(g,report);assert notices==[]
        assert g.save()=='saved' and not notices  # Actual reference report is light.
        assert composition_advice(g.current)['heavy'] is False
        # Explicit edits after report adoption take the same save path, no parser changes.
        change(g,20,80);assert not notices
        assert g.save()=='saved';assert len(notices)==1
    finally:_close(w,app)


def test_old_document_optional_and_frozen_solver_snapshot(ctx):
    from leak_risk_desktop.scenario_workspace import ScenarioDocument,APP,dumps
    w,_,_=ctx;p=w.scenarios
    doc=p.api.edit(p.api.new(DEGADIS,'固定重气算例'),parameters=parameters(DEGADIS))
    old=doc.model_dump();old.pop('composition_selection_json')
    assert ScenarioDocument.model_validate(old).composition_selection_json=='null'
    before,_=APP.create_snapshot(doc.scenario)
    after=doc.model_copy(update={'composition_selection_json':dumps({'selection':'composition'})})
    result,_=APP.create_snapshot(after.scenario)
    assert before.to_dict()==result.to_dict()
    p.dirty=False


def test_existing_normalisation_preserves_recommendation(tmp_path,app,notices):
    w,_,g=_window(tmp_path,app)
    try:
        _valid(g);change(g,19.8,79.2)
        g.normalize(confirm=False);assert g.save()=='saved'
        result=composition_advice(g.current)
        assert result==composition_advice(record({'C1':20.,'H2S':80.}))
        assert len(notices)==1
        change(g,20,80);assert g.save()=='saved'
        assert len(notices)==1
    finally:_close(w,app)


def test_multi_project_no_cached_recommendation(tmp_path,app):
    from leak_risk_desktop.trial_window import TrialMainWindow
    a,pa,ra,*_=sources._build_project(tmp_path/'a',app)
    b,pb,rb,*_=sources._build_project(tmp_path/'b',app)
    try:
        save_heavy(a,ra)
        a.scenarios.region_combo.setCurrentIndex(0)
        a.scenarios.region_combo.setCurrentIndex(1)
        b.scenarios.region_combo.setCurrentIndex(1)
        assert a.scenarios.mode.currentData()==DEGADIS
        assert b.scenarios.mode.currentData()==STEADY
        a.scenarios.dirty=False
        assert a.open_project(str(pb))
        a.scenarios.new();a.scenarios.region_combo.setCurrentIndex(1)
        assert a.scenarios.mode.currentData()==STEADY
        assert a.scenarios.composition_hint.text()==''
    finally:
        sources._close(a,app);sources._close(b,app)


def test_explicit_model_before_station_and_parameters_preserved(ctx):
    w,_,region=ctx;p=w.scenarios;save_heavy(w,region)
    p.mode.activated.emit(p.mode.currentIndex())
    p.region_combo.setCurrentIndex(1)
    assert p.mode.currentData()==STEADY
    p._set_parameter('release_rate_kg_s',12.5)
    p.mode.setCurrentIndex(p.mode.findData(DEGADIS))
    p.mode.setCurrentIndex(p.mode.findData(STEADY))
    assert float(p.editors['release_rate_kg_s'][0].text())==12.5
    p._source_changed();assert p.mode.currentData()==STEADY
    p.dirty=False


def test_project_package_derives_from_imported_current_gas(ctx,tmp_path,app):
    from leak_risk_desktop.project_transfer import export_project,import_project
    from leak_risk_desktop.trial_window import TrialMainWindow
    w,path,region=ctx;save_heavy(w,region);w.scenarios.dirty=False;w.save_project()
    package=tmp_path/'test.wsrproject';export_project(path,package)
    imported=import_project(package,tmp_path/'imported')
    other=TrialMainWindow()
    try:
        assert other.open_project(str(imported))
        p=other.scenarios;p.new();p.region_combo.setCurrentIndex(1)
        assert p.mode.currentData()==DEGADIS
        assert p._selection()['region']['station_id']==p.station_combo.currentData()
        p.dirty=False
    finally:sources._close(other,app)


def test_multiple_stations_auto_defaults_follow_new_station(ctx,app):
    from leak_risk_desktop.m1_region import WellInput
    w,_,_=ctx;page=w.m1_data
    page.manager.add_well(page.region.project.ref,WellInput(well_name='第二井站',x_m=600.,y_m=200.))
    page.region=page.manager.get_region(page.region.project.ref);page._load_region(page.region)
    g=page.gas_page;g.refresh_context(force=True);_valid(g)
    assert g.save()=='saved'
    region=SimpleNamespace(aggregate_id=g.current.region_record_id,version=g.current.region_version)
    # One heavy adopted vector linked only to the first selected station.
    from modules.module1_basic_data.gas_composition import COMPONENT_CODES
    raw={code:0. for code in COMPONENT_CODES};raw.update(C1=20.,H2S=80.)
    stations=g.manager.stations(region.aggregate_id,region.version);heavy_id=stations[0][0]
    g.manager.save(region_id=region.aggregate_id,region_version=region.version,name='测试重气',
        sample_period=None,data_source='夹具',notes=None,raw_mol_percent=raw,adopted_mol_percent=raw,
        normalized=False,c6_plus_molar_mass_g_mol=None,c6_plus_source=None,station_scope='selected',station_ids=(heavy_id,))
    p=w.scenarios;p.dirty=False;p.new();p.region_combo.setCurrentIndex(1)
    p.station_combo.setCurrentIndex(p.station_combo.findData(heavy_id));assert p.mode.currentData()==DEGADIS
    light_id=stations[1][0]
    p.station_combo.setCurrentIndex(p.station_combo.findData(light_id))
    assert p.mode.currentData()==STEADY and p.station_combo.currentData()==light_id
    p.dirty=False
