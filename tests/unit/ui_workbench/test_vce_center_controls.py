"""Explicit adoption, real background integration, scene/package and downstream identity."""
import time
from copy import deepcopy
import pytest
from PySide6.QtCore import Qt,QTimer,QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from matplotlib.backend_bases import MouseEvent
from test_fire_linked_controls import app,ctx,prepare_linked,fill
from leak_risk_desktop.vce_center_state import find_integral,read_integral,stale_reason,validate_request_center
from leak_risk_desktop.fire_adapter import FireSceneStore
from leak_risk_desktop.trial_service import TrialRuns,sha,loads
from leak_risk_desktop.fire_drafts import save_drafts
from leak_risk_desktop import project_transfer
from leak_risk_desktop.workspace import WorkspaceSession
from services.vce_center import volume_center


def wait(w,app):
    worker=w.trial_workers[-1];end=time.monotonic()+25
    while worker.isRunning() and time.monotonic()<end:app.processEvents();QTest.qWait(2)
    app.processEvents();assert not worker.isRunning()
    return worker


def test_manual_not_overwritten_modes_map_click_and_missing_m1_leak(ctx,app):
    w,_,_=ctx;p=w.fire_page;fill(p,'vce');p.editors['source_x_m'].setText('321.25');p.editors['source_y_m'].setText('123.5')
    p.select_well();p.reload();assert p.editors['source_x_m'].text()=='321.25'
    p.adopt_base_leak()
    assert float(p.editors['source_x_m'].text())==p.well.currentData().x_m
    assert p.center_state['base_adoption']['station_id']==p.well.currentData().station_id
    assert p.center_state['coordinate_kind']=='station_xy_explicitly_adopted_as_release'
    def select():
        dialog=QApplication.activeModalWidget();m=dialog.map;m.canvas.draw()
        x,y=m.context.frame.local_to_display(350.,250.);px,py=m.ax.transData.transform((x,y))
        event=MouseEvent('button_press_event',m.canvas,px,py,button=1)
        m.canvas.callbacks.process('button_press_event',event);dialog.accept()
    QTimer.singleShot(50,select);p.open_center_map()
    assert float(p.editors['source_x_m'].text())==pytest.approx(350.)
    assert float(p.editors['source_y_m'].text())==pytest.approx(250.)
    p.center_basis.setText('依据设备平面位置');saved=p.save_linked()
    assert saved['metadata']['equivalent_center']['source']=='地图点选'
    p.load_body(saved);assert p.center_basis.text()=='依据设备平面位置'
    assert p.prepare_body()['metadata']['equivalent_center']==saved['metadata']['equivalent_center']


