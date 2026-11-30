"""P1-2A boundary tests. Existing fixtures are software data, not engineering cases."""
import json,threading
from pathlib import Path
import pytest
from test_ui_p1_scenarios import ctx,valid,parameters
from leak_risk_desktop.scenario_workspace import STEADY,TRANSIENT,DEGADIS,ScenarioWorkspace
from leak_risk_desktop.steady_run import SteadyRunService
from leak_risk_desktop.workspace import WorkspaceSession,digest
from leak_risk_desktop.result_index import inspect_reference,list_results

def prepared(ctx):
    api,*_=ctx;doc=valid(api,STEADY);api.persist(doc);ref=api.persist(doc,snapshot=True)
    return api,doc,ref,SteadyRunService(api.session.path)
def submit(api,doc,ref,service):
    return service.submit(api.session,ref,scenario_id=doc.scenario.scenario_id,scenario_version=doc.scenario.scenario_version)

def test_real_router_p0_readback_861_and_native_identity(ctx,monkeypatch):
    api,doc,ref,svc=prepared(ctx);t=submit(api,doc,ref,svc);state=svc.execute(t)
    assert state.status=='succeeded',state
    assert state.native_run_id and state.native_run_id!=t.artifact_id
    s=WorkspaceSession();s.open(api.session.path);inspection=inspect_reference(s.document,state.result_reference)
    assert inspection.capability=='partial' and inspection.lane=='limited'
    assert inspection.quality!='FORMAL'
    data=json.loads(Path(state.result_reference.path).read_text(encoding='utf-8'))
    assert len(data['x_global_m'])==21 and len(data['x_global_m'][0])==41
    assert SteadyRunService(api.session.path).read(t)==state
    paths=[Path(state.result_reference.path),Path(state.result_reference.input_file.path)]
    hashes=[digest(p.read_bytes()) for p in paths]
    import modules.module3_dispersion.router as router
    import modules.module4_fire_explosion.publication as pub
    import services.module3_vce_adapter as link
    calls=[]
    def forbidden(*a,**kw):calls.append(True);raise AssertionError('browse called solver')
    for owner,key in [(router,'route_module3'),(pub,'publish_m4_effect_field'),(link,'run_steady_gaussian_vce_link')]:monkeypatch.setattr(owner,key,forbidden)
    for _ in range(2):
        assert svc.read(t).status=='succeeded';assert len(list_results(s.document,lane='limited'))==1
    assert calls==[] and hashes==[digest(p.read_bytes()) for p in paths]

@pytest.mark.parametrize('mode',[TRANSIENT,DEGADIS])
def test_nonsteady_mode_rejected(ctx,mode):
    api,*_=ctx;doc=valid(api,mode);ref=api.persist(doc,snapshot=True);svc=SteadyRunService(api.session.path)
    with pytest.raises(ValueError,match='mode_not_enabled'):submit(api,doc,ref,svc)

@pytest.mark.parametrize('bad',['project','version','scenario','draft','readonly','dirty'])
def test_submission_identity_and_saved_gate(ctx,tmp_path,bad):
    api,doc,ref,svc=prepared(ctx)
    if bad=='project':
        s=WorkspaceSession();s.create('other');s.save(tmp_path/'other.json');api=ScenarioWorkspace(s);svc=SteadyRunService(s.path)
    elif bad=='version':doc=api.edit(doc,parameters={**dict(doc.scenario.model_parameters.values),'release_rate_kg_s':2})
    elif bad=='scenario':doc=api.copy(doc)
    elif bad=='draft':ref=api.persist(doc)
    elif bad=='readonly':api.session.readonly=True
    else:api.session.revise(name='unsaved')
    with pytest.raises(ValueError):submit(api,doc,ref,svc)

def test_snapshot_tamper_rejected(ctx):
    api,doc,ref,svc=prepared(ctx);item=api.load(ref);p=Path(item.native.path);d=json.loads(p.read_text(encoding='utf-8'));d['release_rate_kg_s']=99;p.write_text(json.dumps(d),encoding='utf-8')
    with pytest.raises(ValueError,match='fingerprint'):submit(api,doc,ref,svc)

