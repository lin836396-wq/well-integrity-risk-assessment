import copy,math
import pytest
from PySide6.QtCore import Qt,QPoint,QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit,QPushButton,QMessageBox
from test_risk_v14_editor import app,ctx,base_ctx,click,generate
from leak_risk_desktop.m1_population import PopulationTargetManager
from modules.module1_basic_data.population_targets import LocalGeometry,LocalPoint
from modules.module5_risk.object_population import evaluate_plan


def populate(w,a):
    return PopulationTargetManager(w.session).save_population(region_id=a.aggregate_id,region_version=a.version,name='面积测试区域',
        geometry=LocalGeometry(shape='polygon',points=tuple(LocalPoint(x_m=x,y_m=y) for x,y in [(0,0),(100,0),(100,100),(0,100)])),maximum_people=150)

def position(m,x,y):
    px,py=m.ax.transData.transform(m.context.frame.local_to_display(x,y));d=m.canvas.devicePixelRatioF()
    return QPoint(round(px/d),round(m.canvas.height()-py/d))


def test_area_map_table_doubleclick_and_roundtrip(ctx,app,tmp_path,monkeypatch):
    w,path,a=ctx;populate(w,a);w.navigate(5);p=w.risk_page;generate(p,app);w.show();w.resize(1366,768);app.processEvents()
    names=[b.text() for b in p.findChildren(QPushButton)]
    assert '均匀分配到选中网格' not in names and '载入选格手动调整' not in names
    click(p,'按区域面积比例分配',app);assert len(p.population_plan.allocations[0].cells)==4
    assert all(v==37.5 for v in p.population_plan.allocations[0].cells.values())
    p.map.canvas.draw();point=position(p.map,25,25)
    QTest.mouseClick(p.map.canvas,Qt.MouseButton.LeftButton,pos=point);app.processEvents()
    assert p.allocation_table.item(p.allocation_table.currentRow(),0).text()=='cell:0:0'
    selected=p.allocation_table.currentItem();center=p.allocation_table.viewport().mapTo(p.grid_right.viewport(),p.allocation_table.visualItemRect(selected).center())
    assert p.grid_right.viewport().rect().contains(center)
    row=p._table_rows['cell:1:1'];rect=p.allocation_table.visualItemRect(p.allocation_table.item(row,0))
    QTest.mouseClick(p.allocation_table.viewport(),Qt.MouseButton.LeftButton,pos=rect.center());app.processEvents()
    assert p.map.selection=={'cell:1:1'}
    p.map.canvas.draw();QTest.mouseDClick(p.map.canvas,Qt.MouseButton.LeftButton,pos=position(p.map,25,25));app.processEvents()
    assert p._cell_popup is not None
    edit=p._cell_popup.findChild(QLineEdit,'PopulationCellEditor');edit.selectAll();QTest.keyClicks(edit,'40');QTest.keyClick(edit,Qt.Key.Key_Return);app.processEvents()
    assert p._allocation_draft['cell:0:0']==40 and p.map.population_counts['cell:0:0']==40
    click(p,'应用手动调整',app);assert '差额' in p.note.text();assert p.population_plan.allocations[0].cells['cell:0:0']==37.5
    p.allocation_table.item(p._table_rows['cell:0:1'],1).setText('35')
    assert p.map.population_counts['cell:0:1']==35
    click(p,'应用手动调整',app);assert math.fsum(p.population_plan.allocations[0].cells.values())==150
    # Esc is a true cancellation, no input or global population change.
    saved=copy.deepcopy(p.export_editor());p.map.canvas.draw()
    QTest.mouseDClick(p.map.canvas,Qt.MouseButton.LeftButton,pos=position(p.map,25,25));app.processEvents()
    edit=p._cell_popup.findChild(QLineEdit);edit.selectAll();QTest.keyClicks(edit,'999');QTest.keyClick(edit,Qt.Key.Key_Escape);app.processEvents()
    assert p.export_editor()==saved
    monkeypatch.setattr(QMessageBox,'question',lambda *a:QMessageBox.StandardButton.No)
    click(p,'按区域面积比例分配',app);assert p.population_plan.allocations[0].cells['cell:0:0']==40
    monkeypatch.setattr(QMessageBox,'question',lambda *a:QMessageBox.StandardButton.Yes)
    click(p,'按区域面积比例分配',app);assert p.population_plan.allocations[0].cells['cell:0:0']==37.5
    p.inventory.setChecked(True);click(p,'保存风险设置',app)
    from leak_risk_desktop.project_transfer import export_project,import_project
    from leak_risk_desktop.trial_window import TrialMainWindow
    from test_risk_v14_editor import sources
    state=copy.deepcopy(p.export_editor());pkg=export_project(path,tmp_path/'面积包.wsrproject',risk_editor_state=state)
    reopened=import_project(pkg,tmp_path/'重开');fresh=TrialMainWindow()
    try:
        fresh.open_project(str(reopened));fresh.navigate(5);app.processEvents()
        assert fresh.risk_page.export_editor()==state
        assert evaluate_plan(fresh.risk_page.config,fresh.risk_page.population_plan)[1]['complete']
    finally:
        fresh.risk_page.dirty=False;sources._close(fresh,app);fresh.deleteLater();app.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    p.dirty=False


