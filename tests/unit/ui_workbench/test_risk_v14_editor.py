"""UI signal + project/package checks, distinct from native desktop acceptance."""
import copy
import pytest
from PySide6.QtCore import Qt,QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton,QMessageBox
from test_fire_linked_controls import app,ctx as base_ctx,sources
from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.project_transfer import export_project,import_project
from leak_risk_desktop.risk_workspace import load_editor

@pytest.fixture
def ctx(base_ctx):
    try:
        yield base_ctx
    finally:
        # Fixture teardown must not enter a user confirmation after an assertion.
        base_ctx[0].risk_page.dirty=False


def click(p,text,app):
    matches=[b for b in p.findChildren(QPushButton) if b.text()==text
             and not (hasattr(p,'saved_overlay') and p.saved_overlay.isAncestorOf(b))];assert len(matches)==1
    QTest.mouseClick(matches[0],Qt.MouseButton.LeftButton);app.processEvents()


def generate(p,app):
    p.tabs.setCurrentIndex(2);click(p,'以区域范围初始化',app)
    for k,v in dict(xmin=0,xmax=100,ymin=0,ymax=100,dx=50,dy=50).items():p.grid_fields[k].setText(str(v))
    click(p,'生成风险网格',app);assert p.config.count==4


def test_editor_population_regrid_save_and_package(ctx,tmp_path,app):
    w,path,a=ctx
    from leak_risk_desktop.m1_population import PopulationTargetManager
    from modules.module1_basic_data.population_targets import LocalGeometry,LocalPoint
    PopulationTargetManager(w.session).save_population(region_id=a.aggregate_id,region_version=a.version,name='50人测试对象',
        geometry=LocalGeometry(shape='rectangle',points=tuple(LocalPoint(x_m=x,y_m=y) for x,y in [(10,10),(20,10),(20,20),(10,20)])),maximum_people=50)
    w.navigate(5);p=w.risk_page;generate(p,app)
    click(p,'按区域面积比例分配',app)
    import math
    assert math.fsum(p.population_plan.allocations[0].cells.values())==50
    old=p.config
    p.grid_fields['dx'].setText('25');click(p,'生成风险网格',app)
    assert p.config.revision==old.revision+1 and p.config.count==8
    assert '网格已更新' in p.pop_note.text()
    click(p,'保存风险设置',app);assert not p.dirty
    expected=copy.deepcopy(p.export_editor());assert load_editor(w.session)==expected
    # Unsaved edit is explicitly included in export, but not treated as confirmed geometry.
    p.grid_fields['dx'].setText('1e-');state=copy.deepcopy(p.export_editor())
    package=export_project(path,tmp_path/'风险包.wsrproject',risk_editor_state=state)
    imported=import_project(package,tmp_path/'中文 空格 重开')
    fresh=TrialMainWindow()
    try:
        fresh.open_project(str(imported));fresh.navigate(5);app.processEvents();other=fresh.risk_page
        assert other.grid_fields['dx'].text()=='1e-'
        assert other.config==p.config and other.population_plan==p.population_plan
        assert other.export_editor()==state
        fresh.session.create('另一项目');fresh.session.save(tmp_path/'other.json');fresh.reset_context()
        assert fresh.risk_page.config is None and not fresh.risk_page.population
    finally:
        fresh.risk_page.dirty=False;sources._close(fresh,app);fresh.deleteLater();app.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    p.dirty=False


def test_risk_draft_guard_does_not_clear_on_failed_save(ctx,app,monkeypatch):
    w,_,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app)
    monkeypatch.setattr(QMessageBox,'question',lambda *a:QMessageBox.StandardButton.Cancel)
    assert not w.guard_risk_project();assert p.dirty and p.config.count==4
    monkeypatch.setattr(QMessageBox,'question',lambda *a:QMessageBox.StandardButton.Save)
    import leak_risk_desktop.risk_page as module
    original=module.save_editor
    def fail(*args,**kwargs):raise OSError('test write failure')
    monkeypatch.setattr(module,'save_editor',fail)
    assert not w.guard_risk_project();assert p.dirty and p.config.count==4
    monkeypatch.setattr(module,'save_editor',original)
    assert w.guard_risk_project();assert not p.dirty


