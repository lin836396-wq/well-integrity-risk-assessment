"""M4 desktop-only adoption/units/progress tests; isolated synthetic fixtures."""
from __future__ import annotations
from dataclasses import replace
import importlib.util
import math
from pathlib import Path
import time
from types import SimpleNamespace
import pytest
from PySide6.QtCore import Qt,QTimer,QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QComboBox,QDialog,QListWidget,QPushButton
from leak_risk_desktop.fire_adapter import (FireSceneStore,FireSources,ABSOLUTE_TEMPERATURES,
    temperatures_to_display,temperatures_to_native,well_trace,monitor_snapshot,
    monitor_ground_position_snapshot,point_grid)
from leak_risk_desktop.trial_window import TrialMainWindow,FirePage,M4_LABELS
from leak_risk_desktop.fire_controls import (MAX_DESKTOP_VCE_LINK_CELLS,
    parse_vce_link_cell_limit,read_vce_link_cell_limit,write_vce_link_cell_limit,
    ground_monitor_status)
from leak_risk_desktop.trial_service import TrialRuns,loads
from leak_risk_desktop.m1_monitor import MonitorPointManager
from leak_risk_desktop.workspace import WorkspaceSession,digest
from contracts.m3_input import CoordinateSystem
from modules.module4_fire_explosion import route_module4

def helper(path,name):
    spec=importlib.util.spec_from_file_location(name,path);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod
HERE=Path(__file__).parent
sources=helper(HERE/'test_ui_m2_scene_sources.py','fire_source_helpers');sources.M1AggregateMainWindow=TrialMainWindow
frozen=helper(HERE.parent/'module4/test_module4_router.py','fire_frozen_helpers')
links=helper(HERE.parents[1]/'integration/module3_module4/test_steady_gaussian_vce_link.py','fire_link_helpers')

@pytest.fixture(scope='session')
def app():return QApplication.instance() or QApplication([])

@pytest.fixture
def ctx(tmp_path,app,monkeypatch):
    monkeypatch.setenv('WELLSTATIONRISK_SETTINGS_DIR',str(tmp_path/'settings'))
    # Keep the UI's real directory writability probe inside the test workspace.
    from leak_risk_desktop.visual_theme import settings
    settings().setValue('projects/import_root',str(tmp_path));settings().sync()
    w,path,aggregate,*_=sources._build_project(tmp_path,app)
    w.scenarios.dirty=False;w.navigate(4);w.fire_page.reload()
    yield w,path,aggregate
    for worker in w.trial_workers:worker.wait(10000)
    sources._close(w,app);w.deleteLater();app.sendPostedEvents(None,QEvent.Type.DeferredDelete)

def fill(page,model='jet_fire'):
    native={'jet_fire':lambda:frozen.jet_input('vertical'),'fireball':frozen.fireball_input,'vce':frozen.direct_vce_input}[model]()
    page.mode.setCurrentIndex(page.mode.findData(model));page.name.setText('模块4界面定向验证')
    page.select_region();page.well.setCurrentIndex(1)
    values=temperatures_to_display(native.model_dump())
    for k,e in page.editors.items():
        if isinstance(e,QComboBox):e.setCurrentIndex(e.findData(values.get(k)))
        else:e.setText('' if values.get(k) is None else str(values[k]))
    page.editors['source_z_m'].setText('0')
    page.points.setRowCount(0);page.add_point()
    r=25. if model=='vce' else 8. if model=='jet_fire' else 300.
    for c,v in zip((2,3,4),(values['source_x_m']+r,values['source_y_m'],0.)):page.points.item(0,c).setText(str(v))
    return native

def prepare_linked(page,window,*,large=False,source_height=None):
    region=page.region.currentData();crs=region.coordinate_system
    coordinate=CoordinateSystem.model_validate({key:crs.get(key) for key in CoordinateSystem.model_fields})
    snapshot=links.linked_snapshot(x_max=1002.5,y_half=252.5) if large else links.linked_snapshot()
    # UI lineage fixture must use the exact M1 physical properties it claims.
    # Frozen solver fixtures intentionally use separately rounded constants.
    from leak_risk_desktop.scenario_sources import ScenarioSourceCatalog,gas_components
    from contracts.m3_input import M3InputSnapshot
    station=page.sources.stations(region)[0]
    gas=ScenarioSourceCatalog(window.session).current_gas(region,station.station_id).record
    snapshot=M3InputSnapshot.model_validate(dict(snapshot.model_dump(mode='json'),components=gas_components(gas)))
    if source_height is not None:snapshot=snapshot.model_copy(update={'source_height_m':float(source_height)})
    snapshot=snapshot.model_copy(update={'coordinate_system':coordinate})
    metadata=dict(name='同区域稳态结果',region_id=region.aggregate_id,region_version=region.version,
        source_records=[dict(source_type='m1_region_selection',record_id=region.aggregate_id,version=str(region.version),station_id=page.sources.stations(region)[0].station_id)])
    runs=window.trial_runs();task=runs.submit('m3','gaussian_briggs_v1.1',snapshot.model_dump(mode='json'),metadata=metadata)
    runs.execute(task);assert runs.read(task)[1]['status']=='succeeded'
    page.reload();page.mode.setCurrentIndex(page.mode.findData('steady_vce'));page.name.setText('稳态联动评价点验证')
    page.select_region();page.well.setCurrentIndex(1);page.editors['source_z_m'].setText('0');page.editors['r0'].setText('10')
    # V146: the user explicitly chooses an equivalent centre. Selecting a
    # station no longer silently overwrites VCE coordinates.
    page.editors['source_x_m'].setText(str(page.well.currentData().x_m))
    page.editors['source_y_m'].setText(str(page.well.currentData().y_m))
    page.steady.setCurrentIndex(page.steady.findData(task));return task

