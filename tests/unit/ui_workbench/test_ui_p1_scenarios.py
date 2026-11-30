"""P1-1 integration with frozen contracts. Software fixtures, never solver runs."""
from pathlib import Path
import json
import pytest
from data import standard_scenario
from module1_support import graph
from modules.module2_scenario.scenario import STEADY,TRANSIENT,DEGADIS,GENERATED,PARAMETER_TYPES
from modules.module2_scenario import Module2Scenario
from leak_risk_desktop.workspace import WorkspaceSession,WorkspaceError
from leak_risk_desktop.publications import verify_publication
from leak_risk_desktop.scenario_workspace import ScenarioWorkspace,ScenarioDocument,APP,loads,dumps

ROOT=Path(__file__).resolve().parents[4]
R=ROOT/'04_计算与测试结果'

def parameters(mode):
    if mode==STEADY:return {k:v for k,v in standard_scenario().items() if k not in GENERATED}
    name='34_高斯有限持续烟羽资源导出与内部验收_V0.1/验收输入快照.json' if mode==TRANSIENT else '07_DEGADIS项目输入生成与单气相联调_V0.1/诊断算例项目输入.json'
    data=json.loads((R/name).read_text(encoding='utf-8'))
    return {k:v for k,v in data.items() if k not in GENERATED}

@pytest.fixture
def ctx(tmp_path):
    db=tmp_path/'m1.sqlite';svc,records,bundle=graph(db,engineering=True)
    session=WorkspaceSession();session.create('P1软件测试，非工程数据');session.revise(m1_database=str(db))
    ref=verify_publication(session.document,bundle_id=bundle.bundle_id).reference
    session.revise(m1_project_id=ref.project_id,publications=(ref,),selected_bundle_id=ref.bundle_id);session.save(tmp_path/'workspace.json')
    yield ScenarioWorkspace(session),svc,records,bundle
    svc.repository.close()

def valid(api,mode):
    doc=api.edit(api.new(mode,'合同测试'),parameters=parameters(mode))
    if mode!=DEGADIS:doc=api.adopt_selected(doc)
    check=api.validate(doc)
    for warning in check.report['warnings']:
        if warning['requires_confirmation']:doc=api.confirm(doc,warning['code'],True)
    return doc

@pytest.mark.parametrize('mode',[STEADY,TRANSIENT,DEGADIS])
def test_three_native_contracts_saved_reopened_and_no_execution(ctx,mode,monkeypatch):
    import modules.module3_dispersion.router as router
    import modules.module4_fire_explosion.publication as publication
    import services.module3_vce_adapter as link
    calls=[]
    def forbidden(*a,**kw):calls.append('forbidden');raise AssertionError('not allowed')
    for owner,name in ((router,'route_module3'),(router,'run_dispersion'),(router,'collect_transient_plume_run'),(router,'run_project_diagnostic_case'),(publication,'publish_m4_effect_field'),(link,'run_steady_gaussian_vce_link'),(APP,'run')):
        monkeypatch.setattr(owner,name,forbidden)
    api,*_=ctx;doc=valid(api,mode);assert api.validate(doc).can_snapshot
    saved=api.persist(doc);snapshot=api.persist(doc,snapshot=True)
    native=api.load(snapshot);before=Path(native.native.path).read_bytes()
    again=WorkspaceSession();again.open(api.session.path);new=ScenarioWorkspace(again)
    assert new.load(saved).document==doc
    assert new.load(snapshot).document==doc and Path(native.native.path).read_bytes()==before
    data=loads(before.decode())
    assert ('resource_budget' not in data and 'execution_options' not in data)
    if mode==STEADY:
        obj,_=APP.create_snapshot(doc.scenario);assert obj.grid_shape==(41,21)
        assert api.validate(doc).report['derived_preview']['estimated_grid_points']==861
    assert calls==[]

