"""P1-2A v0.1.1: failure durability and asynchronous project ownership.

Fixtures are software test data. No frozen numerical baseline is changed.
"""
from pathlib import Path
from types import SimpleNamespace
import json
import pytest
from test_ui_p12a import prepared,submit
from test_ui_p1_scenarios import ctx
from leak_risk_desktop.workspace import WorkspaceSession,digest
from leak_risk_desktop.steady_run import SteadyRunService
from leak_risk_desktop.scenario_workspace import STEADY


def window(api,doc):
    from PySide6.QtWidgets import QApplication
    from leak_risk_desktop.p12_window import P12MainWindow
    app=QApplication.instance() or QApplication([])
    w=P12MainWindow();w.open_project(api.session.path)
    w.scenarios.doc=doc;w.scenarios.drafts[STEADY]=doc
    w.scenarios.saved_docs[doc.scenario.scenario_id]=doc
    w.scenarios.render();w.scenarios.dirty=False;w.navigate(3)
    return app,w


def deny_claim(monkeypatch,partial=False):
    import leak_risk_desktop.steady_run as mod
    original=mod.write_new
    def write(path,raw):
        if path.name=='execution.claim':
            if partial:path.write_bytes(b'partial')
            raise PermissionError('claim fault for software test')
        return original(path,raw)
    monkeypatch.setattr(mod,'write_new',write)


def prohibit_solver(monkeypatch):
    import modules.module3_dispersion.router as router
    calls=[]
    def forbidden(*a,**kw):calls.append(1);raise AssertionError('unexpected solver')
    monkeypatch.setattr(router,'route_module3',forbidden)
    return calls


@pytest.mark.parametrize('partial',[False,True])
def test_claim_failure_persisted_isolated_never_retried(ctx,monkeypatch,partial):
    api,doc,ref,svc=prepared(ctx);task=submit(api,doc,ref,svc)
    calls=prohibit_solver(monkeypatch);deny_claim(monkeypatch,partial)
    state=svc.execute(task)
    assert state.status=='failed' and state.stage=='write_claim'
    assert state.error_code=='write_claim_failed' and state.exception_type=='PermissionError'
    assert svc.read(task)==state==SteadyRunService(api.session.path).read(task)
    folder=Path(task.path).parent
    before={p.name:digest(p.read_bytes()) for p in folder.iterdir() if p.is_file()}
    with pytest.raises(ValueError,match='duplicate_execution'):svc.execute(task)
    with pytest.raises(ValueError,match='duplicate_submission'):submit(api,doc,ref,svc)
    assert before=={p.name:digest(p.read_bytes()) for p in folder.iterdir() if p.is_file()}
    assert not (folder/'result.json').exists() and not svc.session().document.result_refs and calls==[]


def test_claim_and_state_storage_failure_visible_and_restart_closed(ctx,monkeypatch):
    api,doc,ref,svc=prepared(ctx);task=submit(api,doc,ref,svc)
    calls=prohibit_solver(monkeypatch);deny_claim(monkeypatch)
    def failed_state(*a,**kw):raise OSError('state disk also denied')
    monkeypatch.setattr(svc,'_state',failed_state)
    state=svc.execute(task)
    assert state.status=='failed' and state.stage=='state_persistence_failed'
    assert '状态无法持久化' in state.error_message and 'claim fault' in state.error_message
    assert svc.read(task)==state
    assert json.loads((Path(task.path).parent/'state.json').read_text(encoding='utf-8'))['status']=='pending'
    with pytest.raises(ValueError,match='duplicate_execution'):svc.execute(task)
    restarted=SteadyRunService(api.session.path);recovered=restarted.read(task)
    assert recovered.status=='failed' and recovered.stage=='recovery_unverified'
    assert 'execution.claim缺失' in recovered.error_message
    with pytest.raises(ValueError,match='task_not_submitted'):restarted.execute(task)
    assert not restarted.session().document.result_refs and calls==[]


@pytest.mark.parametrize('claim,expected',[(None,'缺失'),(b'partial','不一致'),('valid','身份一致')])
def test_restart_inspects_actual_claim_and_never_computes(ctx,monkeypatch,claim,expected):
    api,doc,ref,svc=prepared(ctx);task=submit(api,doc,ref,svc)
    if claim is not None:(Path(task.path).parent/'execution.claim').write_bytes(task.artifact_id.encode() if claim=='valid' else claim)
    calls=prohibit_solver(monkeypatch);restarted=SteadyRunService(api.session.path)
    before={p.name:digest(p.read_bytes()) for p in Path(task.path).parent.iterdir()}
    state=restarted.read(task)
    assert state.status=='failed' and state.error_code=='process_contact_unverified'
    assert expected in state.error_message and '不会自动重跑' in state.error_message
    assert calls==[] and before=={p.name:digest(p.read_bytes()) for p in Path(task.path).parent.iterdir()}


def test_restart_mismatched_task_receipt_not_queue(ctx):
    api,doc,ref,svc=prepared(ctx);task=submit(api,doc,ref,svc)
    p=svc.root/('task-'+task.artifact_id+'.json')
    p.write_text(task.model_copy(update={'sha256':'0'*64}).model_dump_json(),encoding='utf-8')
    state=SteadyRunService(api.session.path).read(task)
    assert state.status=='failed' and '收据与提交不一致' in state.error_message


