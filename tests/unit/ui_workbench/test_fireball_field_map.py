"""V125 fireball geometry/display regression; no independent physics claim."""
from dataclasses import replace
import importlib.util
import math
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pytest
from PySide6.QtCore import QEvent, QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
from leak_risk_desktop.jet_field import FieldSettings
from leak_risk_desktop.fireball_field import FireballFieldStore
from leak_risk_desktop.trial_service import TrialRuns, raw, sha, loads
from leak_risk_desktop.m6_gis_data import M1SpatialReader
from modules.module4_fire_explosion.fireball import fireball_heat_flux_kw_m2

spec=importlib.util.spec_from_file_location('fireball_helpers',Path(__file__).with_name('test_fire_linked_controls.py'))
h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)

@pytest.fixture(scope='session')
def app():return QApplication.instance() or QApplication([])

@pytest.fixture
def case(tmp_path,app):
    w,path,a,*_=h.sources._build_project(tmp_path,app)
    w.scenarios.dirty=False;w.navigate(4);p=w.fire_page;p.reload();h.fill(p,'fireball')
    body=p.prepare_body();runs=w.trial_runs()
    task=runs.submit('m4','fireball',body['inputs'],body['options'],body['metadata']);runs.execute(task)
    assert runs.read(task)[1]['status']=='succeeded'
    reader=M1SpatialReader(w.session);context=reader.load(reader.list_regions()[0][0])
    yield SimpleNamespace(w=w,path=path,task=task,runs=runs,context=context,store=FireballFieldStore(runs),body=body)
    for worker in w.trial_workers:assert worker.wait(15000)
    h.sources._close(w,app);w.deleteLater();app.sendPostedEvents(None,QEvent.Type.DeferredDelete)

def settings(**kw):return replace(FieldSettings(nodes_per_axis=11,max_half_width_m=5000),**kw)

def test_field_horizontal_distance_kernel_and_native_unchanged(case):
    c=case;before={p.name:sha(p.read_bytes()) for p in (c.runs.root/c.task).iterdir() if p.is_file()}
    f=c.store.generate(c.task,c.context,settings())
    _,snap,res,_=c.store.verify(c.task,c.context)
    for i,j in ((0,0),(3,2),(5,5),(5,8),(10,5)):
        r=math.hypot(f['x_m'][j]-snap.source_x_m,f['y_m'][i]-snap.source_y_m)
        direct=fireball_heat_flux_kw_m2(r,res.fireball_center_height_m,res.maximum_diameter_m,
            res.surface_emissive_power_kw_m2,res.water_vapor_partial_pressure_pa)
        assert f['values_kw_m2'][i,j]==pytest.approx(direct,rel=1e-12,abs=1e-12)
    assert f['values_kw_m2'][5,5]>0 and np.isfinite(f['values_kw_m2']).all()
    assert f['center_height_m']==f['diameter_m']>0 and f['duration_s']==res.duration_s
    assert f['publication']['dataset']['unit']=='W/m²'
    assert f['values_kw_m2'][5,8]==pytest.approx(f['values_kw_m2'][8,5],rel=1e-12)
    assert before=={p.name:sha(p.read_bytes()) for p in (c.runs.root/c.task).iterdir() if p.is_file()}

def test_document_equations_separately_evaluated_and_existing_reference(case):
    # Independent arithmetic of project M4 V1.0 §火球; NOT independent observations.
    c=case;s=settings(automatic=False,initial_half_width_m=1000)
    f=c.store.generate(c.task,c.context,s);v=c.body['inputs'];m=v['participating_mass_kg']
    d=6.48*m**.325;t=.852*m**.26;tc=v['ambient_temperature_k']-273.15
    pw=v['relative_humidity_percent']/100*610.94*math.exp(17.625*tc/(243.04+tc))
    net=v['heat_of_combustion_kj_kg']-v['vaporization_heat_kj_kg']-v['liquid_cp_kj_kg_k']*v['flame_ambient_delta_t_k']
    sep=net*m*(.00325*v['source_absolute_pressure_pa_a']**.32)/(math.pi*d*d*t)
    assert d==pytest.approx(577.5,abs=.2) and t==pytest.approx(30.94,abs=.03)
    for i,j in ((5,5),(5,10),(0,0)):
        r=math.hypot(f['x_m'][j]-v['source_x_m'],f['y_m'][i]-v['source_y_m'])
        product=pw*(math.sqrt(d*d+r*r)-d/2)
        a,b=(1.53,-.06) if product<1e4 else (2.02,-.09) if product<1e5 else (2.85,-.12)
        expected=sep*d*d/(4*(d*d+r*r))*a*product**b
        assert f['values_kw_m2'][i,j]==pytest.approx(expected,rel=1e-12,abs=1e-12)

