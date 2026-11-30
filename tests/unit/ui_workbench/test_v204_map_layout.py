import numpy as np
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from leak_risk_desktop.map_layout import map_axes,metric,map_colorbar,MAP_RECT
from test_v201_map_hover import case,app,show_vce

def test_reserved_layout_and_true_scale():
    f=Figure(figsize=(10,5));FigureCanvasAgg(f);a=map_axes(f)
    a.set_xlim(0,100);a.set_ylim(0,100);metric(a);f.canvas.draw()
    before=a.bbox.bounds;limits=(a.get_xlim(),a.get_ylim())
    for _ in range(3):
        im=a.imshow(np.ones((3,3)),extent=(40,60,40,60));a.set_xlim(limits[0]);a.set_ylim(limits[1]);map_colorbar(f,im)
    f.canvas.draw();assert np.allclose(a.bbox.bounds,before);assert len(f.axes)==4
    p=a.transData.transform([(0,0),(1,0),(0,1)])
    assert np.linalg.norm(p[1]-p[0])==__import__('pytest').approx(np.linalg.norm(p[2]-p[0]))
    assert np.allclose(a.get_xlim(),limits[0]) and np.allclose(a.get_ylim(),limits[1])

def test_vce_saved_field_switches_preserve_view(case,app):
    w,framework,p,f=show_vce(case,app);p.fit_map();p.canvas.draw();frame=p.context.frame
    before=p.ax.bbox.bounds;limits=(p.ax.get_xlim(),p.ax.get_ylim())
    assert limits[0][0]<=frame.xmin and limits[0][1]>=frame.xmax
    assert limits[1][0]<=frame.ymin and limits[1][1]>=frame.ymax
    original=p.field
    for field in (None,original,None,original):
        p.field=field;p.draw(reset=True);p.canvas.draw()
        assert np.allclose(p.ax.bbox.bounds,before)
        assert np.allclose(p.ax.get_xlim(),limits[0]) and np.allclose(p.ax.get_ylim(),limits[1])
        assert len(p.fig.axes)==(2 if field is not None else 1)
    p.ax.set_xlim(0,100);p.ax.set_ylim(0,100);p.canvas.draw();limits=(p.ax.get_xlim(),p.ax.get_ylim())
    p.draw();p.canvas.draw();assert np.allclose(p.ax.get_xlim(),limits[0])
    p.fit_map();p.canvas.draw();assert p.ax.get_xlim()[0]<=frame.xmin


def test_resize_does_not_accumulate_extent():
    f=Figure(figsize=(10,5));FigureCanvasAgg(f);a=map_axes(f)
    a.set_xlim(0,100);a.set_ylim(0,100);metric(a);f.canvas.draw()
    baseline=(*a.get_xlim(),*a.get_ylim())
    for _ in range(4):
        f.set_size_inches(7,8);f.canvas.draw()
        f.set_size_inches(10,5);f.canvas.draw()
        np.testing.assert_allclose((*a.get_xlim(),*a.get_ylim()),baseline)


def test_annotation_clear_restores_pixels(case,app):
    from test_v201_map_hover import motion
    from test_v202_retained_readings import click
    w,framework,p,f=show_vce(case,app);p.canvas.draw()
    clean=np.asarray(p.canvas.buffer_rgba()).copy()
    motion(p,float(f['x_m'][2]),float(f['y_m'][2]));click(p.map_hover)
    app.processEvents();p.canvas.draw();app.processEvents()
    assert len(p.map_hover.records)==1
    p.map_hover.clear();app.processEvents();p.canvas.draw()
    np.testing.assert_array_equal(np.asarray(p.canvas.buffer_rgba()),clean)
    assert len(p.fig.axes)==2


def test_dynamic_saved_frames_keep_region_view(case,app):
    from leak_risk_desktop.m6_result_layers import DynamicConcentrationFrame,DynamicDispersionResult
    w=case.w;w.show();w.resize(1500,900);w.navigate(6)
    fw=w.results_framework;fw.tabs.setCurrentIndex(1);fw.gas_tabs.setCurrentIndex(1);app.processEvents()
    p=fw.dynamic_page;c=case.context;p.context=c;p.raster=c.read_raster()
    x,y=np.meshgrid(np.linspace(0,100,3),np.linspace(0,100,3))
    frames=tuple(DynamicConcentrationFrame(t,0.,x,y,{'gas':np.ones((3,3))*(t+1),'h2s':np.ones((3,3))*(t+2)}) for t in (0.,1.))
    p.result=DynamicDispersionResult('test','fixed',c.region_id,c.version,(50.,50.),c.crs,{'gas':'vol%','h2s':'mg/m³'},{0.:frames},(),'test fixture')
    p._populate_result_controls();p._redraw();p.canvas.draw()
    bounds=p.ax.bbox.bounds;limits=(*p.ax.get_xlim(),*p.ax.get_ylim())
    for i in (1,0,1):
        p.frame_index=i;p._redraw(reset_view=True);p.canvas.draw()
        np.testing.assert_allclose(p.ax.bbox.bounds,bounds)
        np.testing.assert_allclose((*p.ax.get_xlim(),*p.ax.get_ylim()),limits)
        assert len(p.fig.axes)==2
    assert p.ax.get_position().bounds==__import__('pytest').approx(MAP_RECT)


def test_catalog_refresh_preserves_zoom_and_readings(case,app):
    from test_v201_map_hover import motion
    from test_v202_retained_readings import click
    w,framework,p,f=show_vce(case,app)
    motion(p,float(f['x_m'][2]),float(f['y_m'][2]));click(p.map_hover);app.processEvents()
    limits=(*p.ax.get_xlim(),*p.ax.get_ylim());bounds=p.ax.bbox.bounds;records=list(p.map_hover.records)
    p.reload(force=True);app.processEvents();p.canvas.draw();app.processEvents()
    np.testing.assert_allclose((*p.ax.get_xlim(),*p.ax.get_ylim()),limits)
    np.testing.assert_allclose(p.ax.bbox.bounds,bounds)
    assert p.map_hover.records==records
    assert len(p.fig.axes)==2
