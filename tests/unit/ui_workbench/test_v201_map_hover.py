"""Saved-field adapters and real registered map motion paths; no hover solver."""
import copy
import time
from types import SimpleNamespace
import numpy as np
import pytest
from matplotlib.backend_bases import MouseEvent
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication
from leak_risk_desktop.vce_hover import VceQuery
from leak_risk_desktop.concentration_hover import ConcentrationPopup, INVALID, OUTSIDE, NO_BASIS, NOT_PROVIDED, number_text
from test_vce_field_map import app,case,settings


def field(unit='Pa',values=(0.,2000.,4000.,6000.)):
    return dict(x_m=[0.,10.],y_m=[0.,20.],publication=dict(dataset=dict(
        quantity='overpressure',physical_definition='positive_phase_peak_side_on_overpressure',unit=unit,
        values=[dict(value=v) for v in values])))


@pytest.mark.parametrize('unit,values',[('Pa',(0,2000,4000,6000)),('kPa',(0,2,4,6))])
def test_raw_pa_kpa_node_and_interpolation(unit,values):
    f=field(unit,values);before=copy.deepcopy(f);q=VceQuery(f)
    assert q.value_text(0,0)=='0.00 kPa'
    assert q.value_text(10,20)=='6.00 kPa'
    assert q.value_text(5,10)=='3.00 kPa（插值）'
    assert q.value_text(0,10)=='2.00 kPa（插值）'
    assert f==before


@pytest.mark.parametrize('quantity,definition',[('absolute_pressure','positive_phase_peak_side_on_overpressure'),
 ('overpressure','absolute_pressure'),('overpressure','reflected_pressure')])
def test_no_absolute_or_reflected_pressure(quantity,definition):
    f=field();f['publication']['dataset'].update(quantity=quantity,physical_definition=definition)
    assert VceQuery(f).value_text(5,10)==INVALID


def test_missing_units_partial_fields_masks_and_small_values():
    assert VceQuery(field('bar')).value_text(5,10)==NO_BASIS
    assert VceQuery().value_text(5,10)==NOT_PROVIDED
    assert VceQuery(dict(minor_injury_radius_m=10)).value_text(5,10)==NOT_PROVIDED
    q=VceQuery(field(values=(0,2000,None,1e-6)))
    assert q.value_text(0,0)=='0.00 kPa'
    assert q.value_text(5,10)==INVALID
    assert q.value_text(0,20)==INVALID
    assert q.value_text(10,20)=='1.00e-09 kPa'
    assert q.value_text(-.001,0)==OUTSIDE
    partial=dict(kind='partial_display_only',quantity='positive_phase_peak_side_on_gauge_overpressure_kpa',
                 x_m=[0.,10.],y_m=[0.,20.],values_kpa=[[0,2],[None,6]])
    assert VceQuery(partial).value_text(10,20)=='6.00 kPa'
    assert VceQuery(partial).value_text(5,10)==INVALID


def test_near_field_hole_inside_cell_even_when_all_corners_valid():
    from modules.module4_fire_explosion.tno import load_formal_tno_dataset
    dataset=load_formal_tno_dataset();curve=dataset.curves[9]
    snap=SimpleNamespace(source_x_m=5.,source_y_m=10.)
    native=SimpleNamespace(r0=10,sachs_length_scale_m=1./curve.points[0].rbar,tno_dataset_version=dataset.version)
    q=VceQuery(field(),snap,native)
    assert q.value_text(5,10)==INVALID  # actual near-field domain, no node here
    assert q.value_text(6.5,10)==INVALID  # outside hole but interpolation support crosses it
    assert q.value_text(0,0)=='0.00 kPa'  # saved node outside hole remains exact


def motion(page,x,y,overview=False):
    if overview:
        f=page.context.frame;x,y=(x-f.xmin)/(f.xmax-f.xmin)*f.pixel_width,(y-f.ymin)/(f.ymax-f.ymin)*f.pixel_height
    px,py=page.ax.transData.transform((x,y))
    event=MouseEvent('motion_notify_event',page.canvas,px,py)
    page.canvas.callbacks.process('motion_notify_event',event)
    return event


