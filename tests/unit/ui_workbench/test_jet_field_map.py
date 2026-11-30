"""V123 supported D09 ground mapping; independent UI resource, no new physics."""
from dataclasses import replace
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pytest
from PySide6.QtCore import Qt, QEvent, QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
from leak_risk_desktop.jet_field import FieldSettings, JetFieldStore, verify_source, boundary_info
from leak_risk_desktop.trial_service import TrialRuns, raw, sha, loads
from leak_risk_desktop.m6_gis_data import M1SpatialReader
from modules.module4_fire_explosion.jet_fire import vertical_radiation_parameters, vertical_heat_flux_kw_m2

spec=importlib.util.spec_from_file_location('jet_fire_helpers',Path(__file__).with_name('test_fire_linked_controls.py'))
h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)

@pytest.fixture(scope='session')
def app():return QApplication.instance() or QApplication([])

@pytest.fixture
def case(tmp_path,app):
    w,path,a,*_=h.sources._build_project(tmp_path,app)
    w.scenarios.dirty=False;w.navigate(4);p=w.fire_page;p.reload();h.fill(p)
    body=p.prepare_body();runs=w.trial_runs()
    task=runs.submit('m4','jet_fire',body['inputs'],body['options'],body['metadata']);runs.execute(task)
    assert runs.read(task)[1]['status']=='succeeded'
    reader=M1SpatialReader(w.session);context=reader.load(reader.list_regions()[0][0])
    yield SimpleNamespace(w=w,path=path,task=task,runs=runs,context=context,store=JetFieldStore(runs),body=body)
    for worker in w.trial_workers:assert worker.wait(15000)
    h.sources._close(w,app);w.deleteLater();app.sendPostedEvents(None,QEvent.Type.DeferredDelete)

def settings(**kw):return replace(FieldSettings(nodes_per_axis=11),**kw)

def test_raw_values_direct_kernel_and_original_bytes(case):
    c=case;before={p.name:sha(p.read_bytes()) for p in (c.runs.root/c.task).iterdir() if p.is_file()}
    f=c.store.generate(c.task,c.context,settings())
    _,snap,_,_=verify_source(c.runs,c.task,c.context);pw,power=vertical_radiation_parameters(snap)
    for i,j in ((0,0),(3,2),(5,8),(10,5)):
        r=np.hypot(f['x_m'][j]-snap.source_x_m,f['y_m'][i]-snap.source_y_m)
        assert f['values_kw_m2'][i,j]==pytest.approx(vertical_heat_flux_kw_m2(r,pw,power),rel=1e-12,abs=1e-12)
    assert np.isnan(f['values_kw_m2'][5,5])
    assert f['publication']['dataset']['values'][60]['source_state']=='source_singularity'
    assert f['publication']['dataset']['unit']=='W/m²'
    assert before=={p.name:sha(p.read_bytes()) for p in (c.runs.root/c.task).iterdir() if p.is_file()}
    assert f['thresholds_kw_m2']==[snap.thermal_thresholds.minor_injury_kw_m2,snap.thermal_thresholds.severe_injury_kw_m2,snap.thermal_thresholds.fatality_kw_m2]

def test_auto_expansion_manual_and_limits(case):
    c=case
    f=c.store.generate(c.task,c.context,settings(initial_half_width_m=1))
    assert len(f['history'])>1 and f['history'][0]['boundary']['status']=='possibly_truncated'
    assert f['boundary']['status']=='sampled_boundaries_clear'
    for s in (settings(max_half_width_m=1),settings(automatic=False,initial_half_width_m=1),settings(initial_half_width_m=1,max_expansions=0)):
        f=c.store.generate(c.task,c.context,s)
        assert len(f['history'])==1 and f['boundary']['status']=='possibly_truncated'

def test_generation_progress_is_real_monotonic_and_cache_is_explicit(case):
    c=case;events=[];chosen=settings(automatic=False,initial_half_width_m=25,max_half_width_m=25,nodes_per_axis=13)
    field=c.store.generate(c.task,c.context,chosen,events.append)
    evaluate=[e for e in events if e.get('phase')=='evaluate']
    assert evaluate and evaluate[-1]['completed']==evaluate[-1]['total']==13**2
    assert [e['percent'] for e in events]==sorted(e['percent'] for e in events)
    assert any(e.get('phase')=='save' for e in events) and any(e.get('phase')=='verify' for e in events)
    cached=[];again=c.store.generate(c.task,c.context,chosen,cached.append)
    np.testing.assert_equal(again['values_kw_m2'],field['values_kw_m2'])
    assert [e['phase'] for e in cached]==['cache_lookup','cache_hit']

