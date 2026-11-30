from types import SimpleNamespace
import copy,time
import pytest
from PIL import Image
from test_risk_v14_editor import app,ctx,generate,sources
from test_fire_linked_controls import ctx as base_ctx

def test_fn_hover_only_n_and_f(app):
    from leak_risk_desktop.m6_risk import RiskResultsPage
    class Canvas:
        text=''
        def setToolTip(self,text):self.text=text
    canvas=Canvas();page=SimpleNamespace(canvas=canvas,result=SimpleNamespace(result=SimpleNamespace(fn_curve=[SimpleNamespace(n_threshold=1,exceedance_frequency_a_inv=.05),SimpleNamespace(n_threshold=2,exceedance_frequency_a_inv=.03)])))
    RiskResultsPage.fn_hover(page,SimpleNamespace(xdata=2.,ydata=.03))
    assert 'N=2' in canvas.text and '0.03' in canvas.text and 'X=' not in canvas.text
    RiskResultsPage.fn_hover(page,SimpleNamespace(xdata=3.,ydata=.03));assert not canvas.text
    RiskResultsPage.fn_hover(page,SimpleNamespace(xdata=None,ydata=None));assert not canvas.text

def test_nearest_grid_boundary_and_missing():
    import numpy as np
    from leak_risk_desktop.plot_hover import nearest_grid
    x=np.array([0.,1.,2.]);y=np.array([0.,1.]);v=np.array([[0.,1.,2.],[3.,4.,np.nan]])
    assert nearest_grid(x,y,v,-.001,0) is None
    assert nearest_grid(x,y,v,2.,1.)==(1,2,None)
    assert nearest_grid(x,y,v,0.,0.)==(0,0,0.)
    assert nearest_grid(x,y,v,.6,.6)==(1,1,4.)

def test_dark_log_colourbar_minor_labels_are_readable(app):
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.colors import LogNorm,to_rgba
    from leak_risk_desktop.visual_theme import style_matplotlib_figure,theme_colors
    fig=Figure();canvas=FigureCanvasAgg(fig);ax=fig.add_subplot()
    image=ax.imshow([[1e-13,2.5e-13]],norm=LogNorm(vmin=1e-13,vmax=2.5e-13))
    cb=fig.colorbar(image,ax=ax)
    for theme in ('dark','light'):
        style_matplotlib_figure(fig,theme);canvas.draw()
        labels=cb.ax.get_yticklabels(minor=True)+cb.ax.get_yticklabels()
        assert labels and all(to_rgba(v.get_color())==to_rgba(theme_colors(theme)['text']) for v in labels)

def test_hover_boundaries_missing_and_no_redraw(ctx,app,monkeypatch):
    w,_,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app)
    m=p.map;m.set_data(p.context,p.config,{'cell:0:0':0.,'cell:1:1':None});m.hover_height=0
    def at(x,y):return m.hover_text(*p.context.frame.local_to_display(x,y))
    assert '个人风险：0 ' in at(25,25)
    assert '无有效结果' in at(100,100) and 'cell:1:1' in at(100,100)
    # Test outside using no raster frame, which can itself reject out-of-map positions.
    m.context=None
    assert '超出计算域' in m.hover_text(101,25)
    monkeypatch.setattr(m.canvas,'draw_idle',lambda:pytest.fail('hover must not redraw'))
    start=time.perf_counter()
    for i in range(2000):m.move(SimpleNamespace(inaxes=m.ax,xdata=25.,ydata=25.))
    assert time.perf_counter()-start<2.
    m.show_cloud=m.show_contours=False;assert '个人风险' not in m.hover_text(25,25)

def test_layers_save_reopen_name_and_selection(ctx,app):
    from leak_risk_desktop import SYSTEM_NAME
    from leak_risk_desktop.risk_workspace import load_editor
    from leak_risk_desktop.trial_window import TrialMainWindow
    w,path,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app)
    assert SYSTEM_NAME=='井完整性失效后果量化评价系统' and SYSTEM_NAME in w.windowTitle()
    page=p.integrated_results
    assert set(page.layers)=={'show_basemap','show_grid','show_population','show_targets','show_cloud','show_contours'}
    page.layers['show_population'].setChecked(False);page.layers['show_grid'].setChecked(True);p.save()
    assert load_editor(w.session)['result_display']['layers']['show_grid']
    before=copy.deepcopy(load_editor(w.session));fresh=TrialMainWindow()
    try:
        fresh.open_project(str(path));fresh.navigate(5);app.processEvents()
        assert load_editor(fresh.session)==before
        assert fresh.risk_page.config==p.config
    finally:
        fresh.risk_page.dirty=False;sources._close(fresh,app);fresh.deleteLater()
    p._rows=[dict(task='a',name='a',kind='vce'),dict(task='b',name='b',kind='vce')];p.fill_sources()
    p.select_scenarios('all');assert all(r['selected'] for r in p._rows)
    p.select_scenarios('invert');assert not any(r['selected'] for r in p._rows)
    p.select_scenarios('all');p.select_scenarios('none');assert not any(r['selected'] for r in p._rows)

