"""V140 UI events, immutable projection bundle roundtrip and task isolation."""
import time
import pytest
from PySide6.QtCore import Qt,QTimer,QEvent,QPoint
from PySide6.QtTest import QTest
from matplotlib.collections import PolyCollection,LineCollection
from test_vce_field_map import case,app,_linked,settings
from test_fire_linked_controls import ctx,prepare_linked,sources
from leak_risk_desktop.flammable_projection import load_projection
from leak_risk_desktop.trial_service import TrialRuns,loads,sha
from leak_risk_desktop import project_transfer
from leak_risk_desktop.workspace import WorkspaceSession
from leak_risk_desktop.vce_field import VceFieldStore
from leak_risk_desktop.m6_gis_data import M1SpatialReader


def wait(worker,app):
    deadline=time.monotonic()+25
    while worker.isRunning() and time.monotonic()<deadline:app.processEvents();QTest.qWait(2)
    app.processEvents();assert not worker.isRunning()


def test_projection_checked_boundaries_toggle_pan_direct_and_bundle(case,app,tmp_path):
    _,task=_linked(case);runs=case.runs;request,state=runs.read(task)
    p,note=load_projection(runs,task,request)
    assert '不是地面' in note and len(p['positive_cells'])==8
    hashes={f.name:sha(f.read_bytes()) for f in (runs.root/task).iterdir() if f.is_file()}
    w=case.w;w.show();w.navigate(6);f=w.results_framework;f.tabs.setCurrentIndex(2);f.fire_tabs.setCurrentIndex(2)
    app.processEvents();page=f.vce_page;page.results.setCurrentIndex(page.results.findData(task));app.processEvents()
    page.nodes.setValue(11);QTest.mouseClick(page.generate,Qt.MouseButton.LeftButton)
    wait(page.worker,app)
    assert page.projection is not None and page.field is not None
    page.draw();page.canvas.draw()
    assert any(isinstance(c,PolyCollection) and c.get_alpha()==.16 for c in page.ax.collections)
    before=(page.ax.get_xlim(),page.ax.get_ylim())
    QTest.mouseClick(page.show_flammable,Qt.MouseButton.LeftButton,pos=QPoint(10,page.show_flammable.height()//2));app.processEvents()
    assert not page.show_flammable.isChecked()
    assert not any(isinstance(c,PolyCollection) and c.get_alpha()==.16 for c in page.ax.collections)
    QTest.mouseClick(page.show_flammable,Qt.MouseButton.LeftButton,pos=QPoint(10,page.show_flammable.height()//2));app.processEvents()
    assert (page.ax.get_xlim(),page.ax.get_ylim())==before
    assert hashes=={f.name:sha(f.read_bytes()) for f in (runs.root/task).iterdir() if f.is_file()}
    page.results.setCurrentIndex(page.results.findData(case.task));app.processEvents()
    assert page.projection is None and not page.show_flammable.isEnabled()
    assert '独立VCE' in page.projection_note.text()
    package=project_transfer.export_project(case.path,tmp_path/'VCE空间.wsrproject')
    imported=project_transfer.import_project(package,tmp_path/'中文 空格 导入')
    restored=TrialRuns(imported);r,s=restored.read(task)
    q,_=load_projection(restored,task,r);assert q==p
    session=WorkspaceSession();session.open(imported)
    reader=M1SpatialReader(session);context=reader.load(reader.list_regions()[0][0])
    VceFieldStore(restored).verify(task,context)
    f.reset();assert page.projection is None and page.request is None


def test_actual_worker_cancel_and_project_change_cannot_publish_to_new_project(ctx,app,tmp_path):
    w,path,_=ctx;p=w.fire_page;prepare_linked(p,w,large=True);p.add_point()
    for c,v in zip((2,3,4),(600.,250.,0.)):p.points.item(0,c).setText(str(v))
    w.show();app.processEvents();beats=[];timer=QTimer();timer.setInterval(1);timer.timeout.connect(lambda:beats.append(1));timer.start()
    QTest.mouseClick(p.start_button,Qt.MouseButton.LeftButton);app.processEvents()
    worker=w.trial_workers[-1];task=worker.task
    assert not p.start_button.isEnabled() and p.cancel_link_button.isEnabled()
    QTest.mouseClick(p.cancel_link_button,Qt.MouseButton.LeftButton)
    wait(worker,app);timer.stop()
    assert worker.runs.read(task)[1]['status']=='cancelled'
    assert not (worker.runs.root/task/'result.json').exists()
    assert p.progress.value()!=100 and p.start_button.isEnabled()
    # Start another genuine job, then switch the owning project while it runs.
    p.name.setText('隔离任务');QTest.mouseClick(p.start_button,Qt.MouseButton.LeftButton)
    second=w.trial_workers[-1];assert second is not worker
    w.session.create('另一项目');w.session.save(tmp_path/'另一项目.json');w.reset_context()
    wait(second,app)
    assert second.runs.read(second.task)[1]['status']=='cancelled'
    assert p._active_task is None and p.progress.value()!=100
    assert not w.trial_runs().list()
    assert beats  # real Qt event loop received ticks while task was alive


def test_projection_integrity_and_unavailable_hide(case):
    _,task=_linked(case);r,state=case.runs.read(task)
    file=case.runs.root/task/'flammable_projection.json';file.write_text('{}',encoding='utf-8')
    with pytest.raises(ValueError,match='不可用'):load_projection(case.runs,task,r)