def test_map_grid_selection_actual_transform(ctx,app):
    w,_,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app);w.resize(1366,768);w.show();app.processEvents();p.map.canvas.draw()
    from matplotlib.backend_bases import MouseEvent
    u,v=p.context.frame.local_to_display(25,25);x,y=p.map.ax.transData.transform((u,v))
    event=MouseEvent('button_press_event',p.map.canvas,x,y,button=1);p.map.press(event)
    assert p.map.selected=='cell:0:0' and 'cell:0:0' in p.cell.text()
    p.dirty=False


def test_all_zero_map_has_no_invented_negative_colourbar(ctx,app):
    w,_,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app)
    p.map.set_data(p.context,p.config,{pid:0. for pid,*_ in p.config.cells()});p.map.canvas.draw()
    assert len(p.map.fig.axes)==1
    assert any('IR = 0' in t.get_text() for t in p.map.ax.texts)
    p.map.set_data(p.context,p.config,{pid:1e-6 for pid,*_ in p.config.cells()});p.map.canvas.draw()
    assert len(p.map.fig.axes)==2
    assert p.map.fig.axes[1].get_ylim()[0]>0


def test_invalid_grid_text_names_chinese_field(ctx,app):
    w,_,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app)
    p.grid_fields['dx'].setText('1e-');click(p,'生成风险网格',app)
    assert 'X网格尺寸' in p.note.text() and '有限数值' in p.note.text()
    assert p.config.count==4


def test_preparation_callbacks_submit_on_gui_thread_and_isolate_owner(ctx,app,monkeypatch):
    from PySide6.QtCore import QThread,Signal
    from types import SimpleNamespace
    import leak_risk_desktop.risk_preparation as module
    import time
    w,_,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app)
    class Preparation(QThread):
        progress=Signal(str,int);ready=Signal(object,object);failed=Signal(str)
        def __init__(self,args):super().__init__()
        def run(self):
            self.progress.emit('已核对',80)
            self.ready.emit(SimpleNamespace(population_plan=None),[])
    monkeypatch.setattr(module,'RiskPreparation',Preparation)
    monkeypatch.setattr(p,'request_arguments',lambda:())
    submitted=[]
    monkeypatch.setattr(p,'submit_request',lambda q:submitted.append(QThread.currentThread()))
    def settle():
        deadline=time.monotonic()+5
        while p._prepare_jobs and time.monotonic()<deadline:QTest.qWait(10)
        assert not p._prepare_jobs
    p.prepare(True);settle()
    assert submitted==[app.thread()] and p._prepare is None
    p.prepare(True);p.cancel();settle()
    assert len(submitted)==1 and p.progress.format()=='已取消'
    p.prepare(True);p._prepare=None;p.key='another-region';settle()
    assert len(submitted)==1


def test_map_multiselect_box_after_zoom_pan(ctx,app):
    from matplotlib.backend_bases import MouseEvent
    w,_,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app);w.show();app.processEvents();m=p.map;m.canvas.draw()
    def event(name,x,y,button=1):
        u,v=p.context.frame.local_to_display(x,y);a,b=m.ax.transData.transform((u,v))
        return MouseEvent(name,m.canvas,a,b,button=button)
    m.zoom(event('scroll_event',50,50,'up'));m.canvas.draw()
    m.press(event('button_press_event',40,40,2));m.move(event('motion_notify_event',45,45,2));m.release(event('button_release_event',45,45,2));m.canvas.draw()
    m.mode='multi';m.press(event('button_press_event',25,25));m.press(event('button_press_event',75,25))
    assert m.selection=={'cell:0:0','cell:0:1'}
    m.press(event('button_press_event',75,25));assert m.selection=={'cell:0:0'}
    m.mode='box';m.press(event('button_press_event',10,10));m.release(event('button_release_event',90,40))
    assert m.selection=={'cell:0:0','cell:0:1'}
    m.clear_selection();assert not m.selection and m.selected is None