def test_auto_manual_and_expansion_limits(case):
    c=case;f=c.store.generate(c.task,c.context,settings(initial_half_width_m=100))
    assert len(f['history'])>1 and f['boundary']['status']=='sampled_boundaries_clear'
    for s in (settings(max_half_width_m=100),settings(automatic=False,initial_half_width_m=100),
              settings(initial_half_width_m=100,max_expansions=0)):
        f=c.store.generate(c.task,c.context,s)
        assert len(f['history'])==1 and f['boundary']['status']=='possibly_truncated'

def test_invalid_evaluation_remains_unknown_not_zero(case,monkeypatch):
    from modules.module4_fire_explosion import publication
    original=publication.fireball_heat_flux_kw_m2
    monkeypatch.setattr(publication,'fireball_heat_flux_kw_m2',lambda r,*a:float('nan') if r==0 else original(r,*a))
    f=case.store.generate(case.task,case.context,settings())
    assert np.isnan(f['values_kw_m2'][5,5])
    assert f['publication']['dataset']['values'][60]['value'] is None
    assert f['boundary']['unknown_boundary_nodes']==0

@pytest.mark.parametrize('change',['height','source_height','model','region','project','map','result','derived'])
def test_mismatch_or_unsupported_refused(case,change):
    c=case;s=settings();f=c.store.generate(c.task,c.context,s);context=c.context
    if change=='height':s=settings(evaluation_height_m=1.5)
    elif change in ('source_height','model'):
        req,_,_,_=c.store.verify(c.task,c.context);req=loads(raw(req).decode())
        if change=='source_height':
            req['inputs']['source_z_m']=1.;req['metadata']['well_adoption']['final_xyz_m'][2]=1.
        else:req['model']='jet_fire'
        c.runs.read=lambda t:(req,{'status':'succeeded'})
    elif change=='region':context=replace(context,version=999)
    elif change=='project':c.runs.owner='another'
    elif change=='map':Path(context.map_path).write_bytes(b'changed')
    elif change=='result':(c.runs.root/c.task/'result.json').write_bytes(b'{}')
    else:Path(f['path']).write_bytes(b'{"body":{},"sha256":"wrong"}')
    with pytest.raises((ValueError,KeyError)):c.store.load(c.task,context,s)

def test_read_restart_cache_and_settings_invalidation_zero_evaluation(case,monkeypatch):
    c=case;s=settings();f=c.store.generate(c.task,c.context,s);c.store.remember_settings(c.task,c.context,s)
    from modules.module4_fire_explosion import publication
    monkeypatch.setattr(publication,'publish_m4_effect_field',lambda *a,**k:pytest.fail('read must not evaluate'))
    for store in (c.store,FireballFieldStore(TrialRuns(c.path))):
        assert store.selected_settings(c.task,c.context)==s
        np.testing.assert_equal(store.generate(c.task,c.context,s)['values_kw_m2'],f['values_kw_m2'])
        assert store.load(c.task,c.context,settings(nodes_per_axis=13)) is None

def test_old_result_without_map_binding_is_not_guessed_into_new_map(case):
    c=case;req,state=c.runs.read(c.task);req=loads(raw(req).decode())
    req['metadata'].pop('well_adoption');c.runs.read=lambda t:(req,state)
    with pytest.raises(ValueError):c.store.verify(c.task,c.context)
    w=c.w;w.navigate(6);f=w.results_framework;f.tabs.setCurrentIndex(2)
    assert [f.fire_tabs.tabText(i) for i in range(f.fire_tabs.count())]==[
        '喷射火地面场','火球地面场','VCE超压地面场']

