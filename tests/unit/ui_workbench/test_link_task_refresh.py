"""Task-list refresh must not monopolize the UI during linked integration."""
from types import SimpleNamespace
from test_progress_and_fire_layout import app, _Host
from leak_risk_desktop.trial_window import TasksPage, TrialMainWindow


def test_hidden_or_running_timer_never_reads_payloads(app,tmp_path):
    host=_Host();host.session.path=tmp_path/'project.json';host.trial_workers=[]
    calls=[]
    runs=SimpleNamespace(root=tmp_path,list=lambda:calls.append(1) or [])
    host.trial_runs=lambda:runs
    page=TasksPage(host);page.timer.stop()
    try:
        page.poll_visible_idle();assert not calls
        page.show();app.processEvents()
        host.trial_workers=[SimpleNamespace(isRunning=lambda:True)]
        page.poll_visible_idle();page.poll();assert not calls
        host.trial_workers=[]
        page.poll_visible_idle();assert len(calls)==1
        page.poll_visible_idle();assert len(calls)==1
        (tmp_path/'task').mkdir();(tmp_path/'task/state.json').write_text('{}')
        page.poll_visible_idle();assert len(calls)==2
        page.reset();page.poll_visible_idle();assert len(calls)==3
    finally:page.close();page.deleteLater();app.processEvents()


def test_verified_worker_events_update_without_rescan_and_keep_phase_percent(app,tmp_path):
    host=_Host();host.session.path=tmp_path/'project.json';host.trial_workers=[]
    host.trial_runs=lambda:SimpleNamespace(root=tmp_path,list=lambda:(_ for _ in ()).throw(AssertionError('unexpected scan')))
    page=TasksPage(host);page.timer.stop()
    request=dict(task_id='a'*32,kind='link',model='steady_vce',metadata={'name':'联动'},created_at='2026-10-14T00:00:00+00:00',inputs={'large':'not retained'})
    page.choice.blockSignals(True);page.choice.addItem('prepared fixture')
    page.choice.setItemData(0,SimpleNamespace(snapshot_ref=object(),issue=''),page.RECORD_ROLE);page.choice.blockSignals(False)
    try:
        page.accept_completed(request['task_id'],request,dict(status='queued'))
        assert 'inputs' not in page.rows[0][1]
        for stage,percent in [('筛选',99),('精算',5)]:
            page.live_progress(request['task_id'],dict(status='running',stage=stage,work_progress={'percent':percent}))
            assert page.progress.value()==percent and stage in page.progress.format()
            assert stage in page.process.toPlainText() and '正在计算' in page.details.text()
        page.accept_completed(request['task_id'],request,dict(status='succeeded'))
        assert page.progress.value()==100 and len(page.rows)==1 and page.start.isEnabled()
    finally:page.close();page.deleteLater();app.processEvents()


def test_old_project_worker_signals_cannot_update_current_task_page():
    received=[]
    host=SimpleNamespace(session=SimpleNamespace(path='new',document=SimpleNamespace(workspace_id='new-id')),
        trial_tasks=SimpleNamespace(live_progress=lambda *args:received.append(args),accept_completed=lambda *args:received.append(args)))
    host.owns_worker=lambda worker:TrialMainWindow.owns_worker(host,worker)
    worker=SimpleNamespace(runs=SimpleNamespace(path='old',owner='old-id'),task='a'*32)
    TrialMainWindow.task_progress(host,worker,{'status':'running'})
    TrialMainWindow.task_request_ready(host,worker,{'task_id':worker.task})
    assert received==[]