def test_project_switch_back_restart_and_no_selection(ctx,tmp_path):
    api,doc,ref,svc=prepared(ctx);task=submit(api,doc,ref,svc);state=svc.execute(task)
    app,w=window(api,doc)
    other=WorkspaceSession();other.create('empty B');other.save(tmp_path/'B.json')
    try:
        for _ in range(2):
            assert task.artifact_id in w.runs.details.toPlainText()
            w.open_project(other.path);w.navigate(3);app.processEvents()
            assert w.runs.tasks.count()==0 and w.runs.tasks.currentRow()==-1
            assert w.runs.details.toPlainText()=='当前项目尚未提交任务'
            assert not w.runs.view.isEnabled()
            w.open_project(api.session.path);w.navigate(3)
        w.runs.tasks.setCurrentRow(-1)
        assert task.artifact_id not in w.runs.details.toPlainText() and not w.runs.view.isEnabled()
    finally:w.close()
    app,w=window(api,doc)
    try:
        assert state.native_run_id in w.runs.details.toPlainText()
        assert w.runs.view.isEnabled()
    finally:w.close()


@pytest.mark.parametrize('field',['application_task_id','submission_sha256'])
def test_wrong_async_task_signal_rejected(ctx,field):
    api,doc,ref,svc=prepared(ctx);task=submit(api,doc,ref,svc);state=svc.execute(task)
    app,w=window(api,doc)
    worker=SimpleNamespace(service=svc,receipt=task,isRunning=lambda:False)
    w.runs.workers.append(worker)
    try:
        before=w.runs.details.toPlainText()
        w.runs.completed(worker,state.model_copy(update={field:'forged'}))
        assert w.runs.details.toPlainText()==before
        assert not any(m.code=='steady_succeeded' for m in w.session.messages)
        assert any('callback_task_mismatch' in m.text for m in w.session.messages)
    finally:w.close()


def test_callback_same_path_replaced_project_identity_rejected(ctx):
    api,doc,ref,svc=prepared(ctx);task=submit(api,doc,ref,svc);state=svc.execute(task)
    app,w=window(api,doc)
    worker=SimpleNamespace(service=svc,receipt=task,isRunning=lambda:False);w.runs.workers.append(worker)
    try:
        # Same disk path is insufficient ownership: in-memory project is different.
        w.session.document=w.session.document.model_copy(update={'workspace_id':'different-workspace'})
        w.runs.completed(worker,state)
        assert not any(m.code=='steady_succeeded' for m in w.session.messages)
        assert w.session.document.workspace_id=='different-workspace'
    finally:w.session.document=w.session.saved;w.close()


def test_ui_claim_and_state_failure_stays_visible_on_poll(ctx,monkeypatch):
    from PySide6.QtTest import QTest
    api,doc,ref,svc=prepared(ctx);app,w=window(api,doc)
    calls=prohibit_solver(monkeypatch);deny_claim(monkeypatch)
    service=w.runs.service();original=service._state
    def state_write(task,**kw):
        if kw['status']=='failed':raise OSError('state disk denied')
        return original(task,**kw)
    monkeypatch.setattr(service,'_state',state_write)
    try:
        w.runs.submit()
        for _ in range(150):
            QTest.qWait(20)
            if not any(x.isRunning() for x in w.runs.workers):break
        QTest.qWait(100);w.runs.poll()
        assert w.runs.rows[0][1].status=='failed'
        assert '状态无法持久化' in w.runs.details.toPlainText()
        assert not w.runs.view.isEnabled() and calls==[]
        assert not w.session.document.result_refs
    finally:
        for worker in w.runs.workers:worker.wait(10000)
        w.close()


@pytest.mark.parametrize('persist_failure',[False,True])
def test_async_claim_failure_delivered_only_to_owner(ctx,tmp_path,monkeypatch,persist_failure):
    import threading
    from PySide6.QtTest import QTest
    import leak_risk_desktop.steady_run as mod
    api,doc,ref,_=prepared(ctx);app,w=window(api,doc)
    service=w.runs.service();entered=threading.Event();gate=threading.Event()
    original_write=mod.write_new;original_state=service._state
    def write(p,raw):
        if p.name=='execution.claim':
            entered.set();assert gate.wait(20);raise PermissionError('delayed claim failure')
        return original_write(p,raw)
    def state(t,**kw):
        if persist_failure and kw['status']=='failed':raise OSError('state fault')
        return original_state(t,**kw)
    monkeypatch.setattr(mod,'write_new',write);monkeypatch.setattr(service,'_state',state)
    calls=prohibit_solver(monkeypatch)
    try:
        w.runs.submit();assert entered.wait(20)
        other=WorkspaceSession();other.create('empty B');other.save(tmp_path/'B.json')
        w.open_project(other.path);w.navigate(3);gate.set()
        for _ in range(200):
            QTest.qWait(20)
            if not any(x.isRunning() for x in w.runs.workers):break
        QTest.qWait(100);w.runs.poll()
        assert not w.runs.rows and w.runs.details.toPlainText()=='当前项目尚未提交任务'
        assert not any(m.code=='steady_failed' for m in w.session.messages)
        w.open_project(api.session.path);w.navigate(3)
        assert w.runs.rows[0][1].status=='failed' and not w.runs.view.isEnabled()
        assert 'delayed claim failure' in w.runs.details.toPlainText() and calls==[]
    finally:
        gate.set()
        for worker in w.runs.workers:worker.wait(20000)
        w.close()