@pytest.mark.parametrize('key',ABSOLUTE_TEMPERATURES)
def test_absolute_temperature_one_boundary_conversion(key):
    native,trace=temperatures_to_native({key:20.})
    assert native[key]==293.15 and trace[key]['celsius']==20.
    assert temperatures_to_display(native)[key]==20.

def test_temperature_difference_is_not_absolute():
    native,trace=temperatures_to_native({'flame_ambient_delta_t_k':1700.})
    assert native['flame_ambient_delta_t_k']==1700.;assert trace['flame_ambient_delta_t_k']['kelvin_difference']==1700.

@pytest.mark.parametrize('value',[-273.15,-300.,math.nan,math.inf])
def test_invalid_celsius(value):
    with pytest.raises(ValueError,match='273.15'):temperatures_to_native({'ambient_temperature_k':value})

@pytest.mark.parametrize('model',['jet_fire','fireball','vce'])
def test_native_celsius_equivalence(model):
    old={'jet_fire':lambda:frozen.jet_input('vertical'),'fireball':frozen.fireball_input,'vce':frozen.direct_vce_input}[model]()
    values,trace=temperatures_to_native(temperatures_to_display(old.model_dump()))
    new=type(old).model_validate(values)
    assert new==old
    assert route_module4(model,new).payload==route_module4(model,old).payload

def test_sources_current_project_and_ground_source_height_is_explicit(ctx):
    w,_,_=ctx;p=w.fire_page;assert p.well.count()==2
    p.well.setCurrentIndex(1);well=p.well.currentData()
    assert float(p.editors['source_x_m'].text())==well.x_m
    assert float(p.editors['source_y_m'].text())==well.y_m
    assert p.editors['source_z_m'].text()=='0.0'
    assert p.editors['source_z_m'].isReadOnly()
    assert '地面场固定' in p.field_labels['source_z_m'].text()

def test_final_coordinates_trace_and_no_m1_write(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p);db=Path(w.session.document.m1_database);before=digest(db.read_bytes())
    p.editors['source_x_m'].setText('100');p.editors['source_y_m'].setText('200')
    body=p.prepare_body();assert body['inputs']['source_x_m']==100.
    assert body['metadata']['well_adoption']['manual_adjusted']
    assert '坐标已调整' in p.coordinate_note.text();assert digest(db.read_bytes())==before

def test_reselection_clears_adjustment_and_restores_fixed_ground_height(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p);p.editors['source_x_m'].setText('9');p.select_well()
    assert '坐标已调整' not in p.coordinate_note.text();assert p.editors['source_z_m'].text()=='0.0'

def test_missing_station_blocks_new_scene(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p);p.well.setCurrentIndex(0)
    with pytest.raises(ValueError,match='井站名称'):p.prepare_body()

def test_crs_well_conflict_fail_closed(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p);well=replace(p.well.currentData(),coordinate_version='999')
    with pytest.raises(ValueError,match='坐标系'):well_trace(well,p.region.currentData(),[0.,0.,0.],w.session.document.workspace_id)

def test_station_nonfinite_is_rejected(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p)
    with pytest.raises(ValueError,match='有限'):well_trace(p.well.currentData(),p.region.currentData(),[math.nan,0.,0.],w.session.document.workspace_id)

def test_save_reopen_revision_preserves_native_units(ctx):
    w,path,_=ctx;p=w.fire_page;fill(p);first=p.save_linked();assert first['revision']==1
    second=p.save_linked();assert second['revision']==1
    p.editors['mass_flow_rate_kg_s'].setText('2');third=p.save_linked();assert third['revision']==2
    other=WorkspaceSession();other.open(path);rows=FireSceneStore(other).items();assert len(rows)==2
    p.load_body(rows[-1][1]);assert float(p.editors['jet_temperature_k'].text())==25.
    assert p.prepare_body()['inputs']['mass_flow_rate_kg_s']==2.
    assert first['inputs']['mass_flow_rate_kg_s']==1.

def test_history_without_station_and_legacy_point_compatible(ctx):
    w,_,_=ctx;p=w.fire_page;native=fill(p).model_dump(mode='json');r=p.region.currentData()
    body=dict(scene_id=native['scenario_id'],model='jet_fire',inputs=native,options={'grid':{'points':[dict(point_id='P1',global_x_m=8.,global_y_m=9.,evaluation_height_m=0.)]}},
        metadata=dict(name='历史场景',region_id=r.aggregate_id,region_version=r.version))
    p.load_body(body);assert '历史手工坐标' in p.coordinate_note.text()
    assert p.editors['source_x_m'].text()=='100.0';assert p.points.item(0,0).text()=='历史评价点1'
    assert float(p.editors['ambient_temperature_k'].text())==25.

def test_unknown_historical_temperature_version_stops(ctx):
    w,_,_=ctx;p=w.fire_page;native=fill(p).model_dump(mode='json');native['input_schema_version']='unknown'
    with pytest.raises(ValueError,match='温标'):p.load_body(dict(model='jet_fire',inputs=native))