def show_vce(case,app):
    chosen=settings(max_half_width_m=5000.0);f=case.store.generate(case.task,case.context,chosen)
    case.store.remember_settings(case.task,case.context,chosen)
    w=case.w;w.show();w.resize(1600,1000);w.navigate(6)
    framework=w.results_framework;framework.tabs.setCurrentIndex(2);framework.fire_tabs.setCurrentIndex(2)
    app.processEvents();app.processEvents();p=framework.vce_page;p.draw(reset=True);p.canvas.draw()
    assert hasattr(p,'ax'),(w.current_page,w.isVisible(),p.isVisible(),p.isHidden(),framework.tabs.currentIndex(),framework.fire_tabs.currentIndex())
    assert p.field is not None, (p.notice.text(),p.settings(),chosen,p.results.currentData())
    # Hover tests explicitly inspect the saved calculation grid; production fits the region.
    p.ax.set_xlim(f['x_m'][0],f['x_m'][-1]);p.ax.set_ylim(f['y_m'][0],f['y_m'][-1]);p.canvas.draw()
    return w,framework,p,f


def test_real_vce_mouse_no_solver_files_or_redraw_and_lifecycle(case,app,monkeypatch):
    w,framework,p,f=show_vce(case,app)
    from leak_risk_desktop.trial_service import sha
    before={a:sha(a.read_bytes()) for a in (case.runs.root/case.task).iterdir() if a.is_file()}
    # A saved valid node away from the legend, then a valid interior cell.
    i,j=2,2;x,y=f['x_m'][j],f['y_m'][i]
    motion(p,x,y);popup=p.map_hover.popup
    assert not popup.isHidden()
    assert number_text(f['values_kpa'][i,j])+' kPa' in popup.text()
    q=p.hover_query
    def forbidden(*a,**k):pytest.fail('hover must not solve, load files or redraw')
    with monkeypatch.context() as m:
        m.setattr(p.store,'generate',forbidden);m.setattr(p.store,'load',forbidden);m.setattr(p.canvas,'draw_idle',forbidden)
        start=time.perf_counter()
        for _ in range(200):motion(p,x,y)
        assert time.perf_counter()-start<4
        assert p.hover_query is q
    motion(p,p._snapshot.source_x_m,p._snapshot.source_y_m)
    assert INVALID in popup.text()
    legend=p.ax.get_legend();box=legend.get_window_extent()
    event=MouseEvent('motion_notify_event',p.canvas,(box.x0+box.x1)/2,(box.y0+box.y1)/2)
    p.canvas.callbacks.process('motion_notify_event',event);assert popup.isHidden()
    motion(p,x,y);QApplication.sendEvent(p.canvas,QEvent(QEvent.Type.Leave));assert popup.isHidden()
    motion(p,x,y);original=popup.text();event=motion(p,x,y);event.step=1;p.zoom(event);p.canvas.draw()
    motion(p,x,y);assert popup.text()==original
    event=motion(p,x,y);event.button=2;p.press(event);assert popup.isHidden()
    event.x+=10;event.y+=10;p.move(event);p._pan=None;p.canvas.draw()
    motion(p,x,y);assert popup.text()==original
    callbacks=len(p.canvas.callbacks.callbacks['motion_notify_event'])
    for _ in range(3):
        framework.tabs.setCurrentIndex(0);app.processEvents();assert popup.isHidden() and p.hover_query.field is None
        framework.tabs.setCurrentIndex(2);app.processEvents();p.canvas.draw();motion(p,x,y)
        assert popup.text()==original
    assert len(p.canvas.callbacks.callbacks['motion_notify_event'])==callbacks
    assert len(p.canvas.findChildren(ConcentrationPopup))==1
    p.auto.setChecked(False);p.initial.setText('17');p.settings_changed();assert p.field is None
    p.canvas.draw();motion(p,case.context.frame.xmin+1,case.context.frame.ymin+1)
    assert p.hover_query.value_text(x,y)==NOT_PROVIDED
    assert before=={a:sha(a.read_bytes()) for a in before}
    framework.reset();assert p.hover_query.field is None and popup.isHidden()


