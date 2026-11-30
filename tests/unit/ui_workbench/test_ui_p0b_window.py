"""Real Qt integration with immutable existing model artifacts, no computation."""
from pathlib import Path
import sys
import pytest
from PySide6.QtCore import QTimer,Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QDialog
from leak_risk_desktop.window import MainWindow
from leak_risk_desktop.workspace import WorkspaceSession
from leak_risk_desktop.result_index import register_result
ROOT=Path(__file__).resolve().parents[4]
RAW=ROOT/'04_计算与测试结果/53_模块6结果展示第一阶段_V0.1/样例原始模型结果'

@pytest.fixture
def browser_window(tmp_path):
    app=QApplication.instance() or QApplication([])
    s=WorkspaceSession();s.create('长名称只读结果应用测试 · 非工程资料 H₂S / CH₄')
    ref,_=register_result(s.document,kind='m3_steady',title='现有真实模型生成的开发结果',input_path=str(RAW/'steady_input.json'),result_path=str(RAW/'steady_result.json'))
    s.revise(result_refs=(ref,));s.save(tmp_path/'workspace.json')
    w=MainWindow(s);w.show();app.processEvents()
    yield w,app
    w.confirm_unsaved=lambda:'discard';w.close();app.processEvents()

def test_p0b_qt_list_details_filters_navigation_no_computation(browser_window):
    w,app=browser_window;calls=[]
    forbidden={'run_steady_gaussian_vce_link','publish_m4_effect_field','run_dispersion','route_module3','route_module4','calculate_risk_v13','collect_transient_plume_run','run_project_diagnostic_case','export_view'}
    def profile(frame,event,arg):
        if event=='call' and frame.f_code.co_name in forbidden:calls.append(frame.f_code.co_name)
    old=sys.getprofile();sys.setprofile(profile)
    try:
        w.navigate(6);b=w.result_browser;assert not b.rows
        b.lane.setCurrentIndex(1);assert len(b.rows)==1 and '受限' in b.notice.text()
        b.search.setText('missing');assert not b.rows
        b.search.clear();assert len(b.rows)==1
        def close_dialog():
            for top in QApplication.topLevelWidgets():
                if isinstance(top,QDialog):top.accept()
        QTimer.singleShot(100,close_dialog);b.open_selected()
        w.navigate(3);w.navigate(6);assert len(b.rows)==1
        assert all(not action.isEnabled() for action in w.disabled_actions)
    finally:sys.setprofile(old)
    assert calls==[]

def test_p0b_qt_switch_resets_filters_and_rows(browser_window,tmp_path):
    w,app=browser_window;w.navigate(6);w.result_browser.lane.setCurrentIndex(1)
    other=WorkspaceSession();other.create('Other');other.save(tmp_path/'other.json')
    assert w.open_project(other.path)
    assert not w.result_browser.rows and w.result_browser.lane.currentData()=='ordinary'
    assert not w.session.messages and w.result_summary.count()==1

def test_p0b_qt_reopen_reference_and_readonly_registration(browser_window):
    w,app=browser_window;refs=w.session.document.result_refs
    assert w.open_project(w.session.path,readonly=True)
    w.navigate(6);w.result_browser.lane.setCurrentIndex(1)
    assert w.session.document.result_refs==refs and len(w.result_browser.rows)==1
    assert not w.result_browser.register.isEnabled() and w.result_browser.details.isEnabled()

def test_p0b_qt_dirty_leave_cancel(browser_window):
    w,app=browser_window;w.session.revise(name='unsaved');w.confirm_unsaved=lambda:'cancel'
    w.navigate(6);assert w.current_page==0 and w.session.dirty

def test_p0b_qt_states_long_names_and_focus(browser_window):
    w,app=browser_window;w.navigate(6);w.result_browser.lane.setCurrentIndex(1)
    for width,height in ((1366,768),(1920,1080)):
        w.resize(width,height);app.processEvents()
        assert w.title.height()>=w.title.heightForWidth(w.title.width())
        w.result_browser.search.setFocus();QTest.keyClick(w.result_browser.search,Qt.Key.Key_Tab);app.processEvents()
        assert QApplication.focusWidget() is not w.result_browser.search
    assert w.result_browser.table.item(0,2).text()=='受限可查看'
    w.resize(911,512);app.processEvents()
    assert w.result_browser.table.viewport().height()>=100
    assert w.result_scroll.verticalScrollBar().maximum()>0

def test_p0b_qt_unavailable_reason_is_visible(browser_window,tmp_path):
    w,app=browser_window;r=w.session.document.result_refs[0]
    w.session.revise(result_refs=(r.model_copy(update={'path':str(tmp_path/'missing.json')}),));w.session.save()
    w.navigate(6);w.result_browser.lane.setCurrentIndex(1)
    assert w.result_browser.table.item(0,2).text()=='不可浏览数值'
    assert 'file_missing' in w.result_browser.table.item(0,4).text()