def test_mixed_points_stable_id_dedup_delete_and_no_write(ctx):
    w,_,a=ctx;p=w.fire_page;fill(p)
    manager=MonitorPointManager(w.session);record=manager.save(region_id=a.aggregate_id,region_version=a.version,name='地面监测点',x_m=108.,y_m=200.,height_m=0.)
    source=p.sources.points(p.region.currentData())[0];snap=monitor_snapshot(source,p.region.currentData(),w.session.document.workspace_id)
    db=Path(w.session.document.m1_database);before=digest(db.read_bytes())
    assert p.add_point(snap);assert not p.add_point(snap);assert p.points.rowCount()==2
    p.points.item(1,2).setText('110');assert p.points.item(1,1).text()=='基础数据（已调整）'
    body=p.prepare_body();assert len(body['metadata']['evaluation_points'])==2
    assert body['metadata']['evaluation_points'][1]['original_xyz_m'][0]==108.
    p.points.selectRow(1);p.delete_points();assert len(manager.list(a.aggregate_id,a.version))==1
    assert digest(db.read_bytes())==before

def test_monitor_multiselect_dialog_real_widgets(ctx,app,monkeypatch):
    w,_,a=ctx;p=w.fire_page;fill(p);manager=MonitorPointManager(w.session)
    for i in (1,2):manager.save(region_id=a.aggregate_id,region_version=a.version,name=f'点{i}',x_m=110.+i,y_m=200.,height_m=0.)
    def accept():
        dialog=QApplication.activeModalWidget();assert isinstance(dialog,QDialog)
        listing=dialog.findChild(QListWidget);listing.selectAll();dialog.accept()
    QTimer.singleShot(0,accept);p.choose_monitors();assert p.points.rowCount()==3
    assert all(p.points.item(i,1).text()=='基础数据' for i in (1,2))

def test_monitor_snapshot_never_silently_resyncs(ctx):
    w,_,a=ctx;p=w.fire_page;fill(p);manager=MonitorPointManager(w.session)
    record=manager.save(region_id=a.aggregate_id,region_version=a.version,name='点',x_m=110.,y_m=201.,height_m=0.)
    p.add_point(monitor_snapshot(p.sources.points(p.region.currentData())[0],p.region.currentData(),w.session.document.workspace_id))
    saved=p.save_linked()
    manager.save(region_id=a.aggregate_id,region_version=a.version,name='新版点',x_m=120.,y_m=210.,height_m=0.,point_id=record.point_id,version=record.version,expected_etag=record.etag)
    p.reload();p.load_body(saved);assert float(p.points.item(1,2).text())==110.
    assert p.points.item(1,0).text()=='点'

@pytest.mark.parametrize('conflict',['workspace_id','region_id','region_version','coordinate_id','coordinate_system'])
def test_monitor_binding_conflicts(ctx,conflict):
    w,_,_=ctx;p=w.fire_page;fill(p);region=p.region.currentData()
    source=SimpleNamespace(point_id='id',version=1,name='点',x_m=8.,y_m=9.,height_m=0.)
    row=monitor_snapshot(source,region,w.session.document.workspace_id);row[conflict]='wrong'
    with pytest.raises(ValueError,match='不匹配'):point_grid([row],region,w.session.document.workspace_id)

def test_no_points_and_nonground_points_fail(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p);p.points.setRowCount(0)
    with pytest.raises(ValueError,match='至少'):p.prepare_body()
    p.add_point()
    for c,v in zip((2,3,4),(8.,9.,1.5)):p.points.item(0,c).setText(str(v))
    with pytest.raises(ValueError,match='仅支持0 m'):p.prepare_body()

def test_manual_ground_point_height_is_fixed_zero_for_all_ground_effect_modes(ctx):
    w,_,_=ctx;p=w.fire_page
    for mode in ('jet_fire','fireball','vce','steady_vce'):
        p.mode.setCurrentIndex(p.mode.findData(mode));p.points.setRowCount(0);p.add_point()
        height=p.points.item(0,4)
        assert height.text()=='0.0'
        assert not bool(height.flags()&Qt.ItemFlag.ItemIsEditable)
        assert p.points.horizontalHeaderItem(4).text()=='地面评价高度（m）'
        assert '地面0 m' in p.evaluation_note.text()

def test_all_current_consequence_modes_expose_fixed_source_and_receptor_height(ctx):
    w,_,_=ctx;p=w.fire_page
    for mode in ('jet_fire','fireball'):
        p.mode.setCurrentIndex(p.mode.findData(mode));p.points.setRowCount(0);p.add_point()
        height=p.points.item(0,4)
        assert height.text()=='0.0' and not bool(height.flags()&Qt.ItemFlag.ItemIsEditable)
        assert p.points.horizontalHeaderItem(4).text()=='地面评价高度（m）'
        assert p.editors['source_z_m'].text()=='0.0' and p.editors['source_z_m'].isReadOnly()
    p.mode.setCurrentIndex(p.mode.findData('fireball'))
    assert 'H=D' in p.source_height_note.text()

@pytest.mark.parametrize('model',['jet_fire','fireball','vce'])
def test_frozen_scalar_model_source_height_is_trace_only(model):
    source={'jet_fire':lambda:frozen.jet_input('vertical'),'fireball':frozen.fireball_input,'vce':frozen.direct_vce_input}[model]()
    elevated=type(source).model_validate({**source.model_dump(mode='python'),'source_z_m':17.5})
    base=route_module4(model,source).payload.model_dump(mode='python')
    changed=route_module4(model,elevated).payload.model_dump(mode='python')
    assert base.pop('source_z_m')!=changed.pop('source_z_m')
    assert base==changed