@pytest.mark.parametrize('mode',[STEADY,TRANSIENT,DEGADIS])
def test_incomplete_draft_save_but_snapshot_blocked(ctx,mode):
    api,*_=ctx;doc=api.new(mode);ref=api.persist(doc)
    assert api.load(ref).document==doc
    assert api.validate(doc).status=='draft'
    with pytest.raises(ValueError,match='snapshot_blocked'):api.persist(doc,snapshot=True)

@pytest.mark.parametrize('mode,key,bad',[(STEADY,'release_rate_kg_s',-1),(TRANSIENT,'release_end_time_s',-1),(DEGADIS,'diagnostic_only','false')])
def test_invalid_physics_reports_original_frozen_errors(ctx,mode,key,bad):
    api,*_=ctx;doc=valid(api,mode);p=parameters(mode);p[key]=bad
    doc=api.edit(doc,parameters={**loads(doc.scenario_json)['model_parameters']['values'],key:bad})
    check=api.validate(doc);assert not check.can_snapshot and check.report['errors']


def test_degadis_source_temperature_is_not_a_secondary_applicability_gate(ctx):
    api,*_=ctx;doc=valid(api,DEGADIS)
    values=loads(doc.scenario_json)['model_parameters']['values']
    doc=api.edit(doc,parameters={**values,'source_temperature_k':301.0})
    assert api.validate(doc).can_snapshot

def test_revise_stable_id_old_snapshots_immutable(ctx):
    api,*_=ctx;doc=valid(api,STEADY);ref=api.persist(doc,snapshot=True);old=api.load(ref);raw=Path(old.native.path).read_bytes()
    revised=api.edit(doc,parameters={**loads(doc.scenario_json)['model_parameters']['values'],'release_rate_kg_s':2})
    assert revised.scenario.scenario_id==doc.scenario.scenario_id
    assert revised.scenario.scenario_version==doc.scenario.scenario_version+1
    api.persist(revised,snapshot=True)
    assert Path(old.native.path).read_bytes()==raw
    with pytest.raises(ValueError,match='historical_revision'):api.persist(doc)

def test_current_calculation_inputs_collapses_history_and_uses_current_version(ctx):
    api,*_=ctx;doc=valid(api,STEADY)
    api.persist(doc)
    history=[api.persist(doc,snapshot=True) for _ in range(3)]
    revised=api.edit(doc,parameters={**loads(doc.scenario_json)['model_parameters']['values'],
                                    'release_rate_kg_s':2})
    api.persist(revised)
    current=[api.persist(revised,snapshot=True) for _ in range(2)]
    rows=api.current_calculation_inputs()
    assert len(rows)==1
    assert rows[0].scenario_id==doc.scenario.scenario_id
    assert rows[0].current_version==revised.scenario.scenario_version
    assert rows[0].snapshot_ref==current[-1]
    assert rows[0].snapshot_ref not in history
    assert rows[0].prepared_at is not None and not rows[0].issue

def test_current_calculation_inputs_never_falls_back_when_current_missing_or_broken(ctx):
    api,*_=ctx;doc=valid(api,STEADY);api.persist(doc);old=api.persist(doc,snapshot=True)
    revised=api.edit(doc,parameters={**loads(doc.scenario_json)['model_parameters']['values'],
                                    'release_rate_kg_s':2})
    api.persist(revised)
    missing=api.current_calculation_inputs()[0]
    assert missing.snapshot_ref is None and '尚未准备计算输入' in missing.issue
    assert old not in (missing.snapshot_ref,)
    latest=api.persist(revised,snapshot=True);item=api.load(latest)
    Path(item.native.path).write_text('{}',encoding='utf-8')
    broken=api.current_calculation_inputs()[0]
    assert broken.snapshot_ref is None and '最新计算输入损坏' in broken.issue and '未回退' in broken.issue

def test_current_calculation_inputs_keeps_same_name_different_ids(ctx):
    api,*_=ctx
    for _ in range(2):
        doc=valid(api,STEADY);api.persist(doc);api.persist(doc,snapshot=True)
    rows=api.current_calculation_inputs()
    assert len(rows)==2 and len({row.scenario_id for row in rows})==2
    assert {row.scenario_name for row in rows}=={'合同测试'}

