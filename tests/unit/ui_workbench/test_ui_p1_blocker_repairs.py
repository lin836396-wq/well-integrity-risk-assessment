"""P1-1 v0.1.1 regression: identity, raw draft types, field diagnostics.

Uses existing software fixtures; does not run any model or change business rules.
"""
from pathlib import Path
import pytest
from PySide6.QtCore import Qt
from test_ui_p1_scenarios import ctx,window,valid
from leak_risk_desktop.scenario_workspace import dumps,loads
from leak_risk_desktop.scenario_page import ScenarioFieldError
from modules.module2_scenario.scenario import STEADY,TRANSIENT,DEGADIS,plain


def install(w,mode):
    p=w.scenarios;p.confirm_leave=lambda:'discard';w.navigate(2)
    p.doc=valid(p.api,mode);p.drafts[mode]=p.doc;p.dirty=True;p.render();p.save()
    return p


def edit_number(p,key,text):
    p.editors[key][0].setText(text);p.mark()


@pytest.fixture(autouse=True)
def no_runs(monkeypatch):
    import modules.module3_dispersion.router as m3
    import modules.module4_fire_explosion.router as m4
    import modules.module4_fire_explosion.publication as publication
    import services.module3_vce_adapter as link
    from leak_risk_desktop.scenario_workspace import APP
    calls=[]
    def forbidden(*args,**kwargs):
        calls.append(True);raise AssertionError('P1-1 must not execute models or publish')
    for owner,name in ((APP,'run'),(m3,'route_module3'),(m3,'run_dispersion'),(m3,'collect_transient_plume_run'),(m3,'run_project_diagnostic_case'),(m4,'route_module4'),(publication,'publish_m4_effect_field'),(link,'run_steady_gaussian_vce_link')):
        monkeypatch.setattr(owner,name,forbidden)
    yield
    assert calls==[]


def test_repeated_switch_save_discard_cancel_snapshot_restart(window):
    w,_=window;ids={}
    for mode in (STEADY,TRANSIENT,DEGADIS):
        p=install(w,mode);ids[mode]=p.doc.scenario.scenario_id
    for i in (0,1,2,0,1,0):
        p.mode.setCurrentIndex(i);mode=p.mode.currentData()
        assert p.active_mode==p.doc.scenario.calculation_mode==mode
        assert p.doc.scenario.scenario_id==ids[mode]
        p.name.setText('edited');p.mark();p.confirm_leave=lambda:'cancel'
        p.mode.setCurrentIndex((i+1)%3)
        assert p.mode.currentData()==mode and p.doc.scenario.scenario_id==ids[mode]
        p.confirm_leave=lambda:'save';p.mode.setCurrentIndex((i+1)%3)
        assert p.doc.scenario.calculation_mode==p.mode.currentData()
        p.name.setText('discard me');p.mark();p.confirm_leave=lambda:'discard';w.navigate(3);w.navigate(2)
        assert p.name.text()!='discard me'
        assert p.doc.scenario.calculation_mode==p.mode.currentData()
    p.mode.setCurrentIndex(0);p.validate();p.snapshot()
    ref=w.session.document.scenario_refs[-1];before=Path(ref.path).read_bytes();sid=p.doc.scenario.scenario_id
    p.dirty=False;w.open_project(w.session.path);w.navigate(2)
    item=p.api.load(ref);assert item.document.scenario.scenario_id==sid
    assert Path(ref.path).read_bytes()==before


def test_discard_new_or_copied_scenario_never_restores_other_id(window):
    w,_=window;p=install(w,STEADY);old=p.doc.scenario.scenario_id
    p.copy();assert p.doc.scenario.scenario_id!=old
    p.confirm_leave=lambda:'discard';w.navigate(3);w.navigate(2)
    assert p.doc is None
    p.new();new=p.doc.scenario.scenario_id;assert new!=old
    p.confirm_leave=lambda:'cancel';p.mode.setCurrentIndex(1)
    assert p.doc.scenario.scenario_id==new and p.mode.currentData()==STEADY
    p.confirm_leave=lambda:'discard';p.mode.setCurrentIndex(1)
    assert p.doc is None and p.mode.currentData()==TRANSIENT


def test_open_other_same_model_scene_discard_is_id_bound(window):
    w,_=window;p=install(w,STEADY);first=w.session.document.scenario_refs[-1]
    p.copy();p.save();second_id=p.doc.scenario.scenario_id
    p.reload_history()
    for i in range(p.history.count()):
        if p.history.item(i).data(Qt.ItemDataRole.UserRole)==first:p.history.setCurrentRow(i);break
    p.open_selected();first_id=p.doc.scenario.scenario_id;assert first_id!=second_id
    edit_number(p,'release_rate_kg_s','2.5');p.confirm_leave=lambda:'discard';w.navigate(3);w.navigate(2)
    assert p.doc.scenario.scenario_id==first_id
    assert p.doc.scenario.model_parameters.values['release_rate_kg_s']==1.0