def test_overview_explicit_saved_vce_source_switch_and_reopen(case,app,monkeypatch):
    w,framework,vce,f=show_vce(case,app)
    framework.tabs.setCurrentIndex(0);app.processEvents();p=framework.overview;p.reload()
    assert p.vce_layer.sources.currentData() is None  # never guess newest VCE
    p.vce_layer.sources.setCurrentIndex(p.vce_layer.sources.findData(case.task))
    assert p.vce_layer.field is not None and p.opacity_layer.currentData()=='overpressure'
    p.layer_controls['overpressure'].setChecked(True);p.canvas.draw()
    assert 'overpressure' in p.result_artists
    x,y=f['x_m'][2],f['y_m'][2]
    # Fit the small fixture's result into the overview canvas for real transforms.
    frame=p.context.frame
    lo=((f['x_m'][0]-frame.xmin)/(frame.xmax-frame.xmin)*frame.pixel_width,(f['y_m'][0]-frame.ymin)/(frame.ymax-frame.ymin)*frame.pixel_height)
    hi=((f['x_m'][-1]-frame.xmin)/(frame.xmax-frame.xmin)*frame.pixel_width,(f['y_m'][-1]-frame.ymin)/(frame.ymax-frame.ymin)*frame.pixel_height)
    p.ax.set_xlim(lo[0],hi[0]);p.ax.set_ylim(lo[1],hi[1]);p.canvas.draw()
    motion(p,x,y,True)
    assert 'VCE超压' in p.concentration_popup.text()
    assert number_text(f['values_kpa'][2,2])+' kPa' in p.concentration_popup.text()
    def forbidden(*a,**k):pytest.fail('overview hover cannot calculate/read')
    with monkeypatch.context() as m:
        m.setattr(p.vce_layer.store,'load',forbidden);m.setattr(p.vce_layer.store,'generate',forbidden)
        m.setattr(p.canvas,'draw_idle',forbidden)
        for _ in range(50):motion(p,x,y,True)
    p.opacity_layer.setCurrentIndex(p.opacity_layer.findData('gas'));assert p.concentration_popup.isHidden()
    motion(p,x,y,True);assert p.concentration_popup.text().startswith('扩散浓度\n')
    assert '峰值超压' not in p.concentration_popup.text()
    p.opacity_layer.setCurrentIndex(p.opacity_layer.findData('overpressure'))
    p.vce_layer.sources.setCurrentIndex(0);motion(p,x,y,True)
    assert NOT_PROVIDED in p.concentration_popup.text()
    p.vce_layer.sources.setCurrentIndex(p.vce_layer.sources.findData(case.task));p.persist()
    w.save_project();w.open_project(str(case.path));w.navigate(6);app.processEvents();p=w.results_framework.overview
    assert p.vce_layer.sources.currentData()==case.task
    np.testing.assert_equal(p.vce_layer.field['values_kpa'],f['values_kpa'])
    for _ in range(3):
        p.redraw();p.canvas.draw();assert 'overpressure' in p.result_artists
        assert len([a for a in p.fig.axes if a is not p.ax])==1
    p.reset();assert p.vce_layer.field is None and p.concentration_popup.isHidden()


def test_unreadable_vce_catalog_clears_previous_query(case, app, monkeypatch):
    show_vce(case, app)
    p=case.w.results_framework.overview
    p.reload()
    p.vce_layer.sources.setCurrentIndex(p.vce_layer.sources.findData(case.task))
    assert p.vce_layer.field is not None
    def missing():
        raise FileNotFoundError('missing request.json')
    monkeypatch.setattr(case.runs, 'list', missing)
    p.vce_layer.reload()
    assert p.vce_layer.field is None and p.vce_layer.query.field is None
    assert p.concentration_popup.isHidden()
    assert p.vce_layer.sources.count()==1
    assert '无法完整读取' in p.vce_layer.notice.text()
    assert 'missing request.json' in p.vce_layer.notice.text()