def test_tasks_page_binds_details_and_submission_to_same_current_ref(ctx):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication
    from leak_risk_desktop.trial_window import TasksPage
    api,*_=ctx;doc=valid(api,STEADY);api.persist(doc)
    api.persist(doc,snapshot=True);latest=api.persist(doc,snapshot=True)
    submitted=[]
    runs=SimpleNamespace(submit_scenario=lambda ref:submitted.append(ref) or 'task')
    host=SimpleNamespace(session=api.session,scenarios=SimpleNamespace(api=api,dirty=False),
                         _m3_preferred_snapshot=None,trial_workers=[],
                         trial_runs=lambda:runs,start_task=lambda *_:None,
                         safe=lambda function:function(),navigate=lambda *_:None)
    app=QApplication.instance() or QApplication([]);page=TasksPage(host);page.timer.stop();page.poll=lambda:None
    try:
        page.reload();app.processEvents()
        assert page.choice.count()==1 and page.choice.currentData()==latest
        assert f'当前第{doc.scenario.scenario_version}次保存的最新计算输入' in page.selection.text()
        page.run_selected()
        assert submitted==[latest]
    finally:page.close()

def test_tasks_page_restores_stable_scenario_selection_after_reopen(ctx):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication
    from leak_risk_desktop.trial_window import TasksPage
    api,*_=ctx
    for _ in range(2):
        doc=valid(api,STEADY);api.persist(doc);api.persist(doc,snapshot=True)
    app=QApplication.instance() or QApplication([])
    def make_page(active_api):
        host=SimpleNamespace(session=active_api.session,
            scenarios=SimpleNamespace(api=active_api,dirty=False),
            _m3_preferred_snapshot=None,trial_workers=[],
            trial_runs=lambda:SimpleNamespace(),safe=lambda function:function(),navigate=lambda *_:None)
        page=TasksPage(host);page.timer.stop();page.poll=lambda:None;page.reload();app.processEvents();return page
    first=make_page(api)
    try:
        assert first.choice.count()==2
        first.choice.setCurrentIndex(1);app.processEvents()
        chosen=first.choice.currentData(first.SCENARIO_ID_ROLE)
    finally:first.close()
    reopened=WorkspaceSession();reopened.open(api.session.path);second_api=ScenarioWorkspace(reopened)
    second=make_page(second_api)
    try:
        assert second.choice.count()==2
        assert second.choice.currentData(second.SCENARIO_ID_ROLE)==chosen
    finally:second.close()

def test_copy_new_identity_metadata_edit_not_physical_version(ctx):
    api,*_=ctx;doc=valid(api,STEADY);copy=api.copy(doc)
    assert copy.scenario.scenario_id!=doc.scenario.scenario_id and copy.scenario.scenario_version==1
    named=api.edit(doc,name='改名称');assert named.scenario.scenario_version==doc.scenario.scenario_version

def test_warning_confirmations_individual_and_invalidated_on_edit(ctx):
    api,*_=ctx;doc=api.edit(api.new(TRANSIENT,'动态'),parameters=parameters(TRANSIENT));doc=api.adopt_selected(doc)
    assert not api.validate(doc).can_snapshot
    for warning in api.validate(doc).report['warnings']:
        if warning['requires_confirmation']:doc=api.confirm(doc,warning['code'],True)
    assert api.validate(doc).can_snapshot
    p=loads(doc.scenario_json)['model_parameters']['values'];p['output_interval_s']=3.0
    new=api.edit(doc,parameters=p)
    assert new.scenario.scenario_version>doc.scenario.scenario_version
    assert not new.scenario.model_parameters.values['confirmed_warning_codes']
    assert not api.validate(new).can_snapshot
    with pytest.raises(ValueError,match='warning_not_current'):api.confirm(new,'invented',True)