def test_cancelled_generation_does_not_commit_partial_field(case):
    c=case;chosen=settings(automatic=False,initial_half_width_m=31,max_half_width_m=31,nodes_per_axis=15)
    before=set(c.store.root.glob('*.json')) if c.store.root.exists() else set();calls=[]
    def cancelled():
        calls.append(1);return len(calls)>10
    with pytest.raises(InterruptedError,match='取消'):
        c.store.generate(c.task,c.context,chosen,lambda state:None,cancelled)
    after=set(c.store.root.glob('*.json')) if c.store.root.exists() else set()
    assert after==before


def test_field_publication_failure_keeps_existing_files_and_removes_partial(case, monkeypatch):
    from leak_risk_desktop import jet_field
    existing = case.store.generate(case.task, case.context, settings())
    before = {p.name: p.read_bytes() for p in case.store.root.iterdir() if p.is_file()}
    def denied(temporary, destination):
        assert temporary.is_file() and not destination.exists()
        raise PermissionError('发布失败')
    monkeypatch.setattr(jet_field, 'publish_new_file', denied)
    with pytest.raises(PermissionError, match='发布失败'):
        case.store.generate(case.task, case.context, settings(nodes_per_axis=13))
    assert {p.name: p.read_bytes() for p in case.store.root.iterdir() if p.is_file()} == before
    np.testing.assert_equal(case.store.load(case.task, case.context, settings())['values_kw_m2'],
                            existing['values_kw_m2'])

def test_outside_model_domain_stays_unknown(case):
    c=case;f=c.store.generate(c.task,c.context,settings(automatic=False,initial_half_width_m=600,max_half_width_m=600))
    assert np.isnan(f['values_kw_m2'][0,0])
    assert f['boundary']['unknown_boundary_nodes']>0
    assert f['boundary']['status']=='possibly_truncated'

def test_read_cache_restart_never_evaluates(case,monkeypatch):
    c=case;s=settings();f=c.store.generate(c.task,c.context,s)
    c.store.remember_settings(c.task,c.context,s)
    from modules.module4_fire_explosion import publication
    monkeypatch.setattr(publication,'publish_m4_effect_field',lambda *a,**k:pytest.fail('read must not evaluate'))
    for store in (c.store,JetFieldStore(TrialRuns(c.path))):
        assert store.selected_settings(c.task,c.context)==s
        other=store.generate(c.task,c.context,s)
        np.testing.assert_equal(f['values_kw_m2'],other['values_kw_m2'])
    assert c.store.load(c.task,c.context,settings(nodes_per_axis=13)) is None

@pytest.mark.parametrize('change',['region','project','map','result','derived'])
def test_stale_or_mismatched_source_refused(case,change):
    c=case;s=settings();f=c.store.generate(c.task,c.context,s)
    context=c.context
    if change=='region':context=replace(context,version=999)
    elif change=='project':c.runs.owner='wrong-project'
    elif change=='map':Path(context.map_path).write_bytes(b'changed')
    elif change=='result':(c.runs.root/c.task/'result.json').write_bytes(b'{}')
    else:Path(f['path']).write_bytes(b'{"body":{},"sha256":"wrong"}')
    with pytest.raises((ValueError,KeyError)):c.store.load(c.task,context,s)

@pytest.mark.parametrize('kwargs',[{'evaluation_height_m':1.5},{'nodes_per_axis':202},{'nodes_per_axis':12},{'automatic':False},{'max_expansions':9},{'max_half_width_m':float('nan')}])
def test_display_limits(kwargs):
    with pytest.raises(ValueError):settings(**kwargs).validate()

@pytest.mark.parametrize('changed',[{'jet_direction':'horizontal','jet_azimuth_deg_clockwise_from_positive_y':90},{'source_z_m':100}])
def test_unapproved_geometry_rejected_without_evaluation(case,changed):
    c=case;request,_,_,_=verify_source(c.runs,c.task,c.context)
    altered=loads(raw(request).decode());altered['inputs'].update(changed)
    altered['metadata']['well_adoption']['final_xyz_m'][2]=altered['inputs']['source_z_m']
    # Isolate the consuming geometry gate; all upstream original checks ran above.
    c.runs.read=lambda t:(altered,{'status':'succeeded'})
    with pytest.raises(ValueError,match='水平|源高'):verify_source(c.runs,c.task,c.context)

def test_boundary_checks_each_threshold_and_unknown():
    v=np.zeros((5,5));v[0,2]=10
    b=boundary_info(v,(4.,12.5,37.5));assert b['threshold_hits']=={'4.0':1,'12.5':0,'37.5':0}
    v[0,2]=np.nan;assert boundary_info(v,(4.,))['status']=='possibly_truncated'