def test_failed_save_during_model_switch_cancels_and_retains_text(window,monkeypatch):
    w,_=window;p=install(w,STEADY);sid=p.doc.scenario.scenario_id
    edit_number(p,'release_rate_kg_s','2.5')
    def fail(*a,**k):raise OSError('intentional save failure')
    monkeypatch.setattr(p.api,'persist',fail);p.confirm_leave=lambda:'save';p.mode.setCurrentIndex(1)
    assert p.mode.currentData()==p.active_mode==p.doc.scenario.calculation_mode==STEADY
    assert p.doc.scenario.scenario_id==sid and p.dirty
    assert p.editors['release_rate_kg_s'][0].text()=='2.5'


def test_identity_mismatch_rejected_before_collection(window):
    w,_=window;p=install(w,STEADY);before=p.doc
    p.mode.blockSignals(True);p.mode.setCurrentIndex(1);p.mode.blockSignals(False)
    with pytest.raises(ScenarioFieldError,match='calculation_mode'):p.collect()
    assert p.doc==before


@pytest.mark.parametrize('mode,key',[(STEADY,'release_rate_kg_s'),(TRANSIENT,'release_rate_kg_s'),(DEGADIS,'mass_release_rate_kg_s')])
def test_string_number_persist_reopen_blocked_until_user_correction(window,mode,key):
    w,_=window;p=install(w,mode);original=p.doc.scenario.model_parameters.values[key]
    edit_number(p,key,dumps(str(original)));p.save();ref=w.session.document.scenario_refs[-1]
    raw=Path(ref.path).read_bytes();p.dirty=False;w.open_project(w.session.path);w.navigate(2)
    p.doc=p.api.load(ref).document;p.render();assert p.editors[key][0].text()==dumps(str(original))
    p.validate();assert isinstance(p.doc.scenario.model_parameters.values[key],str)
    assert not p.api.validate(p.doc).can_snapshot
    with pytest.raises(ValueError):p.snapshot()
    assert Path(ref.path).read_bytes()==raw
    edit_number(p,key,dumps(original));p.validate()
    for warning in p.api.validate(p.doc).report['warnings']:
        if warning['requires_confirmation']:p.confirm(warning['code'],True)
    assert p.api.validate(p.doc).can_snapshot


@pytest.mark.parametrize('value',[None,True,[],{'invalid':1}])
def test_other_invalid_numeric_json_types_remain_invalid(window,value):
    w,_=window;p=install(w,STEADY);edit_number(p,'release_rate_kg_s',dumps(value));p.save()
    p.doc=p.api.load(w.session.document.scenario_refs[-1]).document;p.render();p.validate()
    actual=p.doc.scenario.model_parameters.values['release_rate_kg_s']
    assert plain(actual)==value
    assert not p.api.validate(p.doc).can_snapshot


@pytest.mark.parametrize('editor,field',[('execution','execution_options'),('rose','wind_rose'),('fixed_receptors','model_parameters.fixed_receptors')])
def test_json_syntax_reports_block_line_column_without_changing_document(window,editor,field):
    w,_=window;p=install(w,TRANSIENT);widget=getattr(p,editor) if editor in ('execution','rose') else p.editors[editor][0]
    text='{\n  "x":\n}';before=p.doc;widget.setPlainText(text);p.safe(p.validate)
    msg=w.session.messages[-1].text
    assert field in msg and '第3行' in msg and '第1列' in msg and '修正' in msg
    assert 'workspace:' not in msg and widget.toPlainText()==text and p.doc==before


def test_execution_contract_error_and_wind_rose_field_paths(window):
    w,_=window;p=install(w,TRANSIENT)
    p.execution.setPlainText('{"resource_budget": {"max_grid_points": "bad"}}');p.validate()
    assert not p.api.validate(p.doc).can_snapshot
    assert 'execution_options' in p.report.toPlainText() and 'max_grid_points' in p.report.toPlainText()
    p.execution.setPlainText('null');p.wind_mode.setCurrentText('wind_rose');p.rose.setPlainText('{}');p.validate()
    assert 'wind_rose.wind_rose_dataset_id' in p.report.toPlainText()
    assert not p.api.validate(p.doc).can_snapshot


def test_duplicate_and_nonfinite_json_keep_field_context(window):
    w,_=window;p=install(w,TRANSIENT)
    for text in ('{"x":1,"x":2}','{"x":NaN}'):
        p.execution.setPlainText(text);p.safe(p.validate)
        assert 'execution_options' in w.session.messages[-1].text
        assert p.execution.toPlainText()==text
