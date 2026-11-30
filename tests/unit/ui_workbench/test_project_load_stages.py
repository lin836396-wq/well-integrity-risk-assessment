"""V141: real stage sequence, task isolation, cancellation and compact layout."""
import threading
from types import SimpleNamespace
from PySide6.QtCore import Qt,QPoint,QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox
from test_project_load_progress import app,saved_project,project_package,wait_for_load
from leak_risk_desktop.trial_window import TrialMainWindow,ProjectLoadWorker


def dispose(w,app):
    w.deleteLater();app.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()


def test_no_busy_no_backward_and_stale_worker_is_ignored(tmp_path,app):
    w=TrialMainWindow()
    try:
        w._project_load_worker=current=SimpleNamespace()
        for stage in (1,2,3,2,4):
            w._receive_project_load_progress(current,dict(stage=stage,text=str(stage)))
            assert w.project_load_progress.maximum()==4
            assert w.project_load_progress.value()==w._project_load_stage-1
            assert w.project_load_progress.format()!='100%'
        previous=(w.project_load_step.text(),w.project_load_progress.value())
        old=SimpleNamespace()
        w._receive_project_load_progress(old,dict(stage=4,text='old',complete=True))
        w._project_load_done(dict(ok=True,path='wrong'),old);w._project_load_finished(old)
        assert (w.project_load_step.text(),w.project_load_progress.value())==previous
        assert w._project_load_outcome is None and w._project_load_worker is current
    finally:w._project_load_worker=None;dispose(w,app)


def test_completion_only_after_interface_prepared_and_repeat_open(tmp_path,app,monkeypatch):
    a=saved_project(tmp_path/'a.json','A');b=saved_project(tmp_path/'b.json','B')
    w=TrialMainWindow();w.guard_leave=lambda:True
    checked=[];original=w.reset_context
    def reset():
        checked.append((w.project_load_step.text(),w.project_load_progress.format()))
        assert w.project_load_progress.value()<4
        original()
    monkeypatch.setattr(w,'reset_context',reset)
    try:
        for source in (a,a,b):
            assert w._begin_project_load('project',source)
            wait_for_load(app,w)
            assert w.session.path==source.resolve()
            assert w.project_load_progress.format()=='100%'
        assert len(checked)==3
    finally:dispose(w,app)


def test_cancel_real_worker_preserves_current_project(tmp_path,app,monkeypatch):
    from leak_risk_desktop import project_transfer
    original=project_transfer.inventory;entered=threading.Event();release=threading.Event()
    def controlled(*args,**kwargs):
        entered.set();assert release.wait(5)
        return original(*args,**kwargs)
    monkeypatch.setattr(project_transfer,'inventory',controlled)
    a=saved_project(tmp_path/'a.json','原项目');b=saved_project(tmp_path/'b.json','不会切入')
    w=TrialMainWindow();w.session.open(a);w.reset_context();w.guard_leave=lambda:True;w.show()
    try:
        assert w._begin_project_load('project',b);assert entered.wait(5)
        QTest.mouseClick(w.cancel_load_button,Qt.MouseButton.LeftButton)
        assert w.project_load_progress.format()=='正在取消'
        release.set();wait_for_load(app,w)
        assert w.session.path==a.resolve() and w.project_load_progress.format()=='已取消'
        assert w.open_button.isEnabled()
    finally:release.set();dispose(w,app)


def test_readonly_open_reuses_verified_worker_catalogue(tmp_path, app):
    source = saved_project(tmp_path/'readonly.json', '只读验收')
    w = TrialMainWindow()
    w.guard_leave = lambda: True
    w.readonly_open.setChecked(True)
    try:
        w._begin_project_load('project', source)
        worker = w._project_load_worker
        wait_for_load(app, w)
        assert w.session.readonly
        assert w.trial_runs() is worker.prepared_runs
    finally:
        dispose(w, app)