def wait_worker(worker,app):
    loop=QEventLoop();deadline=QTimer();deadline.setSingleShot(True);deadline.timeout.connect(loop.quit)
    worker.finished.connect(loop.quit);deadline.start(15000)
    if worker.isRunning():loop.exec()
    deadline.stop();app.processEvents();assert not worker.isRunning()

def test_lazy_fireball_worker_map_labels_and_reentry(case,app,monkeypatch):
    c=case;w=c.w;f=w.results_framework;assert f.fireball_page is None
    w.show();w.navigate(6);f.tabs.setCurrentIndex(2);app.processEvents()
    assert f.fireball_page is None # hidden page creates neither reader nor canvas
    f.fire_tabs.setCurrentIndex(1);app.processEvents();p=f.fireball_page
    assert p.request is not None and p.field is None
    p.nodes.setValue(11);p.start();worker=p.worker;p.start();assert p.worker is worker
    wait_worker(worker,app);assert p.field is not None and '未知或不适用 0 点' in p.budget.text()
    assert '球心高度' in p.detail.text() and '持续时间' in p.detail.text()
    _,_,native,_=c.store.verify(c.task,c.context)
    assert p.summary_values['minor'].text()==p._shown(native.minor_injury_horizontal_radius_m,'m')
    assert p.summary_values['severe'].text()==p._shown(native.severe_injury_horizontal_radius_m,'m')
    assert p.summary_values['fatal'].text()==p._shown(native.fatality_horizontal_radius_m,'m')
    assert '事故位置投影' in p.summary_values['minor'].toolTip()
    p.draw(reset=True);p.canvas.draw();assert len(p.fig.axes)==2
    assert p.ax.images[0].get_extent()==list(c.context.frame.extent)
    assert any('事故位置' in t.get_text() for t in p.ax.texts)
    # Map-only display must not label thresholds whose contours lie outside
    # this fixture's basemap. Only one threshold intersects this map.
    labels=[t for t in p.ax.texts if 'kW/m²' in t.get_text()]
    assert len(labels)==1
    for text in labels:
        x,y=text.get_position();frame=c.context.frame
        assert frame.xmin<=x<=frame.xmax and frame.ymin<=y<=frame.ymax
        assert text.get_clip_on() and text.get_clip_path() is not None
    before=p.field['values_kw_m2'].copy();p.labels.setChecked(False);p.cloud.setChecked(False);p.opacity.setValue(70)
    np.testing.assert_equal(before,p.field['values_kw_m2'])
    monkeypatch.setattr(p.reader,'load',lambda *a:pytest.fail('unchanged tab must not reread'))
    f.fire_tabs.setCurrentIndex(0);f.fire_tabs.setCurrentIndex(1);assert p.field is not None
    f.reset();assert p.field is None and p.context is None and p.request is None

def test_new_result_refresh_and_late_project_callback(case,app,monkeypatch):
    import threading
    c=case;w=c.w;w.show();w.navigate(6);f=w.results_framework;f.tabs.setCurrentIndex(2);f.fire_tabs.setCurrentIndex(1)
    p=f.fireball_page;assert p.results.count()==1
    body=loads(raw(c.body).decode());body['inputs']['participating_mass_kg']=900000.
    task=c.runs.submit('m4','fireball',body['inputs'],body['options'],body['metadata']);c.runs.execute(task)
    # The current-result picker exposes the latest revision, not two copies
    # of the same scene. Both immutable tasks remain in TrialRuns history.
    p.reload(force=True);assert p.results.count()==1 and p.results.currentData()==task
    gate=threading.Event()
    def delayed(*a):
        assert gate.wait(10)
        return {'obsolete':True}
    monkeypatch.setattr(p.store,'generate',delayed);p.start();worker=p.worker
    w.session.create('新项目');w.reset_context();gate.set();wait_worker(worker,app)
    assert p.field is None and p.request is None and p.results.count()==0 and not p.generate.isEnabled()