def test_ir_uses_raw_positive_values_masks_unknown_and_has_bounded_contours(ctx,app):
    import numpy as np
    from matplotlib.collections import QuadMesh
    from matplotlib.contour import QuadContourSet
    w,_,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app)
    p.grid_fields['dx'].setText('25');p.grid_fields['dy'].setText('25');click(p,'生成风险网格',app)
    values={pid:(i+1)*1e-7 for i,(pid,*_) in enumerate(p.config.cells())};values['cell:1:1']=None;values['cell:0:0']=0.
    original=dict(values);p.map.smooth_risk=False;p.map.set_data(p.context,p.config,values);p.map.canvas.draw()
    mesh=next(c for c in p.map.ax.collections if isinstance(c,QuadMesh));array=mesh.get_array()
    assert np.ma.getmaskarray(array).sum()==2 and values==original
    assert mesh.cmap(1.)[0]>mesh.cmap(1.)[1]  # high = red, low = yellow
    assert mesh.cmap(0.)[0]>.8 and mesh.cmap(0.)[1]>.7
    contours=[c for c in p.map.ax.collections if isinstance(c,QuadContourSet)]
    assert contours and all(0<v<max(v for v in values.values() if v is not None) for c in contours for v in c.levels)
    p.map.opacity=.3;p.map.draw();assert values==original


def test_ir_smoothing_uses_one_bounded_field_for_cloud_and_contours(ctx,app):
    import numpy as np
    from matplotlib.collections import QuadMesh
    from matplotlib.contour import QuadContourSet
    w,_,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app)
    p.grid_fields['dx'].setText('25');p.grid_fields['dy'].setText('25');click(p,'生成风险网格',app)
    values={pid:10.**(-12+row+column) for pid,row,column,*_ in
            ((pid,int(pid.split(':')[1]),int(pid.split(':')[2]),*rest)
             for pid,*rest in p.config.cells())}
    original=dict(values);p.map.smooth_risk=True;p.map.set_data(p.context,p.config,values);p.map.canvas.draw()
    # The filled contours use the numeric display field; ax.images holds M1's raster.
    cloud_values=p.map.display_field.values
    contours=[c for c in p.map.ax.collections if isinstance(c,QuadContourSet)]
    assert p.map.display_method=='convex_kernel' and contours
    contour=p.map.contour_set
    expected=np.array([p.map.risk_cmap(p.map.risk_norm(level)) for level in contour.levels])
    assert np.allclose(contour.get_edgecolors()[:,:3],expected[:,:3])
    assert np.allclose(contour.get_edgecolors()[:,3],.98)
    assert min(contour.get_linewidths())>=1.3 and contour.get_path_effects()
    badges=[text for text in p.map.ax.texts if r'\times10^' in text.get_text()]
    assert badges and all(text.get_bbox_patch() is not None for text in badges)
    assert cloud_values.size>len(values)
    assert min(cloud_values.compressed())>=0
    assert max(cloud_values.compressed())<=max(values.values())
    assert any('计算基于原始风险网格' in text.get_text() for text in p.map.ax.texts)
    assert values==original
    from leak_risk_desktop.visual_theme import apply_application_theme,style_matplotlib_figure
    from copy import deepcopy
    try:
        apply_application_theme('dark');p.map.draw()
        note=next(t for t in p.map.ax.texts if '计算基于原始风险网格' in t.get_text())
        assert note.get_color()=='#1f2937'  # white-backed map annotation must not turn white
        exported=deepcopy(p.map.fig);style_matplotlib_figure(exported,'light')
        note=next(t for t in exported.axes[0].texts if '计算基于原始风险网格' in t.get_text())
        assert note.get_color()=='#1f2937'
    finally:
        apply_application_theme('light')
