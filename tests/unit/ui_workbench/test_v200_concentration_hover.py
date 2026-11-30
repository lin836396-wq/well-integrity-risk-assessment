"""Real overview mouse path and immutable native-grid query regression."""
from dataclasses import replace
from types import SimpleNamespace
import time

import numpy as np
import pytest
from matplotlib.backend_bases import MouseEvent
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtWidgets import QApplication

from leak_risk_desktop.concentration_hover import (
    ConcentrationQuery, ConcentrationPopup, number_text,
    OUTSIDE, INVALID, NOT_PROVIDED, NO_BASIS,
)
from leak_risk_desktop.gas_contours import volume_factor
from leak_risk_desktop.m6_result_layers import (
    ConcentrationGrid, StaticDispersionResult, sample_static_monitor,
)
from test_m6_gis_framework import app, window as legacy_window, no_compute


@pytest.fixture
def window(legacy_window, monkeypatch):
    # These hover-only checks intentionally read the immutable V89 archive.
    # Its scenes are not current tasks under V214's production catalogue rule.
    from leak_risk_desktop import latest_results
    monkeypatch.setattr(latest_results, 'current_static_rows',
                        lambda runs, api, region: runs.list())
    legacy_window.results_framework.overview.load_region()
    return legacy_window


def result(gas_unit='vol%', h2s_unit='mg/m³', factor=None):
    x,y=np.meshgrid([0.,10.],[0.,20.])
    gas=ConcentrationGrid('gas','天然气',gas_unit,x,y,np.array([[0.,2.],[4.,6.]]),'saved',factor)
    h2s=ConcentrationGrid('h2s','H₂S',h2s_unit,x,y,np.array([[0.,20.],[40.,60.]]),'saved')
    return StaticDispersionResult('t','固定内部夹具','s',1,'r',1,(0.,0.),1.5,{},dict(gas=gas,h2s=h2s))


@pytest.mark.parametrize('unit,factor',[('vol%',1.),('vol %',1.),('volume_fraction',100.),('ppmv',.0001)])
def test_direct_mixture_volume_units(unit,factor):
    q=ConcentrationQuery(result(gas_unit=unit))
    assert q.value_text('gas',10,20)==number_text(6*factor)+' vol%'


@pytest.mark.parametrize('unit,factor',[('mg/m³',1.),('mg/m3',1.),('kg/m³',1e6),('kg/m3',1e6)])
def test_h2s_mass_units(unit,factor):
    q=ConcentrationQuery(result(h2s_unit=unit))
    assert q.value_text('h2s',10,20)==number_text(60*factor)+' mg/m³'


def test_mass_conversion_is_existing_snapshot_conversion_not_methane():
    snapshot=SimpleNamespace(components=[SimpleNamespace(mole_fraction=.9,molar_mass_kg_mol=.0160425),
                SimpleNamespace(mole_fraction=.1,molar_mass_kg_mol=.034081)],
                ambient_temperature_k=290.,ambient_pressure_pa=100000.)
    factor=volume_factor('kg/m³',snapshot)
    q=ConcentrationQuery(result(gas_unit='kg/m³',factor=factor))
    expected=6*100*8.31446261815324*290/(100000*(.9*.0160425+.1*.034081))
    assert float(q.value_text('gas',10,20).split()[0])==pytest.approx(expected,abs=.005)
    snapshot.components[0].mole_fraction=.1
    assert q.value_text('gas',10,20)==number_text(6*factor)+' vol%'


@pytest.mark.parametrize('x,y,expected',[(0,0,0),(10,0,2),(0,20,4),(10,20,6),(5,10,3),(0,10,2)])
def test_node_edge_and_bilinear_agree_with_original_monitor(x,y,expected):
    r=result();q=ConcentrationQuery(r)
    sample=sample_static_monitor(r,SimpleNamespace(x_m=x,y_m=y,height_m=1.5),'gas')
    assert sample.value==expected
    expected_text=number_text(expected)+' vol%'
    assert q.value_text('gas',x,y)==expected_text
    np.testing.assert_array_equal(r.layers['gas'].values,[[0,2],[4,6]])


