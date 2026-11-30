"""V139: editor -> real package -> fresh window, and failure atomicity."""
import copy
import math
from pathlib import Path
from types import SimpleNamespace
import pytest
from PySide6.QtCore import Qt,QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog,QMessageBox
from test_fire_linked_controls import app,ctx,fill,prepare_linked,sources
from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.fire_adapter import FireSceneStore
from leak_risk_desktop import project_transfer as transfer
from leak_risk_desktop.workspace import digest
from leak_risk_desktop.tno_diagnostics import point_notice,axis_intervals,failure_notice
from modules.module4_fire_explosion.tno import load_formal_tno_dataset,dpbar_from_rbar
from modules.module4_fire_explosion.errors import Module4CalculationError

def mouse(button,app):
    QTest.mouseClick(button,Qt.MouseButton.LeftButton);app.processEvents()

def same_models(page,expected):
    for mode,value in expected['models'].items():
        page.mode.setCurrentIndex(page.mode.findData(mode))
        actual=page.capture_editor()
        # Display labels may acquire an explicit historical-source suffix.
        actual.pop('linked_task_label');value=copy.deepcopy(value);value.pop('linked_task_label')
        assert actual==value

def test_unsaved_models_and_saved_scenes_package_roundtrip(ctx,tmp_path,app,monkeypatch):
    w,path,_=ctx;p=w.fire_page
    snapshots=[]
    for i,mode in enumerate(('jet_fire','fireball','vce')):
        fill(p,mode);p.name.setText('已保存-'+mode);snapshots.append(p.save_linked())
        p.name.setText('未保存-'+mode)
        p.editors['source_x_m'].setText(str(121.25+i))
        p.points.item(0,0).setText('评价点-'+mode)
        p.points.item(0,2).setText(str(222.5+i))
        if mode=='jet_fire':p.editors['heat_of_combustion_kj_kg'].setText('1e-')  # unfinished text is a draft, never a computed value
    prepare_linked(p,w)
    snapshots.append(p.save_linked())
    task=p.steady.currentData();p.steady.setCurrentIndex(-1);p.reload()
    assert p.steady.currentData() is None  # refresh must not adopt a different source
    p.steady.setCurrentIndex(p.steady.findData(task))
    p.name.setText('未保存-扩散联动');p.editors['r0'].setText('9')
    p.linked_cell_limit_edit.setText('210000');p.add_point()
    p.points.item(0,0).setText('联动评价点');p.points.item(0,2).setText('34.50')
    expected=copy.deepcopy(p.export_editor());same_models(p,expected)
    def immutable_files():
        return {str(f.relative_to(path.parent)):digest(f.read_bytes()) for suffix in ('.scenarios','.internal_runs')
                for f in path.with_suffix(suffix).rglob('*') if f.is_file()}
    historical=immutable_files()
    package=tmp_path/'完整项目.wsrproject'
    # Production export slot, including its dialog and current UI synchronization.
    w.form_dirty=False;w.scenarios.dirty=False;w.session.save()
    monkeypatch.setattr(QFileDialog,'getSaveFileName',lambda *a,**k:(str(package),''))
    notices=[];monkeypatch.setattr(QMessageBox,'information',lambda *a:notices.append(a[1]))
    monkeypatch.setattr(QMessageBox,'warning',lambda *a:pytest.fail(str(a)))
    w.export_project_package();assert package.exists() and notices==['导出完成']
    imported=transfer.import_project(package,tmp_path/'中文 空格 新位置')
    fresh=TrialMainWindow()
    try:
        fresh.open_project(str(imported));fresh.navigate(4);app.processEvents()
        same_models(fresh.fire_page,expected)
        fresh.fire_page.reload();same_models(fresh.fire_page,expected)
        assert [b for _,b in FireSceneStore(fresh.session).items()]==snapshots
        again=transfer.export_project(imported,tmp_path/'再次导出.wsrproject',editor_state=fresh.fire_page.export_editor())
        second=transfer.import_project(again,tmp_path/'再次导入')
        fresh.open_project(str(second));same_models(fresh.fire_page,expected)
        fresh.session.create('无关项目');fresh.session.save(tmp_path/'无关.json');fresh.reset_context()
        assert fresh.fire_page.points.rowCount()==0
        assert fresh.fire_page.name.text() not in [v['name'] for v in expected['models'].values()]
    finally:
        sources._close(fresh,app);fresh.deleteLater();app.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    assert historical==immutable_files()

@pytest.mark.parametrize('failure',['write','check','replace'])
def test_overwrite_failure_preserves_readable_original(ctx,tmp_path,monkeypatch,failure):
    w,path,_=ctx;fill(w.fire_page);w.fire_page.save_linked()
    package=transfer.export_project(path,tmp_path/'原包.wsrproject');before=package.read_bytes()
    def fail(*a,**k):raise OSError('定向注入：写入或文件占用失败')
    def fail_check(*a,**k):raise ValueError('定向注入：包内文件哈希不一致')
    with monkeypatch.context() as m:
        if failure=='write':m.setattr(transfer.ZipFile,'writestr',fail)
        elif failure=='check':m.setattr(transfer,'check_archive',fail_check)
        else:m.setattr(transfer.os,'replace',fail)
        with pytest.raises((OSError,ValueError),match='原包保留'):
            transfer.export_project(path,package,overwrite=True,editor_state=w.fire_page.export_editor())
    assert package.read_bytes()==before
    assert not list(tmp_path.glob('*.tmp'))
    reopened=transfer.import_project(package,tmp_path/'原包仍可导入')
    assert reopened.exists()