@pytest.mark.parametrize('model',['jet_fire','fireball','vce'])
def test_old_elevated_source_is_preserved_for_draft_but_blocked_for_ground_field(ctx,model):
    w,_,_=ctx;p=w.fire_page;fill(p,model)
    body=p.prepare_body(for_calculation=False)
    body['inputs']['source_z_m']=4.5
    body['metadata']['well_adoption']['final_xyz_m'][2]=4.5
    p.load_body(body)
    assert p.editors['source_z_m'].text()=='4.5' and p.editors['source_z_m'].isReadOnly()
    assert '不适用于当前二维地面效应模式' in p.note.text()
    assert p.prepare_body(for_calculation=False)['inputs']['source_z_m']==4.5
    with pytest.raises(ValueError,match='仅支持0 m'):p.prepare_body()

def test_linked_vce_keeps_m3_effective_source_height_separate_from_explosion_height(ctx):
    w,_,_=ctx;p=w.fire_page;task=prepare_linked(p,w,source_height=2.0)
    p.points.setRowCount(0);p.add_point()
    for column,value in zip((2,3),(100.,200.)):p.points.item(0,column).setText(str(value))
    _,request=p.prepare_legacy_link()
    source_height=w.trial_runs().read(task)[0]['inputs']['source_height_m']
    assert source_height!=request['options']['explosion_source_z_m']
    assert request['options']['explosion_source_z_m']==0.0

@pytest.mark.parametrize(('height','supported'),[(0.,True),(1.5,False),(None,False),(True,False),(math.nan,False)])
def test_ground_monitor_status_is_explicit_and_never_coerces(height,supported):
    actual,reason=ground_monitor_status(height)
    assert actual is supported and reason

def test_monitor_picker_can_create_ground_points_from_elevated_planar_positions(ctx,app):
    w,_,a=ctx;p=w.fire_page;fill(p,'vce');p.points.setRowCount(0);manager=MonitorPointManager(w.session)
    zero=manager.save(region_id=a.aggregate_id,region_version=a.version,name='地面点',x_m=120.,y_m=200.,height_m=0.)
    elevated=manager.save(region_id=a.aggregate_id,region_version=a.version,name='高处点',x_m=121.,y_m=200.,height_m=1.5)
    elevated3=manager.save(region_id=a.aggregate_id,region_version=a.version,name='三米点',x_m=122.,y_m=201.,height_m=3.)
    db=Path(w.session.document.m1_database);before=digest(db.read_bytes())
    checked=[]
    def accept():
        dialog=QApplication.activeModalWidget();listing=dialog.findChild(QListWidget)
        items=[listing.item(i) for i in range(listing.count())]
        ground=next(item for item in items if item.data(Qt.ItemDataRole.UserRole).point_id==zero.point_id)
        high=next(item for item in items if item.data(Qt.ItemDataRole.UserRole).point_id==elevated.point_id)
        high3=next(item for item in items if item.data(Qt.ItemDataRole.UserRole).point_id==elevated3.point_id)
        assert bool(ground.flags()&Qt.ItemFlag.ItemIsSelectable)
        assert bool(high.flags()&Qt.ItemFlag.ItemIsSelectable)
        assert '可采用平面位置' in high.text() and '1.5 m' in high.text()
        high.setSelected(True);high3.setSelected(True);checked.append(True)
        next(button for button in dialog.findChildren(QPushButton) if button.text()=='采用平面位置建立地面评价点').click()
    QTimer.singleShot(0,accept);p.choose_monitors()
    assert checked and p.points.rowCount()==2
    assert [p.points.item(row,4).text() for row in range(2)]==['0.0','0.0']
    assert all('监测点平面位置' in p.points.item(row,1).text() for row in range(2))
    body=p.prepare_body(for_calculation=False);rows=body['metadata']['evaluation_points']
    assert [row['original_xyz_m'][2] for row in rows]==[1.5,3.0]
    assert all(row['final_xyz_m'][2]==0.0 and row['ground_position_adoption'] for row in rows)
    saved=p.save_linked();p.mode.setCurrentIndex(p.mode.findData('fireball'));p.load_body(saved)
    assert p.points.rowCount()==2 and all('监测点平面位置' in p.points.item(row,1).text() for row in range(2))
    assert digest(db.read_bytes())==before

def test_ground_position_monitor_duplicate_and_invalid_xy_are_explicit(ctx,app,monkeypatch):
    w,_,a=ctx;p=w.fire_page;fill(p,'vce');p.points.setRowCount(0);region=p.region.currentData()
    valid=SimpleNamespace(point_id='same',version=1,name='高处点',x_m=121.,y_m=200.,height_m=1.5)
    invalid=SimpleNamespace(point_id='invalid',version=1,name='坏坐标点',x_m=math.nan,y_m=200.,height_m=3.)
    monkeypatch.setattr(p.sources,'points',lambda _region:(valid,invalid))
    def choose_valid():
        dialog=QApplication.activeModalWidget();listing=dialog.findChild(QListWidget)
        good,bad=listing.item(0),listing.item(1)
        assert bool(good.flags()&Qt.ItemFlag.ItemIsSelectable)
        assert not bool(bad.flags()&Qt.ItemFlag.ItemIsSelectable) and '坐标无效' in bad.text()
        good.setSelected(True)
        next(button for button in dialog.findChildren(QPushButton) if button.text()=='采用平面位置建立地面评价点').click()
    QTimer.singleShot(0,choose_valid);p.choose_monitors();assert p.points.rowCount()==1
    QTimer.singleShot(0,choose_valid);p.choose_monitors()
    assert p.points.rowCount()==1 and '重复' in p.note.text()
    row=monitor_ground_position_snapshot(valid,region,w.session.document.workspace_id)
    assert row['original_xyz_m']==[121.,200.,1.5] and row['final_xyz_m']==[121.,200.,0.]