def test_polygon_selection_visibility_stale_draft(ctx,app):
    w,_,a=ctx;populate(w,a);w.navigate(5);p=w.risk_page;generate(p,app);w.show();app.processEvents()
    click(p,'按区域面积比例分配',app)
    p.map_mode.setCurrentIndex(p.map_mode.findData('population'));p.map.canvas.draw()
    QTest.mouseClick(p.map.canvas,Qt.MouseButton.LeftButton,pos=position(p.map,25,25));app.processEvents()
    assert p.map.selected_population==p.population_objects.currentData()
    assert len(p.map.ax.patches)>0
    p.population_check.setChecked(False);assert not p.map.ax.patches
    p.population_check.setChecked(True)
    p.allocation_table.item(0,1).setText('38');old=copy.deepcopy(p.allocation_drafts)
    p.grid_fields['dx'].setText('25');click(p,'生成风险网格',app)
    assert p.allocation_drafts==old and '网格已更新' in p.pop_note.text()
    click(p,'应用手动调整',app);assert '草稿对应' in p.note.text()
    p.dirty=False


def test_population_region_and_grid_count_layers_are_independent(ctx,app,tmp_path):
    """The two population display switches must never drive each other."""
    w,_,a=ctx;populate(w,a);w.navigate(5);p=w.risk_page;generate(p,app)
    w.show();w.resize(1366,768);app.processEvents()
    click(p,'按区域面积比例分配',app)
    # The real map hides dense labels when zoomed out.  Zoom this 2x2 fixture
    # to the risk extent so label visibility, rather than density suppression,
    # is under test.
    x0,y0=p.map.context.frame.local_to_display(0,0);x1,y1=p.map.context.frame.local_to_display(100,100)
    p.map.ax.set_xlim(x0,x1);p.map.ax.set_ylim(y0,y1);p.map.canvas.draw()
    p.population_check.setChecked(True);p.population_counts_check.setChecked(True);app.processEvents()

    def visible_state():
        # Population regions are the only PathPatch objects in this fixture;
        # count labels have their own artist registry.
        from matplotlib.patches import PathPatch
        return (sum(isinstance(v,PathPatch) for v in p.map.ax.patches),
                len(p.map.population_labels))

    assert visible_state()[0]>0 and visible_state()[1]>0
    p.population_counts_check.setChecked(False);app.processEvents()
    assert p.population_check.isChecked() and visible_state()[0]>0 and visible_state()[1]==0
    p.population_counts_check.setChecked(True);p.population_check.setChecked(False);app.processEvents()
    assert p.population_counts_check.isChecked() and visible_state()[0]==0 and visible_state()[1]>0
    p.population_counts_check.setChecked(False);app.processEvents()
    assert visible_state()==(0,0) and p.grid_check.isChecked()

    # Redraws caused by zoom/object refresh must preserve the independent state.
    p.population_counts_check.setChecked(True);app.processEvents();before=len(p.map.population_labels)
    p.map.draw(True);p.show_population_object();app.processEvents()
    assert not p.population_check.isChecked() and p.population_counts_check.isChecked()
    assert len(p.map.population_labels)==before>0
    assert len({id(v) for v in p.map.population_labels})==before

    state=p.export_editor();prefs=state['regions'][p.key]['grid_display']
    assert prefs['show_population'] is False and prefs['show_population_counts'] is True
    p.population_check.setChecked(True);p.population_counts_check.setChecked(False)
    p.restore_population_plan(state['regions'][p.key]);app.processEvents()
    assert not p.population_check.isChecked() and p.population_counts_check.isChecked()
    assert visible_state()[0]==0 and visible_state()[1]>0

    # Project-package round-trip restores both booleans without coupling them.
    from leak_risk_desktop.project_transfer import export_project,import_project
    from leak_risk_desktop.trial_window import TrialMainWindow
    from test_risk_v14_editor import sources
    _,project_path,_=ctx
    p.save()
    package=export_project(project_path,tmp_path/'图层状态.wsrproject',risk_editor_state=p.export_editor())
    reopened=import_project(package,tmp_path/'重开')
    fresh=TrialMainWindow()
    try:
        fresh.open_project(str(reopened));fresh.navigate(5);app.processEvents()
        restored=fresh.risk_page
        assert not restored.population_check.isChecked()
        assert restored.population_counts_check.isChecked()
        assert not restored.map.show_population and restored.map.show_population_counts
    finally:
        fresh.risk_page.dirty=False;sources._close(fresh,app);fresh.deleteLater()
        app.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    p.dirty=False