@pytest.mark.parametrize('x,y',[(-.001,0),(10.001,10),(0,-.001),(5,20.001)])
def test_no_extrapolation(x,y):
    q=ConcentrationQuery(result());assert q.value_text('gas',x,y)==OUTSIDE


def test_independent_holes_valid_zero_and_missing_conversion():
    r=result();layer=replace(r.layers['gas'],values=np.array([[0.,2.],[np.nan,6.]]))
    q=ConcentrationQuery(replace(r,layers=dict(gas=layer,h2s=r.layers['h2s'])))
    assert q.value_text('gas',0,0)=='0.00 vol%'
    assert q.value_text('gas',10,20)=='6.00 vol%'
    assert q.value_text('gas',5,10)==INVALID
    assert q.value_text('gas',0,20)==INVALID
    assert q.value_text('h2s',5,10)=='30.00 mg/m³'
    q=ConcentrationQuery(replace(r,layers={'h2s':r.layers['h2s']}))
    assert q.value_text('gas',5,10)==NOT_PROVIDED
    assert q.value_text('h2s',5,10)=='30.00 mg/m³'
    q=ConcentrationQuery(result(gas_unit='kg/m³',h2s_unit='ppmv'))
    assert q.value_text('gas',5,10)==q.value_text('h2s',5,10)==NO_BASIS
    assert ConcentrationQuery(None).value_text('gas',0,0)==NOT_PROVIDED


@pytest.mark.parametrize('value,expected',[(0.,'0.00'),(1e-12,'1.00e-12'),(.004,'4.00e-03'),(.006,'0.01'),(1.234,'1.23')])
def test_format_preserves_nonzero(value,expected):
    assert number_text(value)==expected


def test_descending_transposed_and_unstructured_grids():
    r=result();base=r.layers['gas']
    for x,y,z in [(base.x_m[:,::-1],base.y_m[:,::-1],base.values[:,::-1]),
                  (base.x_m.T,base.y_m.T,base.values.T)]:
        q=ConcentrationQuery(replace(r,layers={'gas':replace(base,x_m=x,y_m=y,values=z)}))
        assert q.value_text('gas',5,10)=='3.00 vol%'
    x=base.x_m.copy();x[1,1]+=2
    q=ConcentrationQuery(replace(r,layers={'gas':replace(base,x_m=x)}))
    assert q.value_text('gas',5,10)==INVALID


def test_heavy_total_query_has_coordinates_volume_and_mass_but_no_h2s():
    x,y=np.meshgrid([0.,10.],[0.,20.])
    gas=ConcentrationGrid('gas','重气总体体积浓度','vol%',x,y,
                          np.array([[0.,2.],[4.,6.]]),'saved',1.)
    mass=ConcentrationGrid('gas_mass','重气总体质量浓度','kg/m³',x,y,
                           np.array([[0.,.02],[.04,.06]]),'saved')
    heavy=StaticDispersionResult('t','普通重气场景','s',1,'r',1,(0.,0.),0.,{},
                                 dict(gas=gas,gas_mass=mass))
    query=ConcentrationQuery(heavy)
    text=query.text(5.,10.)
    assert 'X：5.00 m' in text and 'Y：10.00 m' in text
    assert '重气总体体积浓度：3.00 vol%' in text
    assert '重气总体质量浓度：0.03 kg/m³' in text
    assert '硫化氢' not in text and '插值' not in text


def move(page,x,y):
    u,v=page.context.frame.local_to_display(x,y)
    px,py=page.ax.transData.transform((u,v))
    event=MouseEvent('motion_notify_event',page.canvas,px,py)
    # Use the actual registered Matplotlib event path, with inverse display transform.
    page.canvas.callbacks.process('motion_notify_event',event)
    return event