def test_jet_summary_uses_native_result_and_current_valid_sample(case,app):
    c=case;w=c.w;w.show();w.navigate(6);framework=w.results_framework
    framework.tabs.setCurrentIndex(2);app.processEvents();page=framework.jet_page
    _,snapshot,native,_=c.store.verify(c.task,c.context)
    assert page.summary_values['direction'].text()=='竖直向上'
    assert page.summary_values['flame'].text()==page._shown(native.flame_length_m,'m')
    assert page.summary_values['minor'].text()==page._shown(native.minor_injury_distance_from_leak_m,'m')
    assert page.summary_values['severe'].text()==page._shown(native.severe_injury_distance_from_leak_m,'m')
    assert page.summary_values['fatal'].text()==page._shown(native.fatality_distance_from_leak_m,'m')
    assert '泄漏点' in page.summary_values['minor'].toolTip()
    assert page.summary_values['sample_max'].text()=='—'
    page.field=c.store.generate(c.task,c.context,settings());page.update_summary()
    maximum=float(np.nanmax(page.field['values_kw_m2']))
    assert page.summary_values['sample_max'].text()==page._shown(maximum,'kW/m²')
    assert '泄漏点' in page.summary_source.text() and '不代表全空间' in page.summary_source.text()

def test_cloud_uses_raw_grid_gouraud_fade_and_preserves_unknown(case,app):
    from matplotlib.collections import QuadMesh
    c=case;w=c.w;w.show();w.navigate(6);framework=w.results_framework
    framework.tabs.setCurrentIndex(2);app.processEvents();page=framework.jet_page
    page.field=c.store.generate(c.task,c.context,settings());raw_values=page.field['values_kw_m2'].copy()
    page.display_floor.setValue(float(min(page.field['thresholds_kw_m2'])));page.draw(reset=True);page.canvas.draw()
    meshes=[item for item in page.ax.collections if isinstance(item,QuadMesh)]
    assert meshes and getattr(meshes[0],'_shading',None)=='gouraud'
    colors=meshes[0].cmap(np.linspace(0,1,16));assert colors[0,3]<colors[-1,3]
    assert np.ma.getmaskarray(meshes[0].get_array()).any()
    np.testing.assert_equal(page.field['values_kw_m2'],raw_values)
    # Keep evaluation region, not the smaller solver footprint.
    assert page.ax.get_xlim()[0]<=c.context.frame.xmin
    assert page.ax.get_xlim()[1]>=c.context.frame.xmax

def test_jet_map_retains_scrollable_right_sidebar_on_narrow_window(case,app):
    c=case;w=c.w;w.show();w.navigate(6);framework=w.results_framework
    framework.tabs.setCurrentIndex(2);app.processEvents();page=framework.jet_page
    w.resize(1500,900);app.processEvents();assert page.splitter.orientation()==Qt.Orientation.Horizontal
    w.resize(880,900);app.processEvents();assert page.splitter.orientation()==Qt.Orientation.Horizontal
    positions=[page.summary_grid.getItemPosition(i)[:2] for i in range(page.summary_grid.count())]
    assert positions==[(0,0),(1,0),(2,0)]
    model_positions=[page.model_summary_grid.getItemPosition(i)[:2] for i in range(page.model_summary_grid.count())]
    assert model_positions==[(0,0),(1,0),(2,0)]

def test_fire_result_pages_keep_engineering_controls_primary_and_advanced_folded(case,app):
    c=case;w=c.w;w.show();w.navigate(6);framework=w.results_framework
    framework.tabs.setCurrentIndex(2);app.processEvents()
    pages=[]
    for index in range(3):
        framework.fire_tabs.setCurrentIndex(index);app.processEvents()
        pages.append((framework.jet_page,framework.fireball_page,framework.vce_page)[index])
    for index,page in enumerate(pages):
        framework.fire_tabs.setCurrentIndex(index);app.processEvents()
        assert not page.advanced_toggle.isChecked() and page.advanced_panel.isHidden()
        assert not page.display_floor.isVisible()
        assert page.cloud.isVisible() and page.contours.isVisible() and page.labels.isVisible()
        assert page.opacity.isVisible() and page.generate.isVisible()
        assert page.generation_progress.parentWidget() is not page._controls_scroll.widget()
        assert page.generation_progress.minimum()==0 and page.generation_progress.maximum()==100
        assert page.generation_stage.isVisible() and page.generation_percent.isVisible()
        page.advanced_toggle.click();app.processEvents()
        assert page.advanced_panel.isVisible()
        assert page.auto.isVisible() and page.initial.isVisible() and page.maximum.isVisible() and page.nodes.isVisible()
        assert '不会改变上游扩散计算域' in page.budget.text()