def test_no_default_risk_plot_toolbar(ctx,app):
    from matplotlib.backends.backend_qtagg import NavigationToolbar2QT
    w,_,_=ctx;w.navigate(6);w.results_framework.tabs.setCurrentIndex(3);app.processEvents()
    p=w.results_framework.risk_results_page
    assert not p.findChildren(NavigationToolbar2QT)
    assert any('导出' in b.text() for b in p.findChildren(QPushButton))


def test_legacy_equal_allocation_backed_up_not_silently_converted(ctx,app):
    import json
    from modules.module5_risk.object_population import PopulationObject,ObjectAllocation,PopulationPlan
    from leak_risk_desktop.risk_workspace import save_editor,SUFFIX
    w,path,a=ctx;populate(w,a);w.navigate(5);p=w.risk_page;generate(p,app)
    obj=p.selected_population_object();old=obj.model_dump();old.pop('polygons')
    old=PopulationObject.model_validate(old)
    allocation=ObjectAllocation(source=old,grid_sha256=p.config.sha256(),method='uniform',cells={'cell:0:0':150})
    legacy=PopulationPlan(policy='object_cells_v1',objects=(old,),allocations=(allocation,),inventory_confirmed=True)
    state=copy.deepcopy(p.export_editor());state['regions'][p.key]['population_plan']=legacy.model_dump(mode='json');save_editor(w.session,state)
    file=path.with_suffix(SUFFIX);before=file.read_bytes()
    p.restore_population_plan(state['regions'][p.key]);assert '旧分配' in p.batch_population_note.text()
    assert not evaluate_plan(p.config,p.population_plan)[1]['complete']
    p.save();backups=list(file.parent.glob(file.name+'.before-branches-*.bak'))
    assert backups and any(f.read_bytes()==before for f in backups)
    assert not p.population_plan.allocations
    assert p.base_sync_history[-1]['changes'][0]['previous_allocation']==allocation.model_dump(mode='json')
    assert json.loads(file.read_text(encoding='utf-8'))['regions'][p.key]['population_plan']['policy']=='object_area_v2'


def test_manual_draft_roundtrip_and_partial_target(ctx,app,tmp_path):
    from leak_risk_desktop.risk_workspace import save_editor,load_editor
    w,_,a=ctx;populate(w,a);w.navigate(5);p=w.risk_page;generate(p,app)
    p.grid_fields['xmax'].setText('60');click(p,'生成风险网格',app);click(p,'按区域面积比例分配',app)
    a=p.population_plan.allocations[0];assert a.target_people==90 and a.outside_people==60
    p.allocation_table.item(0,1).setText('0.123456789');expected=copy.deepcopy(p.export_editor());p.save()
    p.restore_population_plan(load_editor(w.session)['regions'][p.key]);assert p.export_editor()==expected
    assert p._allocation_draft['cell:0:0']==.123456789 and '差额' in p.allocation_total.text()
    click(p,'应用手动调整',app);assert '范围内目标' in p.note.text()
    assert p.population_plan.allocations[0]==a
    p.dirty=False