def test_overwrite_cancel_and_confirm_ui(ctx,tmp_path,monkeypatch):
    w,path,_=ctx;p=w.fire_page;fill(p);p.save_linked()
    package=transfer.export_project(path,tmp_path/'确认覆盖.wsrproject');before=package.read_bytes()
    w.form_dirty=False;w.scenarios.dirty=False
    monkeypatch.setattr(QFileDialog,'getSaveFileName',lambda *a,**k:(str(package),''))
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.StandardButton.No)
    monkeypatch.setattr(QMessageBox,'information',lambda *a,**k:None)
    monkeypatch.setattr(QMessageBox,'warning',lambda *a,**k:pytest.fail(str(a)))
    p.name.setText('当前未保存草稿');w.export_project_package();assert package.read_bytes()==before
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.StandardButton.Yes)
    w.export_project_package();assert package.read_bytes()!=before
    transfer.check_archive(package)

def test_windows_open_file_prevents_replace_without_losing_archive(ctx,tmp_path):
    import os
    if os.name!='nt':pytest.skip('Windows share-delete behavior')
    w,path,_=ctx
    package=transfer.export_project(path,tmp_path/'被占用.wsrproject');before=digest(package.read_bytes())
    with package.open('rb'):
        with pytest.raises(OSError,match='原包保留'):
            transfer.export_project(path,package,overwrite=True,editor_state=w.fire_page.export_editor())
    assert digest(package.read_bytes())==before
    transfer.import_project(package,tmp_path/'占用解除后导入')
    assert not list(tmp_path.glob('*.tmp'))

def test_error_dismiss_revalidate_switch_and_repeat(ctx,app):
    w,_,_=ctx;p=w.fire_page;fill(p);w.show();app.processEvents()
    p.editors['heat_of_combustion_kj_kg'].clear()
    w.safe(p.check_scene);app.processEvents()
    assert '燃烧热' in w.message.text() and not w.message.isHidden()
    count=len(w.session.messages);w.safe(p.check_scene);assert len(w.session.messages)==count
    mouse(w.dismiss_message,app);w.refresh();assert w.message.isHidden()
    w.safe(p.check_scene);assert not w.message.isHidden()  # dismissal never validates
    p.editors['heat_of_combustion_kj_kg'].setText('50000');w.safe(p.check_scene);w.refresh()
    assert w.message.isHidden()
    w.report(ValueError('当前模型缺项'))
    for mode in ('fireball','vce','jet_fire'):
        p.mode.setCurrentIndex(p.mode.findData(mode));w.refresh();assert w.message.isHidden()

def test_old_package_recovers_only_saved_inputs(ctx,tmp_path,app):
    w,path,_=ctx;p=w.fire_page;fill(p);p.name.setText('旧包已保存');p.save_linked()
    package=transfer.export_project(path,tmp_path/'旧包.wsrproject')
    migrated=transfer.import_project(package,tmp_path/'旧包导入')
    w.open_project(str(migrated));w.navigate(4);app.processEvents()
    assert p.name.text()=='旧包已保存'
    assert '旧包未记录' in p.note.text()

def test_tno_points_match_formal_boundaries_and_geometry():
    dataset=load_formal_tno_dataset();r0=10;curve=dataset.curves[r0-1];lo,hi=curve.points[0].rbar,curve.points[-1].rbar
    for title,radius,valid in [('内界',lo,True),('外界',hi,True),('有效',(lo+hi)/2,True),
                               ('内侧',math.nextafter(lo,0),False),('外侧',math.nextafter(hi,math.inf),False)]:
        rows=[dict(name=title,final_xyz_m=[radius,0.,0.])]
        notice=point_notice(dict(r0=r0,source_x_m=0.,source_y_m=0.),rows,1.)
        if valid:assert notice=='';assert dpbar_from_rbar(dataset,r0,radius)>0
        else:
            with pytest.raises(Module4CalculationError):dpbar_from_rbar(dataset,r0,radius)
            assert title in notice and '外包矩形' in notice and '固定 Y=' in notice and '允许' in notice
    assert axis_intervals(10,0,2,5)==[(5,8),(12,15)]
    assert axis_intervals(10,6,2,5)==[]
    assert axis_intervals(10,5,2,5)==[(10,10)]
    notice=point_notice(dict(r0=r0,source_x_m=3.,source_y_m=4.),
        [dict(name='过近点',final_xyz_m=[3.,4.,0.]),dict(name='过远点',final_xyz_m=[100000.,4.,0.])],10.)
    assert '过近点' in notice and '过远点' in notice and 'X=3 m，Y=4 m' in notice

def test_tno_threshold_failure_not_misreported_as_coordinate_error():
    notice=failure_notice(SimpleNamespace(code='tno_query_out_of_range',field='dpbar'),
        dict(kind='m4',model='vce',inputs=dict(r0=1,ambient_pressure_pa_a=101325.)))
    assert '阈值' in notice and '移动评价点不能解决' in notice and 'kPa' in notice

@pytest.mark.parametrize('width',[1366,1920])
def test_ground_height_header_fits(ctx,app,width):
    w,_,_=ctx;w.resize(width,768 if width==1366 else 1080);w.show();app.processEvents()
    table=w.fire_page.points;header=table.horizontalHeader();text=table.horizontalHeaderItem(4).text()
    assert '地面评价高度' in text
    assert header.sectionSize(4)>=header.fontMetrics().horizontalAdvance(text)+8