def test_legacy_nonground_point_is_preserved_in_draft_but_rejected_before_calculation(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p,'vce');p.points.item(0,4).setText('1.5')
    saved=p.save_linked();assert saved['metadata']['evaluation_points'][0]['final_xyz_m'][2]==1.5
    p.load_body(saved)
    assert p.points.item(0,4).text()=='1.5'
    assert not bool(p.points.item(0,4).flags()&Qt.ItemFlag.ItemIsEditable)
    assert '不适用于当前地面模式' in p.note.text()
    again=p.save_linked();assert again['revision']==saved['revision']
    with pytest.raises(ValueError,match='临时评价点1.*仅支持0 m'):p.prepare_body()

def test_linked_vce_ground_points_save_and_reopen_with_source_result_binding(ctx):
    w,_,_=ctx;p=w.fire_page;task=prepare_linked(p,w);p.add_point()
    p.points.item(0,2).setText('600');p.points.item(0,3).setText('250')
    saved=p.save_linked();assert saved['model']=='steady_vce'
    assert saved['metadata']['linked_task_id']==task
    assert saved['metadata']['evaluation_points'][0]['final_xyz_m']==[600.0,250.0,0.0]
    p.reset_linked();p.reload();p.load_body(saved)
    assert p.mode.currentData()=='steady_vce' and p.steady.currentData()==task
    assert p.points.item(0,4).text()=='0.0' and p.save_button.isEnabled()

def test_linked_vce_points_are_editable_and_empty_grid_blocks_before_task(ctx):
    w,_,_=ctx;p=w.fire_page;prepare_linked(p,w)
    assert p.points.isEnabled() and p.add_button.isEnabled() and p.monitor_button.isEnabled()
    before=len(w.trial_runs().list())
    with pytest.raises(ValueError,match='添加至少一个有效评价点'):p.run()
    assert len(w.trial_runs().list())==before
    assert p.start_button.isEnabled() and p.add_button.isEnabled() and p._active_task is None

def test_linked_vce_monitor_selection_works_while_idle(ctx,app):
    w,_,a=ctx;p=w.fire_page;prepare_linked(p,w)
    MonitorPointManager(w.session).save(region_id=a.aggregate_id,region_version=a.version,name='联动地面点',x_m=600.,y_m=250.,height_m=0.)
    def accept():
        dialog=QApplication.activeModalWidget();listing=dialog.findChild(QListWidget);listing.selectAll();dialog.accept()
    QTimer.singleShot(0,accept);p.choose_monitors()
    assert p.points.rowCount()==1 and p.points.item(0,1).text()=='基础数据'

def test_linked_vce_large_original_grid_is_screened_before_fine_budget(ctx):
    w,_,_=ctx;p=w.fire_page;prepare_linked(p,w,large=True);p.add_point()
    for c,v in zip((2,3,4),(600.,250.,0.)):p.points.item(0,c).setText(str(v))
    before=len(w.trial_runs().list())
    p.linked_cell_limit_edit.setText('10000')
    _,request=p.prepare_legacy_link()
    assert request['metadata']['linked_cell_count']>10000
    assert request['metadata']['linked_cell_limit']==10000
    assert len(w.trial_runs().list())==before and p.start_button.isEnabled()

def test_linked_vce_advanced_default_folded_and_count_is_read_only(ctx):
    w,_,_=ctx;p=w.fire_page;task=prepare_linked(p,w)
    request,_=w.trial_runs().read(task);expected=p.linked_grid_cell_count(request['inputs'])
    assert not p.link_advanced_toggle.isChecked() and p.link_advanced_panel.isHidden()
    assert p.linked_cell_limit_edit.text()==str(MAX_DESKTOP_VCE_LINK_CELLS)
    assert p.linked_cell_count_display.isReadOnly()
    assert p.linked_cell_count_display.text()==f'{expected:,}'

@pytest.mark.parametrize('value',[True,False,'','abc','1.5','0','-1'])
def test_linked_vce_limit_rejects_invalid_values(value):
    with pytest.raises(ValueError,match='有效正整数'):parse_vce_link_cell_limit(value)

def test_linked_vce_limit_persists_and_reopens(ctx):
    w,_,_=ctx;p=w.fire_page
    assert read_vce_link_cell_limit()==MAX_DESKTOP_VCE_LINK_CELLS
    p.linked_cell_limit_edit.setText('122000');assert p.save_vce_link_cell_limit()==122000
    assert read_vce_link_cell_limit()=='122000' or read_vce_link_cell_limit()==122000
    other=FirePage(w)
    assert other.linked_cell_limit_edit.text()=='122000'
    other.close();other.deleteLater()

def test_linked_vce_122000_gate_uses_visible_setting_not_old_constant(ctx,monkeypatch):
    from copy import deepcopy
    w,_,_=ctx;p=w.fire_page;task=prepare_linked(p,w);p.add_point()
    for c,v in zip((2,3,4),(600.,250.,0.)):p.points.item(0,c).setText(str(v))
    runs=w.trial_runs();original=runs.read
    def read_with_122000(task_id):
        request,state=original(task_id);request=deepcopy(request)
        if task_id==task:
            request['inputs'].update(domain_x_min_m=0.,domain_x_max_m=488.,grid_dx_m=1.,
                                     domain_y_min_m=0.,domain_y_max_m=250.,grid_dy_m=1.)
        return request,state
    monkeypatch.setattr(runs,'read',read_with_122000)
    p.update_linked_grid_count();assert p.linked_cell_count_display.text()=='122,000'
    p.linked_cell_limit_edit.setText('121999')
    _,prepared=p.prepare_legacy_link()
    assert prepared['metadata']['linked_cell_count']==122000
    assert prepared['metadata']['linked_cell_limit']==121999  # fine budget, not original-domain gate
    p.linked_cell_limit_edit.setText('122000')
    _,request=p.prepare_legacy_link()
    assert request['metadata']['linked_cell_count']==122000
    assert request['metadata']['linked_cell_limit']==122000
    assert read_vce_link_cell_limit()=='122000' or read_vce_link_cell_limit()==122000