def test_snapshot_wrong_schema_rehashed_still_rejected(ctx):
    api,doc,ref,svc=prepared(ctx);item=api.load(ref);p=Path(item.native.path);d=json.loads(p.read_text(encoding='utf-8'));d['input_schema_version']='wrong';p.write_text(json.dumps(d),encoding='utf-8')
    item=item.model_copy(update={'native':item.native.model_copy(update={'sha256':digest(p.read_bytes())})})
    q=Path(ref.path);q.write_text(item.model_dump_json(),encoding='utf-8');new=ref.model_copy(update={'sha256':digest(q.read_bytes())})
    api.session.revise(scenario_refs=tuple(new if r==ref else r for r in api.session.document.scenario_refs));api.session.save()
    with pytest.raises(ValueError):submit(api,doc,new,svc)

def test_old_version_or_confirmation_cannot_run(ctx):
    api,doc,ref,svc=prepared(ctx)
    new=api.edit(doc,parameters={**dict(doc.scenario.model_parameters.values),'wind_x_m_s':.2});api.persist(new)
    with pytest.raises(ValueError,match='historical_revision'):submit(api,doc,ref,svc)
    assert not api.validate(new).can_snapshot

def test_publication_withdrawn_between_submission_and_worker(ctx):
    api,doc,ref,svc=prepared(ctx);task=submit(api,doc,ref,svc)
    ctx[1].withdraw_version(ctx[2]['well'].ref,actor='reviewer',reason='test')
    state=svc.execute(task);assert state.status=='failed' and state.stage=='preflight'
    assert not svc.session().document.result_refs

def test_duplicate_submission_and_execution_do_not_repeat_or_clobber(ctx,monkeypatch):
    api,doc,ref,svc=prepared(ctx);t=submit(api,doc,ref,svc)
    with pytest.raises(ValueError,match='duplicate_submission'):submit(api,doc,ref,svc)
    a=svc.execute(t);assert a.status=='succeeded'
    with pytest.raises(ValueError,match='duplicate_execution'):svc.execute(t)
    assert svc.read(t)==a

def test_running_edit_does_not_change_pinned_input(ctx,monkeypatch):
    api,doc,ref,svc=prepared(ctx);t=submit(api,doc,ref,svc)
    import modules.module3_dispersion.router as router
    original=router.route_module3;entered=threading.Event();release=threading.Event();seen=[]
    def wait(mode,snap,**kw):
        seen.append(snap.release_rate_kg_s);entered.set();assert release.wait(15);return original(mode,snap,**kw)
    monkeypatch.setattr(router,'route_module3',wait)
    result=[];th=threading.Thread(target=lambda:result.append(svc.execute(t)));th.start();assert entered.wait(15)
    new=api.edit(doc,parameters={**dict(doc.scenario.model_parameters.values),'release_rate_kg_s':3});api.persist(new)
    release.set();th.join(20)
    assert result[0].status=='succeeded' and seen==[1.0]
    assert svc.submission(t).scenario_version==doc.scenario.scenario_version

@pytest.mark.parametrize('stage',['model','write_result','register_result','write_state'])
def test_failures_never_claim_success(ctx,monkeypatch,stage):
    api,doc,ref,svc=prepared(ctx);t=submit(api,doc,ref,svc)
    import leak_risk_desktop.steady_run as r
    import modules.module3_dispersion.router as router
    def fail(*a,**kw):raise OSError('injected '+stage)
    if stage=='model':monkeypatch.setattr(router,'route_module3',fail)
    elif stage=='register_result':monkeypatch.setattr(svc,'_register',fail)
    elif stage=='write_state':monkeypatch.setattr(svc,'_state',fail)
    else:
        orig=r.write_new
        def write(p,raw):
            if p.name=='result.json':fail()
            orig(p,raw)
        monkeypatch.setattr(r,'write_new',write)
    s=svc.execute(t);assert s.status=='failed' and 'injected' in s.error_message
    assert not svc.session().document.result_refs

def test_restart_pending_not_assumed_success_or_reexecuted(ctx):
    api,doc,ref,svc=prepared(ctx);t=submit(api,doc,ref,svc);new=SteadyRunService(api.session.path)
    assert new.read(t).error_code=='process_contact_unverified'
    with pytest.raises(ValueError,match='task_not_submitted'):new.execute(t)

@pytest.mark.parametrize('target',['input','result','state'])
def test_restart_tampered_artifacts_unavailable(ctx,target):
    api,doc,ref,svc=prepared(ctx);t=submit(api,doc,ref,svc);a=svc.execute(t);assert a.status=='succeeded'
    p=Path(a.result_reference.input_file.path if target=='input' else a.result_reference.path if target=='result' else str(Path(t.path).parent/'state.json'))
    if target=='state':
        d=json.loads(p.read_text(encoding='utf-8'));d['native_run_id']='forged';p.write_text(json.dumps(d),encoding='utf-8')
    else:p.write_bytes(p.read_bytes()+b' ')
    with pytest.raises(ValueError):SteadyRunService(api.session.path).read(t)

