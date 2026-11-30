"""P0-A+B freeze gates. Existing model artifacts, software-only M1 approval fixture.

No physical solver is used to prepare or exercise these tests.
"""
from pathlib import Path
import json
import sys
import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication,QDialog,QTableWidget,QTabWidget
from module1_support import graph
from leak_risk_desktop.window import MainWindow
from leak_risk_desktop.workspace import WorkspaceSession,digest
from leak_risk_desktop.result_index import register_result,inspect_reference,file_ref

ROOT=Path(__file__).resolve().parents[4]
RAW=ROOT/'04_计算与测试结果/53_模块6结果展示第一阶段_V0.1/样例原始模型结果'
FORBIDDEN={'run_dispersion','route_module3','route_module4','run_steady_gaussian_vce_link',
    'publish_m4_effect_field','calculate_risk','calculate_risk_v13','run_project_diagnostic_case',
    'run_prepared_native_case','collect_transient_plume_run','iter_transient_plume_frames',
    'evaluate_transient_plume_field','export_view'}

@pytest.fixture
def merged(tmp_path):
    app=QApplication.instance() or QApplication([])
    svc,records,bundle=graph(tmp_path/'m1.sqlite',engineering=True)
    session=WorkspaceSession();session.create('合并软件验收 H₂S / CH₄，不是工程项目')
    session.revise(m1_database=str(tmp_path/'m1.sqlite'));session.save(tmp_path/'workspace.json')
    window=MainWindow(session);window.show();app.processEvents()
    yield window,svc,records,bundle,app
    window.confirm_unsaved=lambda:'discard';window.confirm_reference_discard=lambda:True
    window.close();svc.repository.close();app.processEvents()

def add_steady(window):
    ref,state=register_result(window.session.document,kind='m3_steady',title='原位既有开发稳态结果',
        input_path=str(RAW/'steady_input.json'),result_path=str(RAW/'steady_result.json'),
        expected_identity={'scenario_id':'SCN-TEST-0001','scenario_version':'1'})
    window.session.revise(result_refs=(ref,));assert window.save_project()
    return ref,state

def test_merged_clean_publish_browse_switch_restart_readonly(merged,tmp_path):
    w,svc,records,b,app=merged
    paths=[RAW/'steady_input.json',RAW/'steady_result.json',Path(w.session.document.m1_database)]
    before={str(p):digest(p.read_bytes()) for p in paths};calls=[]
    def profile(frame,event,arg):
        if event=='call' and frame.f_code.co_name in FORBIDDEN:calls.append(frame.f_code.co_name)
    previous=sys.getprofile();sys.setprofile(profile)
    try:
        w.navigate(1);w.bundle_id.setText(b.bundle_id);w.register_bundle()
        assert w.verification.formal_eligible and w.save_project()
        ref,state=add_steady(w)
        assert ref.project_id==b.project_id and ref.association=='explicit_workspace_association'
        assert not ref.basis_publication  # Never invent a publication lineage absent upstream.
        assert state.capability=='partial' and state.quality=='SCREENING_ONLY'
        original=w.session.document;w.navigate(6);browser=w.result_browser
        assert not browser.rows;browser.lane.setCurrentIndex(1);assert len(browser.rows)==1
        browser.search.setText('absent');assert not browser.rows
        browser.search.clear();observed=[]
        def examine_dialog():
            for dialog in QApplication.topLevelWidgets():
                if isinstance(dialog,QDialog):
                    tabs=dialog.findChild(QTabWidget);tabs.setCurrentIndex(1)
                    table=tabs.widget(1).findChild(QTableWidget)
                    observed.append((table.rowCount(),table.item(0,0).text()))
                    dialog.accept()
        QTimer.singleShot(50,examine_dialog);browser.open_selected()
        assert observed==[(len(state.views[0].samples),state.views[0].samples[0].point_id)]
        first=w.session.path;other=WorkspaceSession();other.create('隔离第二项目');other.save(tmp_path/'other.json')
        w.session.notify(6,'test_block','旧项目阻断');w.refresh()
        assert w.open_project(other.path) and not w.session.messages and not browser.rows
        assert w.verification is None and not w.bundle_id.text()
        assert w.open_project(first) and w.verification.formal_eligible
        assert w.session.document==original
        restarted=WorkspaceSession();restarted.open(first)
        fresh=MainWindow(restarted)
        try:
            fresh.check_references();fresh.revalidate_selected();fresh.navigate(6)
            fresh.result_browser.lane.setCurrentIndex(1)
            assert fresh.verification.formal_eligible
            assert fresh.session.document==original
            assert inspect_reference(fresh.session.document,ref)==state
        finally:fresh.close()
    finally:sys.setprofile(previous)
    assert calls==[]
    assert before=={str(p):digest(p.read_bytes()) for p in paths}