def test_linked_vce_limit_is_fixed_in_submitted_task(ctx):
    w,_,_=ctx;p=w.fire_page;prepare_linked(p,w);p.add_point()
    for c,v in zip((2,3,4),(600.,250.,0.)):p.points.item(0,c).setText(str(v))
    p.linked_cell_limit_edit.setText('20000')
    _,prepared=p.prepare_legacy_link()
    p.linked_cell_limit_edit.setText('30000')
    assert prepared['metadata']['linked_cell_limit']==20000

def test_independent_vce_does_not_use_link_limit(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p,'vce');p.linked_cell_limit_edit.setText('')
    body=p.prepare_body()
    assert body['model']=='vce' and body['inputs']['vs_method']=='direct_input'

def test_linked_vce_fast_completion_cannot_leave_busy_ui(ctx,monkeypatch):
    w,_,_=ctx;p=w.fire_page;prepare_linked(p,w);p.add_point()
    for c,v in zip((2,3,4),(600.,250.,0.)):p.points.item(0,c).setText(str(v))
    def immediate(runs,task):
        worker=SimpleNamespace(task=task,runs=runs)
        result=runs.execute(task,progress_callback=lambda state:p.live_progress(worker,state))
        p.finish_task(worker,result)
    monkeypatch.setattr(w,'start_task',immediate)
    task=p.run();request,state=w.trial_runs().read(task)
    assert state['status']=='succeeded' and p._active_task is None
    assert p.start_button.isEnabled() and p.add_button.isEnabled() and p.progress.value()==100
    publication=loads((w.trial_runs().root/task/'publication.json').read_text(encoding='utf-8'))
    assert len(publication['dataset']['values'])==1
    assert publication['dataset']['values'][0]['value_status']=='valid'

def test_linked_vce_real_worker_terminates_and_reports_real_progress(ctx,app):
    w,_,_=ctx;p=w.fire_page;prepare_linked(p,w);p.add_point()
    for c,v in zip((2,3,4),(600.,250.,0.)):p.points.item(0,c).setText(str(v))
    task=p.run();worker=w.trial_workers[-1];events=[];worker.progress.connect(events.append)
    deadline=time.monotonic()+30
    while worker.isRunning() and time.monotonic()<deadline:app.processEvents();QTest.qWait(2)
    app.processEvents();assert not worker.isRunning()
    _,state=w.trial_runs().read(task);assert state['status']=='succeeded',state
    assert p._active_task is None and p.start_button.isEnabled() and p.add_button.isEnabled()
    assert p.progress.value()==100
    assert any(event.get('stage')=='正在筛选全高度候选区域' and
               (event.get('work_progress') or {}).get('total')==451 for event in events)
    assert any(event.get('stage')=='正在精算可燃区间与体积' and
               (event.get('work_progress') or {}).get('total')==8 for event in events)
    assert any((event.get('work_progress') or {}).get('percent')==78 for event in events)

def test_missing_manual_coordinates_error_is_named(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p);p.add_point()
    with pytest.raises(ValueError,match='临时评价点2'):p.prepare_body()

def test_elevated_source_and_horizontal_jet_d09_closed(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p);p.editors['source_z_m'].setText('1')
    with pytest.raises(ValueError,match='仅支持0 m'):p.prepare_body()
    p.editors['source_z_m'].setText('0');p.editors['jet_direction'].setCurrentIndex(2);p.editors['jet_azimuth_deg_clockwise_from_positive_y'].setText('90')
    with pytest.raises(ValueError,match='垂直'):p.prepare_body()

def test_vertical_jet_disables_and_discards_azimuth_while_horizontal_restores_it(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p)
    direction=p.editors['jet_direction'];azimuth=p.editors['jet_azimuth_deg_clockwise_from_positive_y']
    assert direction.currentData()=='vertical' and not azimuth.isEnabled()
    assert azimuth.text()=='' and '仅水平喷射适用' in azimuth.placeholderText()
    assert p.prepare_body()['inputs']['jet_azimuth_deg_clockwise_from_positive_y'] is None
    direction.setCurrentIndex(direction.findData('horizontal'))
    assert azimuth.isEnabled();azimuth.setText('135')
    direction.setCurrentIndex(direction.findData('vertical'))
    assert not azimuth.isEnabled() and azimuth.text()==''
    saved=p.save_linked();assert saved['inputs']['jet_azimuth_deg_clockwise_from_positive_y'] is None
    p.load_body(saved);assert not p.editors['jet_azimuth_deg_clockwise_from_positive_y'].isEnabled()
    assert p.editors['jet_azimuth_deg_clockwise_from_positive_y'].text()==''
    direction=p.editors['jet_direction'];direction.setCurrentIndex(direction.findData('horizontal'))
    assert p.editors['jet_azimuth_deg_clockwise_from_positive_y'].isEnabled()

def test_check_scene_reuses_validation_without_solve_or_save_and_is_invalidated(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p)
    runs_before=len(w.trial_runs().list());scenes_before=len(FireSceneStore(w.session).items())
    assert p.check_scene() is True and p._scene_check_passed
    assert p.note.text()=='场景检查通过。'
    assert len(w.trial_runs().list())==runs_before and len(FireSceneStore(w.session).items())==scenes_before
    p.editors['mass_flow_rate_kg_s'].setText('2')
    assert not p._scene_check_passed and '重新检查场景' in p.note.text()
    p.points.setRowCount(0)
    with pytest.raises(ValueError,match='至少'):p.check_scene()
    assert '场景检查未通过' in p.note.text() and len(w.trial_runs().list())==runs_before