def test_fake_confirmations_from_editor_ignored(ctx):
    api,*_=ctx;doc=api.edit(api.new(STEADY,'低风'),parameters={**parameters(STEADY),'wind_x_m_s':.2,'confirmed_warning_codes':['low_wind_warning']})
    doc=api.adopt_selected(doc);assert not api.validate(doc).can_snapshot
    doc=api.confirm(doc,'low_wind_warning',True);assert api.validate(doc).can_snapshot

def test_execution_options_separate_invalid_configuration_blocked(ctx):
    api,*_=ctx;doc=valid(api,TRANSIENT)
    budget=loads((R/'34_高斯有限持续烟羽资源导出与内部验收_V0.1/外部资源预算.json').read_text(encoding='utf-8'))
    doc=api.edit(doc,execution_configuration={'resource_budget':budget,'max_frames':100,'max_concentration_values':1000000})
    check=api.validate(doc);assert check.execution_status=='validated_not_executed'
    assert 'resource_budget' not in doc.scenario.model_parameters.values
    bad=api.edit(doc,execution_configuration={'max_frames':True});assert api.validate(bad).execution_status=='invalid'

def test_m1_binding_source_fields_and_units(ctx):
    api,_,records,bundle=ctx;doc=valid(api,STEADY);s=doc.scenario
    assert s.coordinate_system['length_unit']=='m' and s.gas_mixture_id==records['mixture'].ref.record_id
    assert s.upstream_records[0]['bundle']['payload_sha256']==bundle.payload_sha256
    bad=api.edit(doc,parameters={**loads(doc.scenario_json)['model_parameters']['values'],'gas_mixture_version':'999'})
    assert any('adopted_source_mismatch' in e for e in api.validate(bad).boundary_errors)
    # Source position is an explicit scenario override, never an inferred source height.
    moved=api.edit(doc,parameters={**loads(doc.scenario_json)['model_parameters']['values'],'source_x_m':10})
    assert api.validate(moved).can_snapshot

def test_withdrawn_publication_rechecked_after_save(ctx):
    api,svc,records,_=ctx;doc=valid(api,STEADY);api.persist(doc)
    svc.withdraw_version(records['well'].ref,actor='reviewer',reason='test')
    assert not api.validate(doc).can_snapshot
    with pytest.raises(ValueError):api.persist(doc,snapshot=True)

def test_no_binding_bare_or_forged_publication(ctx,tmp_path):
    api,_,_,bundle=ctx;doc=api.edit(api.new(STEADY,'无来源'),parameters=parameters(STEADY))
    assert not api.validate(doc).can_snapshot
    path=tmp_path/'forged.json';raw=bundle.model_dump(mode='json');raw['bundle_id']='forged';path.write_text(dumps(raw),encoding='utf-8')
    ref=api.session.document.publications[0].model_copy(update={'bundle_file':str(path)})
    api.session.revise(publications=(ref,));assert not api.validate(doc.model_copy(update={'publication':ref})).can_snapshot
    path.write_text(dumps(bundle.payload.model_dump(mode='json')),encoding='utf-8')
    with pytest.raises(ValueError):api.adopt_selected(doc)

def test_screening_cannot_be_adopted(ctx,tmp_path):
    api,*_=ctx;svc,_,b=graph(tmp_path/'screen.sqlite')
    try:
        api.session.revise(publications=(),selected_bundle_id=None,m1_project_id=None,m1_database=str(tmp_path/'screen.sqlite'))
        ref=verify_publication(api.session.document,bundle_id=b.bundle_id,historical=True).reference
        api.session.revise(publications=(ref,),selected_bundle_id=ref.bundle_id,m1_project_id=ref.project_id)
        with pytest.raises(ValueError):api.adopt_selected(api.new(STEADY,'筛查'))
    finally:svc.repository.close()

def test_degadis_adopts_the_same_m1_composition_source(ctx):
    api,*_=ctx
    doc=api.adopt_selected(api.new(DEGADIS))
    values=doc.scenario.model_parameters.values
    assert doc.publication is not None
    assert values['components']
    assert isinstance(values['source_x_m'],float)
    assert isinstance(values['source_y_m'],float)