def test_actual_overview_hover_values_lifecycle_and_no_redraw(window,app,monkeypatch):
    w=window;p=w.results_framework.overview;w.show();app.processEvents();p.canvas.draw()
    r=p.static_result;assert r is not None
    q=p.concentration_query
    gas=r.layers['gas'];i,j=3,4;x,y=float(gas.x_m[i,j]),float(gas.y_m[i,j])
    move(p,x,y)
    assert not p.concentration_popup.isHidden()
    # MouseEvent floats may straddle a node by roundoff; native scalar precision remains intact.
    assert number_text(gas.values[i,j]*gas.volume_percent_factor)+' vol%' in p.concentration_popup.text()
    assert number_text(r.layers['h2s'].values[i,j])+' mg/m³' in p.concentration_popup.text()
    assert '原输入' in q.details() and '不是标准状态' in q.details()
    def forbidden(*a,**k):pytest.fail('Mouse move must not read results, solve or redraw')
    with monkeypatch.context() as m:
        m.setattr(p.canvas,'draw_idle',forbidden);m.setattr(p.result_provider,'read_task',forbidden)
        start=time.perf_counter()
        for _ in range(200):move(p,x,y)
        assert time.perf_counter()-start<4
        assert p.concentration_query is q
    assert len(p.canvas.findChildren(ConcentrationPopup))==1
    assert p.concentration_popup.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    QApplication.sendEvent(p.canvas,QEvent(QEvent.Type.Leave));assert p.concentration_popup.isHidden()
    move(p,x,y)
    p.map_move(SimpleNamespace(inaxes=None,xdata=None,ydata=None));assert p.concentration_popup.isHidden()
    # Source, height and time/other pages cannot inherit a previous query.
    p.sources.setCurrentIndex(0);assert p.concentration_popup.isHidden()
    assert p.concentration_query.result is None
    p.sources.setCurrentIndex(p.sources.findData(r.task_id,Qt.ItemDataRole.UserRole+2))
    assert p.concentration_query.result.task_id==r.task_id
    callbacks=len(p.canvas.callbacks.callbacks['motion_notify_event'])
    for _ in range(3):
        w.results_framework.tabs.setCurrentIndex(1);app.processEvents()
        assert p.concentration_popup.isHidden() and p.concentration_query.result is None
        w.results_framework.tabs.setCurrentIndex(0);app.processEvents()
    assert len(p.canvas.callbacks.callbacks['motion_notify_event'])==callbacks
    assert p.concentration_query.result is p.static_result
    p.static_result=replace(r,evaluation_height_m=r.evaluation_height_m+1,
                            layers={'gas':replace(gas,values=gas.values*.5)})
    move(p,x,y)
    assert p.concentration_query.result.evaluation_height_m==r.evaluation_height_m+1
    assert number_text(gas.values[i,j]*.5*gas.volume_percent_factor)+' vol%' in p.concentration_popup.text()
    assert NOT_PROVIDED in p.concentration_popup.text()
    p.reset();assert p.concentration_popup.isHidden() and p.concentration_query.result is None


def test_zoom_pan_popup_clamp_and_theme(window,app):
    from leak_risk_desktop.visual_theme import apply_application_theme
    p=window.results_framework.overview;window.show();app.processEvents();p.canvas.draw()
    layer=p.static_result.layers['gas'];x=float(layer.x_m[3,4]);y=float(layer.y_m[3,4])
    move(p,x,y);original=p.concentration_popup.text()
    u,v=p.context.frame.local_to_display(x,y)
    p.zoom_map(SimpleNamespace(inaxes=p.ax,xdata=u,ydata=v,step=1));p.canvas.draw()
    move(p,x,y);assert p.concentration_popup.text()==original
    p.map_press(SimpleNamespace(inaxes=p.ax,xdata=u,ydata=v,button=2))
    assert p.concentration_popup.isHidden()
    p.map_move(SimpleNamespace(inaxes=p.ax,xdata=u+5,ydata=v+5));p.map_release(SimpleNamespace())
    p.canvas.draw();move(p,x,y);assert p.concentration_popup.text()==original
    for theme in ('dark','light'):
        apply_application_theme(theme);app.processEvents()
        for point in (QPoint(0,0),QPoint(p.canvas.width()-1,p.canvas.height()-1)):
            p.concentration_popup.display(original,point)
            assert p.canvas.rect().contains(p.concentration_popup.geometry())
        assert ('#E5E7EB' if theme=='dark' else '#1F2937') in p.concentration_popup.styleSheet()