def test_start_failure_cannot_leave_stale_scene_check_success(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p)
    assert p.check_scene() is True and '场景检查通过' in p.note.text()
    field=p.editors['max_calculation_distance_m'];field.blockSignals(True);field.setText('无效');field.blockSignals(False)
    with pytest.raises(ValueError):p.run()
    assert not p._scene_check_passed and '最大评价距离' in p.failure_detail.text()
    assert p.note.text()=='' and p.stage.text()=='计算未开始'

def test_linked_check_reports_grid_and_visible_limit_without_task(ctx):
    w,_,_=ctx;p=w.fire_page;prepare_linked(p,w);p.add_point()
    for c,v in zip((2,3,4),(600.,250.,0.)):p.points.item(0,c).setText(str(v))
    before=len(w.trial_runs().list());p.linked_cell_limit_edit.setText('20000')
    assert p.check_scene() is True
    assert '场景检查通过' in p.note.text()
    detail=[m.text for m in w.session.messages if '原域网格' in m.text and '精细积分上限' in m.text]
    assert len(detail)==1 and '原域网格' in detail[0] and '精细积分上限 20,000' in detail[0]
    assert len(w.trial_runs().list())==before

def test_cache_one_cycle_no_per_cell_database_read(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p);count=p.sources.loads
    for i in range(10):p.editors['source_x_m'].setText(str(100+i));p.points.item(0,2).setText(str(108+i));p.sources.ensure()
    assert p.sources.loads==count
    w.navigate(0);w.navigate(4);w.navigate(0);w.navigate(4);assert p.sources.loads==count

def test_changed_m1_refreshes_choices_without_overwriting_snapshot(ctx,monkeypatch):
    w,_,_=ctx;p=w.fire_page;fill(p);adopted=p.well.currentData()
    xy=[p.editors[k].text() for k in ('source_x_m','source_y_m','source_z_m')]
    changed=replace(adopted,name='资料更新后的井站',x_m=adopted.x_m+5)
    old_key=p.sources.key
    def refresh_sources():
        p.sources.key=(old_key,'changed')
        p.sources.wells[(p.region.currentData().aggregate_id,p.region.currentData().version)]=(changed,)
    monkeypatch.setattr(p.sources,'ensure',refresh_sources)
    p.reload()
    assert p.well.currentData()==adopted
    assert [p.editors[k].text() for k in ('source_x_m','source_y_m','source_z_m')]==xy
    assert any(p.well.itemData(i)==changed for i in range(p.well.count()))
    assert '基础资料已更新' in p.coordinate_note.text()

def test_project_switch_invalidates_sources_and_inputs(ctx,tmp_path):
    w,_,_=ctx;p=w.fire_page;fill(p);w.session.create('独立项目');w.session.save(tmp_path/'另一个项目.json');w.reset_context()
    assert not p.sources.regions and p.points.rowCount()==0 and all(p.well.itemData(i) is None for i in range(p.well.count()))
    assert p._active_task is None

def test_save_failure_retains_inputs_and_unregistered_revision(ctx,monkeypatch):
    w,_,_=ctx;p=w.fire_page;fill(p);previous=w.session.document
    monkeypatch.setattr(w.session,'save',lambda:(_ for _ in ()).throw(OSError('injected save failure')))
    with pytest.raises(OSError):p.save_linked()
    assert w.session.document==previous and p.editors['mass_flow_rate_kg_s'].text()=='1.0'

def test_tampered_saved_artifact_rejected(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p);p.save_linked();store=FireSceneStore(w.session);ref,_=store.items()[0]
    Path(ref.path).write_text('{}',encoding='utf-8')
    with pytest.raises(ValueError,match='内容已改变'):store.load(ref)

def test_existing_project_export_import_keeps_m4_snapshots(ctx,tmp_path):
    from leak_risk_desktop.project_transfer import export_project,import_project
    w,path,_=ctx;p=w.fire_page;fill(p);saved=p.save_linked()
    package=tmp_path/'火灾输入.wsrproject';export_project(path,package)
    migrated=import_project(package,tmp_path/'中文 空格迁移')
    session=WorkspaceSession();session.open(migrated)
    assert FireSceneStore(session).items()[0][1]==saved

def test_input_failure_restores_controls(ctx):
    w,_,_=ctx;p=w.fire_page;p.name.clear()
    with pytest.raises(ValueError):p.run()
    assert p.start_button.isEnabled() and p.save_button.isEnabled() and p._active_task is None
    assert '计算未开始' in p.stage.text()

@pytest.mark.parametrize('status',['succeeded','failed'])
def test_finish_restores_controls_and_refreshes_once(ctx,monkeypatch,status):
    w,_,_=ctx;p=w.fire_page;fill(p);p._active_task='task';p._set_running(True);calls=[]
    p._active_owner=(str(w.session.path),w.session.document.workspace_id)
    monkeypatch.setattr(p,'refresh_history',lambda _runs:calls.append(1))
    p.finish_task(SimpleNamespace(task='task',runs=w.trial_runs()),({},dict(status=status,message='定向失败')))
    assert calls==[1];assert p.start_button.isEnabled();assert p.progress.value()==(100 if status=='succeeded' else 0)