def test_cross_project_and_readonly(ctx,tmp_path):
    api,*_=ctx;doc=valid(api,STEADY);ref=api.persist(doc)
    other=WorkspaceSession();other.create('另一项目');other.save(tmp_path/'other.json');p=ScenarioWorkspace(other)
    with pytest.raises(ValueError,match='project_mismatch'):p.validate(doc)
    with pytest.raises(ValueError,match='unregistered'):p.load(ref)
    api.session.open(api.session.path,readonly=True)
    with pytest.raises(ValueError,match='readonly'):api.persist(doc)

def test_write_failure_not_saved(ctx,monkeypatch):
    api,*_=ctx;doc=valid(api,STEADY);before=api.session.document
    def fail(*a,**k):raise WorkspaceError('workspace_write_failed','path','injected')
    monkeypatch.setattr(api.session.store,'save',fail)
    with pytest.raises(ValueError):api.persist(doc)
    assert api.session.document==before and api.session.state=='save_failed'

def test_fingerprint_and_contract_mismatch(ctx):
    api,*_=ctx;doc=valid(api,STEADY);ref=api.persist(doc)
    p=Path(api.load(ref).native.path);p.write_text('{}',encoding='utf-8')
    with pytest.raises(ValueError,match='fingerprint_changed'):api.load(ref)
    from modules.module2_scenario.scenario import TransientParameters
    with pytest.raises(ValueError):Module2Scenario(calculation_mode=STEADY,model_parameters=TransientParameters())
    with pytest.raises(ValueError):api.new('API AQ7')
    with pytest.raises(ValueError):api.new('gaussian_puff_v0.1')

def test_same_version_forged_changes_rejected_and_missing_native(ctx):
    api,*_=ctx;doc=valid(api,STEADY);ref=api.persist(doc)
    raw=loads(doc.scenario_json);raw['model_parameters']['values']['release_rate_kg_s']=3
    forged=doc.model_copy(update={'scenario_json':dumps(raw)})
    with pytest.raises(ValueError,match='version_conflict'):api.persist(forged)
    Path(api.load(ref).native.path).unlink()
    assert api.items()[0][1] is None
    with pytest.raises(ValueError,match='history_unverifiable'):api.persist(doc)

def test_snapshot_rehashed_wrong_scenario_binding_rejected(ctx):
    from leak_risk_desktop.workspace import digest
    api,*_=ctx;doc=valid(api,STEADY);ref=api.persist(doc,snapshot=True)
    item=api.load(ref);native=Path(item.native.path);data=loads(native.read_text(encoding='utf-8'));data['release_rate_kg_s']=2
    native.write_text(dumps(data),encoding='utf-8');nr=item.native.model_copy(update={'sha256':digest(native.read_bytes())})
    outer=Path(ref.path);outer.write_text(item.model_copy(update={'native':nr}).model_dump_json(),encoding='utf-8')
    ref=ref.model_copy(update={'sha256':digest(outer.read_bytes())});api.session.revise(scenario_refs=(ref,))
    with pytest.raises(ValueError,match='snapshot_binding_mismatch'):api.load(ref)

def test_wind_rose_valid_frozen_projection_and_no_metadata_in_snapshot(ctx):
    api,*_=ctx;doc=valid(api,STEADY)
    rose=dict(wind_rose_dataset_id='test',wind_rose_dataset_version='1',direction_sector_id='N',
        direction_label='北来风',speed_bin_id='4-6',wind_from_deg=0.,speed_min_m_s=4.,speed_max_m_s=6.,
        representative_speed_m_s=5.,representative_speed_method='bin_midpoint',occurrence_probability=.1,stability_class='D')
    doc=api.edit(doc,wind_input_mode='wind_rose',wind_rose=rose)
    assert api.validate(doc).can_snapshot
    native=loads(Path(api.load(api.persist(doc,snapshot=True)).native.path).read_text(encoding='utf-8'))
    assert native['wind_x_m_s']==0 and native['wind_y_m_s']==-5 and 'wind_rose' not in native

