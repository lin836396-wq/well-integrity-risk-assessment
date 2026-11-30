"""P0-A real Qt widgets, software fixtures only; never invoke a calculation service."""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QFileDialog
from module1_support import graph
from leak_risk_desktop import SYSTEM_NAME
from leak_risk_desktop.window import MainWindow,PAGES,nav_icon
from leak_risk_desktop.workspace import WorkspaceSession,WorkspaceError


@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app,tmp_path):
    s=WorkspaceSession();s.create('UI软件测试');s.save(tmp_path/'work.json')
    w=MainWindow(s);w.show();app.processEvents()
    yield w
    w.confirm_unsaved=lambda:'discard';w.confirm_reference_discard=lambda:True;w.close();app.processEvents()


def test_real_six_module_navigation_no_fake_actions(window,app):
    assert window.windowTitle()==SYSTEM_NAME and len(window.nav)==7
    assert all(not b.isEnabled() for b in window.disabled_actions)
    for i in range(7):
        QTest.mouseClick(window.nav[i],Qt.MouseButton.LeftButton);app.processEvents()
        assert window.current_page==i and window.stack.currentIndex()==i
        assert window.nav[i].isChecked() and not nav_icon(i).isNull()
    assert 'H₂S' in window.validation_label.text() and 'CH₄' in window.validation_label.text()


def test_dirty_navigation_cancel_and_discard(window,app):
    original=window.session.document.name
    window.name_edit.setFocus();window.name_edit.selectAll();QTest.keyClicks(window.name_edit,'edited')
    assert window.form_dirty
    window.confirm_unsaved=lambda:'cancel';window.navigate(3)
    assert window.current_page==0 and window.name_edit.text()=='edited'
    window.confirm_unsaved=lambda:'discard';window.navigate(3)
    assert window.current_page==3 and window.name_edit.text()==original


def test_dirty_switch_cancel_keeps_entire_context(window,tmp_path):
    other=WorkspaceSession();other.create('另一个项目');other.save(tmp_path/'other.json')
    original=window.session.document;window.name_edit.setText('draft');window.mark_dirty()
    window.confirm_unsaved=lambda:'cancel'
    assert not window.open_project(other.path)
    assert window.session.document==original and window.form_dirty


def test_successful_switch_clears_context_and_messages(window,tmp_path):
    window.session.notify(2,'blocked','旧项目阻断');window.bundle_id.setText('old-id')
    other=WorkspaceSession();other.create('第二工作区');other.save(tmp_path/'other.json')
    assert window.open_project(other.path)
    assert window.session.document.workspace_id==other.document.workspace_id
    assert window.verification is None and not window.session.messages and not window.bundle_id.text()
    assert window.current_page==0 and not window.message.isVisible()


def test_success_and_failure_badges_are_real(window,monkeypatch):
    window.name_edit.setText('真实保存');window.mark_dirty()
    assert window.save_project() and '已保存' in window.save_badge.text()
    window.name_edit.setText('没有保存');window.mark_dirty()
    def fail(*args,**kwargs):raise WorkspaceError('workspace_write_failed','path','模拟只读写入失败')
    monkeypatch.setattr(window.session.store,'save',fail)
    assert not window.save_project() and '保存失败' in window.save_badge.text()
    assert window.session.dirty and 'write_failed' in window.message.text()


def test_new_save_dialog_cancel_never_claims_saved(app,tmp_path,monkeypatch):
    w=MainWindow();w.session.create('尚未落盘');w.reset_context()
    monkeypatch.setattr(QFileDialog,'getSaveFileName',lambda *args:('',''))
    assert not w.save_project() and '尚未保存' in w.save_badge.text()
    w.confirm_unsaved=lambda:'discard';w.close()


def test_readonly_open_blocks_editing(window):
    assert window.open_project(window.session.path,readonly=True)
    assert not window.save_button.isEnabled() and not window.name_edit.isEnabled()
    assert not window.register_button.isEnabled() and '只读' in window.save_badge.text()


def test_error_message_survives_navigation_and_success(window):
    window.report(WorkspaceError('source_unapproved','bundle','数据资格不足'))
    window.navigate(4);window.session.notify(4,'workspace_saved','保存完成');window.refresh()
    assert 'source_unapproved' in window.message.text()
    assert len(window.session.messages)==2 and '2' in window.messages_button.text()


def test_register_then_reopen_revalidates_withdrawal(window,tmp_path):
    db=tmp_path/'m1.sqlite';svc,r,b=graph(db,engineering=True)
    try:
        window.session.revise(m1_database=str(db));window.load_form();window.bundle_id.setText(b.bundle_id)
        window.register_bundle()
        assert window.verification.formal_eligible and window.session.document.selected_bundle_id==b.bundle_id
        assert window.save_project()
        svc.withdraw_version(r['well'].ref,actor='reviewer',reason='test')
        assert window.open_project(window.session.path)
        assert window.verification is None and '未验证' in window.version.text()
        assert any(m.code=='source_unapproved' for m in window.session.messages)
    finally:svc.repository.close()


def test_history_registration_never_selects_formal_version(window,tmp_path):
    db=tmp_path/'synthetic.sqlite';svc,r,b=graph(db)
    try:
        window.session.revise(m1_database=str(db));window.load_form();window.bundle_id.setText(b.bundle_id)
        window.register_bundle();assert window.verification is None and not window.session.document.publications
        window.history.setChecked(True);window.register_bundle()
        assert window.verification.historical and not window.verification.formal_eligible
        assert window.session.document.selected_bundle_id is None and '仅历史' in window.version.text()
    finally:svc.repository.close()


def test_keyboard_focus_and_title_fit(window,app):
    for width,height in [(1366,768),(1920,1080)]:
        window.resize(width,height);app.processEvents()
        assert window.title.height()>=window.title.heightForWidth(window.title.width())
        assert window.title.fontMetrics().inFontUcs4(ord('₂'))
        assert window.title.fontMetrics().inFontUcs4(ord('₄'))
        window.name_edit.setFocus();QTest.keyClick(window.name_edit,Qt.Key.Key_Tab);app.processEvents()
        assert QApplication.focusWidget() is not window.name_edit


def test_missing_file_failure_keeps_current_project(window,tmp_path):
    before=window.session.document
    assert not window.open_project(tmp_path/'absent.json')
    assert window.session.document==before and 'workspace_missing' in window.message.text()


def test_missing_reference_reported_without_creating_database(window,tmp_path):
    db=tmp_path/'missing.sqlite'
    window.session.revise(m1_database=str(db));window.session.save()
    assert window.open_project(window.session.path)
    assert 'reference_missing' in window.message.text() and not db.exists()


def test_unregistered_reference_input_navigation_can_cancel(window):
    window.navigate(1);window.bundle_id.setFocus();QTest.keyClicks(window.bundle_id,'draft-id')
    window.confirm_reference_discard=lambda:False;window.navigate(3)
    assert window.current_page==1 and window.reference_dirty
    window.confirm_reference_discard=lambda:True;window.navigate(3)
    assert window.current_page==3 and not window.reference_dirty and not window.bundle_id.text()