def test_registration_disk_failure_keeps_input_and_no_success(ctx,monkeypatch):
    api,doc,ref,svc=prepared(ctx);t=submit(api,doc,ref,svc)
    from leak_risk_desktop.workspace import WorkspaceStore
    original=WorkspaceStore.save;before=api.session.path.read_bytes()
    def fail(self,value,path,**kw):
        if value.result_refs:raise OSError('registration index denied')
        return original(self,value,path,**kw)
    monkeypatch.setattr(WorkspaceStore,'save',fail)
    s=svc.execute(t);assert s.status=='failed' and s.stage=='register_result'
    assert api.session.path.read_bytes()==before and s.result_reference is None

def test_unsubmitted_or_cross_task_receipt_rejected(ctx,tmp_path):
    api,doc,ref,svc=prepared(ctx);t=submit(api,doc,ref,svc)
    other=WorkspaceSession();other.create('other');other.save(tmp_path/'other.json')
    with pytest.raises(ValueError):SteadyRunService(other.path).read(t)
    with pytest.raises(ValueError):svc.execute(t.model_copy(update={'artifact_id':'forged'}))

def test_snapshot_modified_after_submit_never_calls_solver(ctx,monkeypatch):
    api,doc,ref,svc=prepared(ctx);t=submit(api,doc,ref,svc);p=Path(api.load(ref).native.path);p.write_bytes(p.read_bytes()+b' ')
    import modules.module3_dispersion.router as router
    calls=[]
    def fail(*a,**kw):calls.append(1);raise AssertionError('should be blocked')
    monkeypatch.setattr(router,'route_module3',fail)
    assert svc.execute(t).stage=='preflight' and calls==[]

def test_empty_result_not_accepted(ctx,monkeypatch):
    api,doc,ref,svc=prepared(ctx);t=submit(api,doc,ref,svc)
    import modules.module3_dispersion.router as router
    monkeypatch.setattr(router,'route_module3',lambda *a,**kw:None)
    state=svc.execute(t);assert state.status=='failed' and not svc.session().document.result_refs

def test_ui_background_responsive_and_readonly_browser(ctx,monkeypatch):
    from PySide6.QtCore import QEventLoop,QTimer
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    from leak_risk_desktop.p12_window import P12MainWindow
    app=QApplication.instance() or QApplication([])
    api,doc,ref,svc=prepared(ctx);w=P12MainWindow();w.open_project(api.session.path)
    w.scenarios.doc=doc;w.scenarios.drafts[STEADY]=doc;w.scenarios.saved_docs[doc.scenario.scenario_id]=doc;w.scenarios.dirty=False;w.scenarios.render();w.navigate(3)
    import modules.module3_dispersion.router as router
    original=router.route_module3;gate=threading.Event();entered=threading.Event();calls=[]
    def slow(mode,snapshot,**kwargs):
        calls.append((mode,snapshot.snapshot_id,kwargs));entered.set();assert gate.wait(15);return original(mode,snapshot,**kwargs)
    monkeypatch.setattr(router,'route_module3',slow)
    try:
        assert w.runs.run_button.isEnabled();w.runs.submit();assert entered.wait(15)
        worker=w.runs.workers[-1];completed=[];completion_loop=QEventLoop()
        def record_completion(result):
            completed.append(result);completion_loop.quit()
        worker.completed.connect(record_completion)
        QTest.qWait(80);assert not w.runs.run_button.isEnabled()
        w.navigate(2);assert w.current_page==2
        w.scenarios.editors['release_rate_kg_s'][0].setText('3');w.scenarios.mark()
        timeout=QTimer();timeout.setSingleShot(True);timeout.timeout.connect(completion_loop.quit);timeout.start(15000)
        gate.set()
        completion_loop.exec();timeout.stop()
        assert completed,'后台任务未在15秒内发出真实完成事件'
        assert len(calls)==1 and calls[0][2]=={'execution_options':None}
        assert w.scenarios.dirty and w.scenarios.editors['release_rate_kg_s'][0].text()=='3'
        assert w.runs.rows[0][1].status=='succeeded'
        w.scenarios.confirm_leave=lambda:'discard';w.runs.browse();assert w.current_page==6
        assert len(w.result_browser.rows)==1
        assert len(calls)==1
    finally:
        gate.set()
        for th in w.runs.workers:th.wait(15000)
        w.scenarios.dirty=False;w.close()