def test_finish_from_other_project_does_not_adopt_candidate(ctx,monkeypatch):
    w,_,_=ctx;p=w.fire_page;p._active_task='task';p._active_owner=('other-project','other-owner')
    monkeypatch.setattr(p,'apply_candidate',lambda *args:pytest.fail('cross-project candidate applied'))
    p.finish_task(SimpleNamespace(task='task',runs=w.trial_runs()),(dict(kind='cloud'),dict(status='succeeded')))
    assert p._active_task=='task'

def test_solver_busy_not_fake_percentage(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p);p._active_task='task';p._active_owner=(str(w.session.path),w.session.document.workspace_id)
    p.live_progress(SimpleNamespace(task='task'),dict(status='running',stage='正在执行计算'))
    assert p.progress.maximum()==0 and p.stage.text()=='正在执行计算'

def test_fire_form_scroll_does_not_move_when_progress_changes(ctx,app):
    w,_,_=ctx;p=w.fire_page;fill(p,'vce');w.show();w.navigate(4);w.resize(900,640);app.processEvents()
    assert w.stack.currentWidget() is p and p.progress_footer.isVisible()
    bar=p._form_scroll.verticalScrollBar();bar.setValue(max(1,bar.maximum()//2));app.processEvents();before=bar.value()
    footer_height=p.progress_footer.height();p._set_progress('正在执行计算：这是一段用于验证状态变化不会撑高页面或抢走滚动位置的较长阶段说明',37)
    app.processEvents()
    assert bar.value()==before and p.progress_footer.height()==footer_height
    assert p.progress.isVisible() and p.stage.isVisible() and p.progress.value()==37

def test_duplicate_start_is_rejected(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p);p._active_task='task'
    with pytest.raises(ValueError,match='仍在运行'):p.run()

@pytest.mark.parametrize('model',['jet_fire','fireball','vce'])
def test_real_worker_success_stages_trace_and_ui_responsive(ctx,app,model):
    w,path,_=ctx;p=w.fire_page;original=fill(p,model);events=[]
    task=p.run();worker=w.trial_workers[-1];worker.progress.connect(lambda state:events.append(state))
    assert not p.start_button.isEnabled();heartbeats=[];timer=QTimer();timer.timeout.connect(lambda:heartbeats.append(1));timer.start(1)
    deadline=time.monotonic()+30
    while worker.isRunning() and time.monotonic()<deadline:app.processEvents();QTest.qWait(2)
    app.processEvents();timer.stop();assert not worker.isRunning()
    request,state=w.trial_runs().read(task);assert state['status']=='succeeded',state
    assert p.progress.value()==100 and p.start_button.isEnabled() and heartbeats
    assert any(e.get('stage')=='正在执行计算' and not e.get('work_progress') for e in events)
    for event in events:
        if event.get('stage') in ('正在保存结果','正在核对结果完整性'):
            work=event['work_progress']
            assert work['percent']==min(99,int(100*work['completed']/work['total']))
    stages=state['stage_history']
    for stage in ('正在校验输入','正在准备基础资料及场景快照','正在确认计算任务','正在执行计算','正在校验计算结果','正在保存结果','正在核对结果完整性','已完成'):assert stage in stages
    trace=loads((w.trial_runs().root/task/'desktop_input_trace.json').read_text(encoding='utf-8'))
    assert trace['well_adoption']['final_xyz_m']==[request['inputs'][k] for k in ('source_x_m','source_y_m','source_z_m')]
    assert request['inputs']['ambient_temperature_k']==original.ambient_temperature_k if hasattr(original,'ambient_temperature_k') else True

@pytest.mark.parametrize('stage',['solve','save','result_validation'])
def test_backend_failure_stage_and_control_recovery(ctx,app,monkeypatch,stage):
    w,_,_=ctx;p=w.fire_page;fill(p);runs=w.trial_runs()
    if stage=='solve':monkeypatch.setattr(runs,'_compute',lambda *_:(_ for _ in ()).throw(ValueError('定向求解异常')))
    elif stage=='save':
        import leak_risk_desktop.trial_service as service
        original=service.put
        def fail(path,value):
            if Path(path).name=='result.json':raise OSError('injected write failure')
            return original(path,value)
        monkeypatch.setattr(service,'put',fail)
    else:monkeypatch.setattr(runs,'_compute',lambda *_:({},(),{}))
    task=p.run();worker=w.trial_workers[-1];deadline=time.monotonic()+30
    while worker.isRunning() and time.monotonic()<deadline:app.processEvents();QTest.qWait(2)
    app.processEvents();_,state=runs.read(task)
    assert state['status']=='failed';assert state['stage']=={'solve':'正在执行计算','save':'正在保存结果','result_validation':'正在校验计算结果'}[stage]
    assert p.start_button.isEnabled() and p.progress.value()==0
    assert (runs.root/task/'failure.json').is_file()

@pytest.mark.parametrize('mode',['jet_fire','fireball','vce'])
def test_visible_temperature_labels_and_narrow_actions(ctx,app,mode):
    w,_,_=ctx;p=FirePage(w);p.reload();fill(p,mode);p.resize(720,1000);p.show();app.processEvents()
    assert all('℃' in p.field_labels[k].text() for k in ABSOLUTE_TEMPERATURES if k in p.field_labels)
    assert p._action_columns==3 and not p.add_button.isHidden() and not p.monitor_button.isHidden()
    p.close();p.deleteLater();app.sendPostedEvents(None,QEvent.Type.DeferredDelete)

def test_duplicate_coordinates_preserved_but_frozen_grid_rejects(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p);p.add_point()
    for c in (2,3,4):p.points.item(1,c).setText(p.points.item(0,c).text())
    with pytest.raises(ValueError,match='不会自动合并'):p.prepare_body()
    assert p.points.rowCount()==2