@pytest.mark.parametrize('size',[(1366,768),(1920,1080)])
def test_generation_row_stays_below_map_and_visible_for_all_three_pages(case,app,size):
    c=case;w=c.w;w.resize(*size);w.show();w.navigate(6);f=w.results_framework;f.tabs.setCurrentIndex(2);app.processEvents()
    pages=[]
    for index in range(3):
        f.fire_tabs.setCurrentIndex(index);app.processEvents()
        page=(f.jet_page,f.fireball_page,f.vce_page)[index];pages.append(page)
        assert page.generation_stage.isVisible() and page.generation_progress.isVisible()
        assert page.generation_percent.isVisible() and page.cancel_generation_button.isVisible()
        assert page.generation_progress.height()<=22
        assert page.generation_progress.geometry().top()>=page.position.geometry().bottom()
        assert page.generation_progress.geometry().bottom()<page.height()
        assert page._controls_scroll.horizontalScrollBar().maximum()==0
    assert len({page.generation_progress.height() for page in pages})==1

def test_lazy_page_worker_render_reentry_reset(case,app,monkeypatch):
    c=case;w=c.w;f=w.results_framework
    assert f.jet_page is None
    w.show();w.navigate(6);f.tabs.setCurrentIndex(2);app.processEvents();p=f.jet_page
    assert p.request is not None and p.field is None and p.generate.isEnabled()
    p.nodes.setValue(11)
    loop=QEventLoop();deadline=QTimer();deadline.setSingleShot(True);deadline.timeout.connect(loop.quit)
    p.start();worker=p.worker;p.start();assert p.worker is worker
    worker.finished.connect(loop.quit);deadline.start(15000);loop.exec();deadline.stop();app.processEvents()
    assert not worker.isRunning() and p.field is not None
    assert p.generation_progress.value()==100 and p.generation_stage.text()=='生成完成'
    assert '未知或不适用 1 点' in p.budget.text() and '0 m' in p.notice.text()
    p.draw(reset=True);p.canvas.draw()
    assert len(p.fig.axes)==2 and p.ax.images[0].get_extent()==list(c.context.frame.extent)
    assert sum('kW/m²' in t.get_text() for t in p.ax.texts)>=3
    original=p.field['values_kw_m2'].copy();p.cloud.setChecked(False);p.contours.setChecked(False);p.labels.setChecked(False)
    np.testing.assert_equal(original,p.field['values_kw_m2'])
    monkeypatch.setattr(p.reader,'load',lambda *a:pytest.fail('unchanged tab must not reread'))
    f.tabs.setCurrentIndex(3);f.tabs.setCurrentIndex(2);assert p.field is not None
    f.reset();assert p.context is None and p.field is None and p.results.count()==0

def test_worker_failure_and_cancel_are_not_reported_as_complete(case,app,monkeypatch):
    import threading
    c=case;w=c.w;w.show();w.navigate(6);w.results_framework.tabs.setCurrentIndex(2);app.processEvents();p=w.results_framework.jet_page
    p.nodes.setValue(11)
    monkeypatch.setattr(p.store,'generate',lambda *a,**k:(_ for _ in ()).throw(ValueError('定向生成失败')))
    p.start();worker=p.worker
    loop=QEventLoop();worker.finished.connect(loop.quit);QTimer.singleShot(15000,loop.quit);loop.exec();app.processEvents()
    assert p.generation_progress.value()<100 and '失败' in p.generation_stage.text()
    p.reload(force=True);gate=threading.Event()
    def cancellable(task,context,settings,progress,cancel_check):
        progress(dict(stage='正在计算场值',percent=37,phase='evaluate',completed=1,total=10))
        while not cancel_check():gate.wait(.01)
        raise InterruptedError('用户取消了空间场生成。')
    monkeypatch.setattr(p.store,'generate',cancellable)
    p.start();worker=p.worker
    ready=QEventLoop();deadline=QTimer();deadline.setSingleShot(True);deadline.timeout.connect(ready.quit);deadline.start(100);ready.exec();deadline.stop()
    p.cancel_generation();loop=QEventLoop();worker.finished.connect(loop.quit);QTimer.singleShot(15000,loop.quit);loop.exec();app.processEvents()
    assert p.generation_progress.value()<100 and p.generation_stage.text()=='已取消'

def test_late_completion_after_project_reset_does_not_populate(case,app,monkeypatch):
    import threading
    c=case;w=c.w;w.show();w.navigate(6);w.results_framework.tabs.setCurrentIndex(2);app.processEvents()
    p=w.results_framework.jet_page;gate=threading.Event()
    def delayed(*args):
        assert gate.wait(10)
        return {'obsolete':True}
    monkeypatch.setattr(p.store,'generate',delayed)
    p.start();worker=p.worker
    w.session.create('另一隔离项目');w.reset_context()
    gate.set();loop=QEventLoop();worker.finished.connect(loop.quit)
    timeout=QTimer();timeout.setSingleShot(True);timeout.timeout.connect(loop.quit);timeout.start(15000)
    if worker.isRunning():loop.exec()
    timeout.stop();app.processEvents()
    assert not worker.isRunning() and p.field is None and p.request is None and p.results.count()==0
    assert not p.generate.isEnabled()