def test_gis_controls_remain_readable_at_default_window_size(ctx,app):
    w,_,_=ctx;w.resize(1366,768);w.show();w.navigate(5)
    p=w.risk_page;p.tabs.setCurrentIndex(3);app.processEvents()
    page=p.integrated_results
    assert not p.calculation_controls.isVisible()
    for check in page.layers.values():
        assert check.height()>=check.sizeHint().height()
    assert page.map.canvas.height()>250
    page.ir_panel_toggles['场景/图层'].setChecked(False);app.processEvents()
    assert not page.ir_controls.isVisible()
    p.tabs.setCurrentIndex(0);app.processEvents()
    assert p.calculation_controls.isVisible()

@pytest.mark.parametrize('dpi',[150,300,600])
@pytest.mark.parametrize('suffix',['png','jpg'])
def test_image_export_formats_dpi_immutable(tmp_path,app,dpi,suffix):
    from matplotlib.figure import Figure
    from leak_risk_desktop.result_image import export_figure
    fig=Figure(figsize=(2,1.5));ax=fig.add_subplot();ax.plot([0,1],[0,1],label='fixture');ax.set_xlabel('X m');ax.set_ylabel('IR /a');ax.legend()
    original=(fig.get_facecolor(),ax.get_title(),len(fig.texts));path=tmp_path/('fixture.'+suffix)
    export_figure(fig,path,dpi=dpi,project='内部测试',scene='非甲方数据',result_type='IR',map_source='内部合成')
    with Image.open(path) as img:
        assert img.format==('PNG' if suffix=='png' else 'JPEG')
        assert img.info['dpi'][0]==pytest.approx(dpi,abs=1)
        assert img.width>dpi
    assert (fig.get_facecolor(),ax.get_title(),len(fig.texts))==original
    with pytest.raises(ValueError,match='已存在'):export_figure(fig,path,dpi=dpi)

def test_population_targets_overlap_and_themes(ctx,app):
    from leak_risk_desktop.m1_population import PopulationTargetManager
    from modules.module1_basic_data.population_targets import LocalGeometry,LocalPoint
    from leak_risk_desktop.map_theme import POPULATION_COLOR,TARGET_COLOR
    from leak_risk_desktop.visual_theme import apply_application_theme
    from matplotlib.colors import to_rgba
    w,_,a=ctx
    manager=PopulationTargetManager(w.session)
    geom=LocalGeometry(shape='rectangle',points=tuple(LocalPoint(x_m=x,y_m=y) for x,y in [(10,10),(30,10),(30,30),(10,30)]))
    manager.save_population(region_id=a.aggregate_id,region_version=a.version,name='internal人口',geometry=geom,maximum_people=5)
    # The shared M1 geometry is overlaid by a read-only sensitive-target view.
    from dataclasses import replace
    w.navigate(5);p=w.risk_page;generate(p,app)
    c=replace(p.context,targets=(SimpleNamespace(geometry=geom,name='internal敏感目标'),))
    try:
        for theme in ('light','dark'):
            apply_application_theme(theme);p.map.set_data(c,p.config,{'cell:0:0':1e-6})
            edges=[patch.get_edgecolor()[:3] for patch in p.map.ax.patches]
            assert to_rgba(POPULATION_COLOR)[:3] in edges and to_rgba(TARGET_COLOR)[:3] in edges
            assert all(patch.get_facecolor()[3]<.5 for patch in p.map.ax.patches if patch.get_facecolor()[3]>0)
            assert {'人居区域','敏感目标'}=={t.get_text() for t in p.map.ax.get_legend().texts}
    finally:apply_application_theme('light')

def test_batch_calls_native_solver_and_resumes(ctx,app):
    from test_fire_linked_controls import prepare_linked
    from leak_risk_desktop.weather_batch import run_batch
    w,_,_=ctx;source=prepare_linked(w.fire_page,w);runs=w.trial_runs()
    before=copy.deepcopy(runs.request(source));rows=[dict(wind_direction_deg=d,wind_speed_m_s=5.,wind_speed_bin='internal-test-only',stability_class='D',joint_probability=.5,calm_flag=False,source_id='internal-minimal-fixture-not-client') for d in (0.,90.)]
    result=run_batch(runs,source,rows)
    assert all(v['status']=='succeeded' for v in result['cases'].values()),result
    count=len(runs.list());run_batch(runs,source,rows);assert len(runs.list())==count
    assert runs.request(source)==before
