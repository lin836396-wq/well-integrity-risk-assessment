import pytest
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt

def click(h):
    point=h.pending[4]
    QTest.mouseClick(h.canvas,Qt.MouseButton.LeftButton,pos=point)
from test_v201_map_hover import case,app,show_vce,motion


def test_real_vce_dwell_retention_and_clear(case,app):
    w,framework,p,f=show_vce(case,app);h=p.map_hover
    f=p.field;x=float(f['x_m'][2]);y=float(f['y_m'][2])
    motion(p,x,y);assert '插值' not in h.popup.text() and '超压：' in h.popup.text()
    QTest.qWait(550);assert not h.records;click(h);assert len(h.records)==1
    saved=list(h.records)
    motion(p,x,y);click(h);assert h.records==saved
    motion(p,float(f['x_m'][3]),y);click(h);assert len(h.records)==2
    p.draw();p.canvas.draw();app.processEvents();assert len(h.records)==2 and len(h.artists)==4
    for a in h.artists[1::2]:assert a.xy in [(r[0],r[1]) for r in h.records]
    e=motion(p,x,y);e.step=1;p.zoom(e);p.canvas.draw();assert len(h.records)==2
    p.clear_readings.click();assert not h.records and h.popup.isHidden()
    motion(p,p._snapshot.source_x_m,p._snapshot.source_y_m);QTest.qWait(550);assert not h.records
    motion(p,x,y);click(h);assert h.records
    p.auto.setChecked(False);p.initial.setText('17');p.settings_changed();p.canvas.draw();assert not h.records


def test_motion_does_not_leave_trail(case,app):
    w,framework,p,f=show_vce(case,app);h=p.map_hover;f=p.field;y=float(f['y_m'][2])
    for x in f['x_m'][1:8]:
        motion(p,float(x),y);QTest.qWait(40)
    assert not h.records
    QTest.qWait(550);assert not h.records;click(h);assert len(h.records)==1
    h.stop();assert h.popup.isHidden() and len(h.records)==1
    assert h.display_text('天然气浓度：1.00 vol%（插值）\n硫化氢浓度：无有效数据')=='天然气浓度：1.00 vol%\n硫化氢浓度：无有效数据'

from test_v200_concentration_hover import window,legacy_window,move

def test_overview_dwell_theme_pan_and_quantity_switch(window,app):
    from leak_risk_desktop.visual_theme import apply_application_theme
    from types import SimpleNamespace
    p=window.results_framework.overview;window.show();app.processEvents();p.canvas.draw()
    g=p.static_result.layers['gas'];x,y=float(g.x_m[3,4]),float(g.y_m[3,4]);h=p.map_hover
    move(p,x,y);QTest.qWait(550);assert not h.records;click(h);assert len(h.records)==1 and '插值' not in h.records[0][2]
    saved=list(h.records);u,v=p.context.frame.local_to_display(x,y)
    p.map_press(SimpleNamespace(inaxes=p.ax,xdata=u,ydata=v,button=2))
    p.map_move(SimpleNamespace(inaxes=p.ax,xdata=u+5,ydata=v+5));p.map_release(SimpleNamespace());p.canvas.draw()
    assert h.records==saved
    for theme in ('dark','light'):
        apply_application_theme(theme);app.processEvents();p.canvas.draw();app.processEvents();assert h.records==saved
    p.opacity_layer.setCurrentIndex(p.opacity_layer.findData('overpressure'));assert not h.records and h.popup.isHidden()
    move(p,x,y);QTest.qWait(550);assert not h.records


def test_retained_boxes_stay_inside_map_at_edges(case,app):
    w,framework,p,f=show_vce(case,app);h=p.map_hover;p.canvas.draw()
    ax=p.canvas.figure.axes[0];xmin,xmax=ax.get_xlim();ymin,ymax=ax.get_ylim()
    h.records=[(xmin+.05*(xmax-xmin),ymax-.05*(ymax-ymin),'超压：12.34 kPa'),
               (xmax-.05*(xmax-xmin),ymax-.05*(ymax-ymin),'超压：56.78 kPa')]
    before=(ax.get_xlim(),ax.get_ylim());h.attach(ax);p.canvas.draw();app.processEvents()
    assert (ax.get_xlim(),ax.get_ylim())==before
    for a in h.artists[1::2]:
        b=a.get_bbox_patch().get_window_extent(p.canvas.get_renderer())
        assert b.x0>=ax.bbox.x0-1 and b.x1<=ax.bbox.x1+1
        assert b.y0>=ax.bbox.y0-1 and b.y1<=ax.bbox.y1+1


def test_click_delete_drag_and_tool_lock(case,app):
    from PySide6.QtCore import QPoint
    w,framework,p,f=show_vce(case,app);h=p.map_hover;f=p.field
    for i,j in ((2,2),(-3,2),(2,-3)):
        motion(p,float(f['x_m'][i]),float(f['y_m'][j]));click(h)
        p.canvas.draw();app.processEvents()
    assert len(h.records)==3
    motion(p,float(f['x_m'][2]),float(f['y_m'][2]));click(h);assert len(h.records)==3
    p.canvas.draw();app.processEvents();saved=list(h.records)
    a=h.artists[1];b=a.get_bbox_patch().get_window_extent(p.canvas.get_renderer());ratio=p.canvas.device_pixel_ratio
    point=QPoint(round(b.x0/ratio+10),round(p.canvas.height()-(b.y0+8)/ratio))
    QTest.mousePress(p.canvas,Qt.MouseButton.LeftButton,pos=point)
    QTest.mouseMove(p.canvas,point+QPoint(30,20));QTest.mouseRelease(p.canvas,Qt.MouseButton.LeftButton,pos=point+QPoint(30,20))
    assert h.records==saved and h.manual
    p.canvas.draw();b=h.artists[1].get_bbox_patch().get_window_extent(p.canvas.get_renderer())
    point=QPoint(round(b.x0/ratio+10),round(p.canvas.height()-(b.y1-8)/ratio))
    QTest.mouseClick(p.canvas,Qt.MouseButton.LeftButton,pos=point);assert len(h.records)==2
    h.allowed=lambda:False
    motion(p,float(f['x_m'][7]),float(f['y_m'][2]));point=h.pending[4]
    QTest.mouseClick(p.canvas,Qt.MouseButton.LeftButton,pos=point);assert len(h.records)==2