def test_failed_interface_restores_old_project_not_100(tmp_path,app,monkeypatch):
    a=saved_project(tmp_path/'a.json','原项目');b=saved_project(tmp_path/'b.json','新项目')
    w=TrialMainWindow();w.session.open(a);w.reset_context();w.guard_leave=lambda:True
    monkeypatch.setattr(QMessageBox,'warning',lambda *args:None)
    monkeypatch.setattr(w,'check_references',lambda:(_ for _ in ()).throw(ValueError('界面验证失败')))
    try:
        w._begin_project_load('project',b);wait_for_load(app,w)
        assert w.session.path==a.resolve() and w.project_load_progress.format()=='失败'
        assert w.project_load_progress.value()!=4 and w.open_button.isEnabled()
    finally:dispose(w,app)


def test_project_switch_while_worker_pending_does_not_restore_old_target(tmp_path,app,monkeypatch):
    from leak_risk_desktop import project_transfer
    original=project_transfer.inventory;entered=threading.Event();release=threading.Event()
    def controlled(*args,**kwargs):
        entered.set();assert release.wait(5)
        return original(*args,**kwargs)
    monkeypatch.setattr(project_transfer,'inventory',controlled)
    a=saved_project(tmp_path/'a.json','原项目');b=saved_project(tmp_path/'b.json','过期目标');c=saved_project(tmp_path/'c.json','当前项目')
    w=TrialMainWindow();w.session.open(a);w.reset_context();w.guard_leave=lambda:True
    try:
        w._begin_project_load('project',b);assert entered.wait(5)
        w.session.open(c);w.reset_context()
        release.set();wait_for_load(app,w)
        assert w.session.path==c.resolve() and w.project_load_progress.format()=='已取消'
    finally:release.set();dispose(w,app)


def test_package_cancel_cleans_staging_and_keeps_original(tmp_path,app,monkeypatch):
    from leak_risk_desktop import project_transfer
    original=project_transfer.inventory;entered=threading.Event();release=threading.Event()
    def controlled(*args,**kwargs):
        entered.set();assert release.wait(5)
        return original(*args,**kwargs)
    monkeypatch.setattr(project_transfer,'inventory',controlled)
    a=saved_project(tmp_path/'a.json','原项目');b=saved_project(tmp_path/'b.json','包内项目')
    package=project_package(b,tmp_path/'b.wsrproject');dest=tmp_path/'imported'
    w=TrialMainWindow();w.session.open(a);w.reset_context();w.guard_leave=lambda:True
    before={p.name for p in tmp_path.iterdir()}
    try:
        w._begin_project_load('package',package,dest);assert entered.wait(5)
        w.cancel_project_load();release.set();wait_for_load(app,w)
        assert w.session.path==a.resolve() and w.project_load_progress.format()=='已取消'
        # The configured root may be created, but no project or hidden staging
        # directory may survive a cancelled import.
        assert dest.is_dir() and list(dest.iterdir())==[]
        assert {p.name for p in tmp_path.iterdir()}==before|{dest.name}
    finally:release.set();dispose(w,app)


def test_progress_is_between_name_card_and_results_without_horizontal_scroll(tmp_path,app):
    w=TrialMainWindow();w.show()
    try:
        for width,height in ((1366,768),(1920,1080)):
            w.resize(width,height);w._update_project_load_progress(dict(stage=2,text='读取并核验基础资料、场景及结果'))
            app.processEvents()
            origin=lambda c:c.mapTo(w,QPoint(0,0))
            assert origin(w.name_edit).y()+w.name_edit.height()<=origin(w.project_load_panel).y()
            assert origin(w.project_load_panel).y()+w.project_load_panel.height()<=origin(w.existing_results_button).y()
            assert w.stack.widget(0).horizontalScrollBar().maximum()==0
            assert w.project_load_progress.height()>=w.project_load_progress.fontMetrics().height()
    finally:dispose(w,app)


def test_import_location_row_is_compact_and_reachable(tmp_path,app):
    w=TrialMainWindow();w.show()
    try:
        for width,height in ((1366,768),(1920,1080)):
            w.resize(width,height);app.processEvents()
            origin=lambda c:c.mapTo(w,QPoint(0,0))
            label_top=origin(w.import_location_label).y()
            assert origin(w.import_package_button).y()+w.import_package_button.height()<=label_top
            assert label_top+w.import_location_label.height()<=origin(w.name_edit).y()
            assert w.change_import_location_button.isVisible()
            assert w.open_import_location_button.isVisible()
            assert w.stack.widget(0).horizontalScrollBar().maximum()==0
    finally:dispose(w,app)