@pytest.mark.parametrize('mode,key,value',[(STEADY,'wind_x_m_s',True),(TRANSIENT,'output_interval_s','5'),(DEGADIS,'mass_release_rate_kg_s',False)])
def test_strict_invalid_values_can_be_saved_as_draft_not_snapshot(ctx,mode,key,value):
    api,*_=ctx;doc=valid(api,mode);data=loads(doc.scenario_json)['model_parameters']['values'];data[key]=value
    doc=api.edit(doc,parameters=data);ref=api.persist(doc)
    assert api.load(ref).document.scenario.model_parameters.values[key]==value
    with pytest.raises(ValueError,match='snapshot_blocked'):api.persist(doc,snapshot=True)

def test_wind_rose_direction_gate_kept_in_frozen_m2(ctx):
    api,*_=ctx;doc=valid(api,STEADY)
    bad=api.edit(doc,wind_input_mode='wind_rose',wind_rose={})
    assert not api.validate(bad).can_snapshot
    assert api.validate(doc).can_snapshot

@pytest.mark.parametrize('text',['{"x":1,"x":2}','{"x":NaN}','{"x":Infinity}'])
def test_json_strict(text):
    with pytest.raises(ValueError):loads(text)

def test_all_model_fields_have_individual_editors_and_no_added_model():
    from leak_risk_desktop.scenario_page import definitions,unit
    for mode in (STEADY,TRANSIENT,DEGADIS):
        assert set(definitions(mode))==PARAMETER_TYPES[mode].allowed_fields-{'confirmed_warning_codes'}
    assert unit('release_rate_kg_s')=='kg/s' and unit('ambient_pressure_pa')=='Pa(a)'

@pytest.fixture
def window(ctx):
    from PySide6.QtWidgets import QApplication
    from leak_risk_desktop.p1_window import P1MainWindow
    app=QApplication.instance() or QApplication([]);w=P1MainWindow();w.open_project(ctx[0].session.path);w.show();app.processEvents()
    yield w,app
    w.scenarios.confirm_leave=lambda:'discard';w.confirm_unsaved=lambda:'discard';w.close();app.processEvents()

def test_real_widget_switch_models_preserves_saved_drafts(window):
    w,app=window;p=w.scenarios;w.navigate(2);p.new();p.name.setText('稳态草稿');p.save();sid=p.doc.scenario.scenario_id
    p.mode.setCurrentIndex(1);p.new();p.name.setText('动态草稿');p.save();assert p.doc.scenario.calculation_mode==TRANSIENT
    p.mode.setCurrentIndex(0);assert p.doc.scenario.scenario_id==sid and p.name.text()=='稳态草稿'
    assert 'release_start_time_s' not in p.editors
    p.mode.setCurrentIndex(2);p.new();assert 'diagnostic_only' in p.editors and 'eval_heights_m' not in p.editors

def test_real_widget_dirty_cancel_and_project_reset(window,tmp_path):
    w,app=window;p=w.scenarios;w.navigate(2);p.new();p.confirm_leave=lambda:'cancel';w.navigate(4);assert w.current_page==2
    p.mode.setCurrentIndex(1);assert p.mode.currentData()==STEADY
    other=WorkspaceSession();other.create('隔离项目');other.save(tmp_path/'other.json')
    assert not w.open_project(other.path)
    p.confirm_leave=lambda:'discard';assert w.open_project(other.path)
    assert p.doc is None and not p.drafts and p.history.count()==0

def test_real_widget_three_forms_scroll_focus_readonly(window):
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    w,app=window;p=w.scenarios;w.navigate(2)
    for i in range(3):
        p.confirm_leave=lambda:'discard';p.mode.setCurrentIndex(i);p.new()
        for size in [(1366,768),(1920,1080)]:
            w.resize(*size);app.processEvents();p.name.setFocus();QTest.keyClick(p.name,Qt.Key.Key_Tab);app.processEvents()
            assert QApplication.focusWidget() is not p.name
            assert w.title.height()>=w.title.heightForWidth(w.title.width())
    assert all(not b.isEnabled() for b in w.disabled_actions)