@pytest.mark.parametrize('attack',['forged','bare','withdrawn','screening','missing_database'])
def test_merged_failed_publication_visible_and_never_grants_entry(merged,tmp_path,attack):
    w,svc,records,b,app=merged
    if attack in ('forged','bare'):
        value=b.model_dump(mode='json')
        if attack=='bare':value=value['payload']
        else:value['project_version']=999
        path=tmp_path/'attack.json';path.write_text(json.dumps(value),encoding='utf-8');w.bundle_path.setText(str(path))
    elif attack=='screening':
        s,_,bundle=graph(tmp_path/'screening.sqlite');s.repository.close()
        w.session.revise(m1_database=str(tmp_path/'screening.sqlite'));w.load_form();w.bundle_id.setText(bundle.bundle_id)
    else:
        w.bundle_id.setText(b.bundle_id)
        if attack=='withdrawn':svc.withdraw_version(records['well'].ref,actor='reviewer',reason='software negative test')
        if attack=='missing_database':w.session.revise(m1_database=str(tmp_path/'absent.sqlite'));w.load_form()
    w.register_bundle()
    assert w.verification is None and not w.session.document.publications
    assert '未验证' in w.version.text() and w.session.messages
    assert all(not a.isEnabled() for a in w.disabled_actions)
    reason=w.message.text();w.confirm_unsaved=lambda:'save';w.navigate(2)
    assert w.message.text()==reason and w.verification is None

@pytest.mark.parametrize('attack,code',[('missing','file_missing'),('hash','content_changed'),
    ('project','project_mismatch'),('scenario','identity_mismatch'),('contract','contract_mismatch'),('failed','run_failed')])
def test_merged_invalid_results_no_data_and_reason_visible(merged,tmp_path,attack,code):
    w,_,_,_,_=merged;ref,_=add_steady(w)
    if attack=='missing':ref=ref.model_copy(update={'path':str(tmp_path/'absent.json')})
    if attack=='hash':ref=ref.model_copy(update={'sha256':'0'*64})
    if attack=='project':ref=ref.model_copy(update={'workspace_id':'other'})
    if attack=='contract':ref=ref.model_copy(update={'version':'invalid'})
    if attack=='scenario':
        ids=dict(ref.native_identity);ids['scenario_version']='999';ref=ref.model_copy(update={'native_identity':tuple(sorted(ids.items()))})
    if attack=='failed':
        d=json.loads((RAW/'steady_result.json').read_bytes());d['run_status']='failed'
        path=tmp_path/'failed.json';path.write_text(json.dumps(d),encoding='utf-8')
        f=file_ref(path);ref=ref.model_copy(update={'path':f.path,'sha256':f.sha256})
    w.session.revise(result_refs=(ref,));assert w.save_project();w.navigate(6)
    browser=w.result_browser;browser.lane.setCurrentIndex(1)
    assert browser.rows[0][1].code==code and not browser.rows[0][1].views
    assert browser.table.item(0,2).text()=='不可浏览数值'
    assert code in browser.table.item(0,4).text()