def test_cloud_preview_adoption_reuse_history_and_project_package(ctx,app,tmp_path,monkeypatch):
    w,path,_=ctx;p=w.fire_page;prepare_linked(p,w);p.add_point()
    for c,v in zip((2,3,4),(125.,200.,0.)):p.points.item(0,c).setText(str(v))
    original=(p.editors['source_x_m'].text(),p.editors['source_y_m'].text())
    w.show();app.processEvents();QTest.mouseClick(p.center_preview,Qt.MouseButton.LeftButton)
    worker=wait(w,app);runs=w.trial_runs();request,state=runs.read(worker.task)
    assert request['kind']=='cloud' and state['status']=='succeeded',state
    assert p.center_mode.currentData()=='volume_weighted'
    app.processEvents()
    c=volume_center(read_integral(runs,worker.task,p.cloud_request())[1])
    assert float(p.editors['source_x_m'].text())==c['x_m']
    assert p.editors['source_x_m'].isReadOnly()
    p.center_basis.setText('采用当前采样域真实可燃柱体积矩')
    saved=p.save_linked();_,r=p.prepare_legacy_link()
    from services.optimized_vce_link import ColumnQueries
    monkeypatch.setattr(ColumnQueries,'column',lambda *a,**k:pytest.fail('must reuse verified integral'))
    task=p.run();wait(w,app);assert runs.read(task)[1]['status']=='succeeded'
    assert not stale_reason(runs,task)
    hashes={f.name:sha(f.read_bytes()) for f in (runs.root/task).iterdir() if f.is_file()}
    before=loads((runs.root/task/'result.json').read_text(encoding='utf-8'))
    p.center_mode.setCurrentIndex(0);p.editors['source_x_m'].setText(str(c['x_m']+10));p.editors['source_y_m'].setText(str(c['y_m']))
    newer=p.save_linked();assert newer['revision']>saved['revision']
    assert '旧中心' in stale_reason(runs,task)
    moved=p.run();wait(w,app);assert runs.read(moved)[1]['status']=='succeeded'
    after=loads((runs.root/moved/'result.json').read_text(encoding='utf-8'))
    assert before['summary']==after['summary']
    a,b=before['downstream_vce_result']['payload'],after['downstream_vce_result']['payload']
    assert a['minor_injury_radius_m']==b['minor_injury_radius_m'] and b['source_x_m']==a['source_x_m']+10
    pa=loads((runs.root/task/'publication.json').read_text(encoding='utf-8'))
    pb=loads((runs.root/moved/'publication.json').read_text(encoding='utf-8'))
    assert pa['dataset']['values'][0]['value']!=pb['dataset']['values'][0]['value']
    from modules.module4_fire_explosion.tno import dpbar_from_rbar,load_formal_tno_dataset
    import math
    for native,pub in ((a,pa),(b,pb)):
        point=pub['dataset']['grid']['points'][0]
        radius=math.hypot(point['global_x_m']-native['source_x_m'],point['global_y_m']-native['source_y_m'])
        pressure=dpbar_from_rbar(load_formal_tno_dataset(),native['r0'],radius/native['sachs_length_scale_m'])*101325.
        assert pub['dataset']['values'][0]['value']==pytest.approx(pressure)
    from leak_risk_desktop.trial_risk import make_risk_request
    with pytest.raises(ValueError,match='旧中心'):
        make_risk_request(runs,task,frequency=1e-5,probability=1.,residual=0.,basis='测试',confirm_test=True)
    from leak_risk_desktop.m6_gis_data import M1SpatialReader
    from leak_risk_desktop.vce_field import VceFieldStore
    from leak_risk_desktop.jet_field import FieldSettings
    reader=M1SpatialReader(w.session);context=reader.load(reader.list_regions()[0][0]);store=VceFieldStore(runs)
    fa=store.generate(task,context,FieldSettings(nodes_per_axis=11,max_half_width_m=5000))
    fb=store.generate(moved,context,FieldSettings(nodes_per_axis=11,max_half_width_m=5000))
    import numpy as np
    assert np.allclose(np.asarray(fb['x_m'])-np.asarray(fa['x_m']),10.)
    assert np.allclose(fa['values_kpa'],fb['values_kpa'],equal_nan=True)
    assert hashes=={f.name:sha(f.read_bytes()) for f in (runs.root/task).iterdir() if f.is_file()}
    save_drafts(w.session,p.export_editor())
    package=project_transfer.export_project(path,tmp_path/'中心恢复.wsrproject')
    imported=project_transfer.import_project(package,tmp_path/'中文 空格 新目录')
    restored=TrialRuns(imported);assert restored.read(moved)[0]['metadata']['equivalent_center']==runs.read(moved)[0]['metadata']['equivalent_center']
    session=WorkspaceSession();session.open(imported);bodies=[b for _,b in FireSceneStore(session).items()]
    weighted=next(b for b in bodies if b['metadata']['equivalent_center']['mode']=='volume_weighted')
    # Adopted cloud task is carried with the project, and validates after relocation.
    original_request=runs.request(task);validate_request_center(restored,original_request)
    assert weighted['metadata']['equivalent_center']['method']==c['method']
    assert '旧中心' in stale_reason(restored,task) and not stale_reason(restored,moved)
