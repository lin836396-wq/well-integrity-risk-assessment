"""Internal lane checks with actual frozen calculations, not engineering validation."""
import importlib.util
import json
from pathlib import Path
import pytest
from PySide6.QtWidgets import QApplication
from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.trial_service import TrialRuns
from leak_risk_desktop.scenario_workspace import APP


def test_atomic_state_uses_short_exclusive_file_and_preserves_previous(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from leak_risk_desktop import trial_service
    destination = tmp_path / 'state.json'
    destination.write_text('original', encoding='utf-8')
    collision = tmp_path / '~aaaaaaaaaaaa.tmp'
    collision.write_text('other writer', encoding='utf-8')
    ids = iter(('a' * 32, 'b' * 32, 'c' * 32))
    monkeypatch.setattr(trial_service, 'uuid4', lambda: SimpleNamespace(hex=next(ids)))
    trial_service.atomic(destination, {'状态': '完成'})
    assert json.loads(destination.read_bytes()) == {'状态': '完成'}
    with pytest.raises(ValueError):
        trial_service.atomic(destination, {'invalid': float('nan')})
    assert set(tmp_path.iterdir()) == {destination, collision}
    assert collision.read_text('utf-8') == 'other writer'
    assert json.loads(destination.read_bytes()) == {'状态': '完成'}


def test_atomic_state_does_not_retry_permission_denied(tmp_path, monkeypatch):
    from leak_risk_desktop import trial_service
    attempts = []
    def forbidden(path, *args, **kwargs):
        attempts.append(path)
        raise PermissionError('read-only task directory')
    monkeypatch.setattr(Path, 'open', forbidden)
    with pytest.raises(PermissionError):
        trial_service.atomic(tmp_path / 'state.json', {})
    assert len(attempts) == 1

def helper(path,name):
    spec=importlib.util.spec_from_file_location(name,path);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod

HERE=Path(__file__).parent
sources=helper(HERE/'test_ui_m2_scene_sources.py','trial_source_helpers')
sources.M1AggregateMainWindow=TrialMainWindow
parameters=helper(HERE/'test_ui_p1_scenarios.py','trial_parameter_helpers').parameters
ROOT=HERE.parents[3]
m4=helper(ROOT/'02_软件源代码/tests/integration/module4_module5/conftest.py','trial_m4_helpers')

@pytest.fixture(scope='session')
def app():return QApplication.instance() or QApplication([])

@pytest.fixture
def ctx(tmp_path,app):
    w,path,region,*_=sources._build_project(tmp_path,app)
    yield w,path,region
    sources._close(w,app)

def prepare(w):
    from leak_risk_desktop.scenario_workspace import STEADY
    p=w.scenarios;p.name.setText('内测北风稳态');sources._select_sources(p);p.collect()
    values=parameters(STEADY);values.update(dict(p.doc.scenario.model_parameters.values))
    values.update(grid_dx_m=25.,grid_dy_m=25.,eval_height_m=0.)
    p.doc=p.api.edit(p.doc,parameters=values);check=p.api.validate(p.doc)
    for warning in check.report['warnings']:
        if warning['requires_confirmation']:p.doc=p.api.confirm(p.doc,warning['code'],True)
    check=p.api.validate(p.doc)
    assert check.can_snapshot,json.dumps(check.report,ensure_ascii=False)
    p.api.persist(p.doc);ref=p.api.persist(p.doc,snapshot=True)
    p.dirty=False
    return ref

def test_m1_m2_steady_real_compute_restart_readonly_export(ctx,app,monkeypatch,tmp_path):
    w,path,region=ctx;ref=prepare(w);runs=TrialRuns(path)
    task=runs.submit_scenario(ref);r,s=runs.execute(task)
    assert s['status']=='succeeded',s
    result=json.loads((runs.root/task/'result.json').read_text(encoding='utf8'))
    assert len(result['payload']['x_global_m'][0])==41
    assert len(result['payload']['x_global_m'])==21
    assert runs.dataset(task).quality_status=='SCREENING_ONLY'
    import modules.module3_dispersion.router as router
    monkeypatch.setattr(router,'route_module3',lambda *a,**k:pytest.fail('read must not solve'))
    monkeypatch.setattr('modules.module4_fire_explosion.publication.publish_m4_effect_field',lambda *a,**k:pytest.fail('read must not publish'))
    monkeypatch.setattr('modules.module5_risk.service.calculate_risk',lambda *a,**k:pytest.fail('read must not recalculate risk'))
    monkeypatch.setattr('services.module3_vce_adapter.run_steady_gaussian_vce_link',lambda *a,**k:pytest.fail('read must not link'))
    again=TrialRuns(path);assert again.views(task)
    w.navigate(6);w.trial_results.reload();w.trial_results.export_to(tmp_path/'export')
    assert list((tmp_path/'export').rglob('*.png'))
    w.trial_results.reload();w.trial_results.show_view()
    assert not w.trial_results.image.pixmap().isNull()
    assert '不能查看' not in w.trial_results.note.text()
    assert w.trial_results.layer_controls['base_map'][0].isEnabled()
    assert w.trial_results.layer_controls['boundary'][0].isEnabled()
    assert w.trial_results.layer_controls['wells'][0].isEnabled()
    assert w.trial_results.layer_controls['source'][0].isEnabled()
    assert w.trial_results.layer_controls['result'][0].isEnabled()
    assert w.trial_results._map_state['frame'].extent==(0.,1000.,0.,500.)

def test_m6_spatial_layers_include_saved_population_and_target(ctx):
    from leak_risk_desktop.m1_population import PopulationTargetManager
    from modules.module1_basic_data.population_targets import LocalGeometry,LocalPoint
    w,path,region=ctx;manager=PopulationTargetManager(w.session)
    manager.save_population(region_id=region.aggregate_id,region_version=region.version,name='测试人口区',
        geometry=LocalGeometry(shape='rectangle',points=tuple(LocalPoint(x_m=x,y_m=y) for x,y in ((50.,50.),(250.,50.),(250.,150.),(50.,150.)))),
        maximum_people=20,data_source='软件展示测试')
    manager.save_target(region_id=region.aggregate_id,region_version=region.version,name='测试敏感目标',
        geometry=LocalGeometry(shape='point',points=(LocalPoint(x_m=300.,y_m=200.),)),category='重要防护目标',
        evaluation_height_m=1.5,population_inclusion='not_included_separate',data_source='软件展示测试')
    runs=TrialRuns(path);task=runs.submit_scenario(prepare(w));_,state=runs.execute(task);assert state['status']=='succeeded',state
    w.navigate(6);w.trial_results.reload();w.trial_results.show_view()
    assert w.trial_results.layer_controls['population'][0].isEnabled()
    assert w.trial_results.layer_controls['targets'][0].isEnabled()
    assert len(w.trial_results._map_state['context']['populations'])==1
    assert len(w.trial_results._map_state['context']['targets'])==1

@pytest.mark.parametrize('kind',['jet_fire','fireball','vce'])
def test_real_m4_publication_risk_display(ctx,kind):
    from leak_risk_desktop.trial_risk import make_risk_request
    w,path,region=ctx;runs=TrialRuns(path);s,c,g=m4.inputs(kind)
    meta=dict(name='内测'+kind,region_id=region.aggregate_id,region_version=region.version,crs=g.crs_definition)
    task=runs.submit('m4',kind,s.model_dump(mode='json'),dict(grid=g.model_dump(mode='json')),meta)
    _,state=runs.execute(task);assert state['status']=='succeeded',state
    q=make_risk_request(runs,task,frequency=1e-4,probability=1.,residual=0.,basis='软件测试值，非工程推荐',confirm_test=True)
    risk=runs.submit('m5','risk_v13',q.model_dump(mode='json'),metadata=meta)
    _,state=runs.execute(risk);assert state['status']=='succeeded',state
    output=json.loads((runs.root/risk/'result.json').read_text(encoding='utf8'))
    assert output['quality_status']!='FORMAL'
    assert runs.views(risk)

def test_invalid_request_and_artifact_fail_closed(ctx):
    w,path,_=ctx;runs=TrialRuns(path)
    with pytest.raises(ValueError):runs.submit('m3','unknown',{})
    task=runs.submit('m4','vce',{})
    _,s=runs.execute(task);assert s['status']=='failed'
    with pytest.raises(ValueError):runs.views(task)

def test_population_real_ir_fn_and_unknown_not_zero(ctx):
    from leak_risk_desktop.trial_risk import make_risk_request
    from leak_risk_desktop.m1_population import PopulationTargetManager
    from modules.module1_basic_data.population_targets import LocalGeometry,LocalPoint
    w,path,region=ctx;runs=TrialRuns(path);s,c,g=m4.inputs('jet_fire')
    pop=PopulationTargetManager(w.session).save_population(region_id=region.aggregate_id,region_version=region.version,
        name='内测人口范围',geometry=LocalGeometry(shape='rectangle',points=tuple(LocalPoint(x_m=x,y_m=y) for x,y in [(0.,0.),(1000.,0.),(1000.,500.),(0.,500.)])),
        maximum_people=20,data_source='人为软件测试输入，不代表工程资料')
    task=runs.submit('m4','jet_fire',s.model_dump(mode='json'),dict(grid=g.model_dump(mode='json')))
    _,st=runs.execute(task);assert st['status']=='succeeded',st
    q=make_risk_request(runs,task,frequency=1e-4,probability=.5,residual=.5,basis='软件测试值',confirm_test=True,population_record=pop,
        allocations={p.point_id:10. for p in g.points})
    task=runs.submit('m5','risk_v13',q.model_dump(mode='json'));_,st=runs.execute(task)
    assert st['status']=='succeeded',st
    assert {v.display_id for v in runs.views(task)}=={'D5I','D5S'}

def test_actual_dynamic_exact_frames_and_tampered_readback(ctx):
    from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
    w,path,_=ctx;runs=TrialRuns(path)
    base=ROOT/'04_计算与测试结果/34_高斯有限持续烟羽资源导出与内部验收_V0.1'
    d=json.loads((base/'验收输入快照.json').read_text(encoding='utf8'))
    budget=json.loads((base/'外部资源预算.json').read_text(encoding='utf8'))
    task=runs.submit('m3','gaussian_transient_plume_v0.1',d,dict(resource_budget=budget,max_frames=100,max_concentration_values=1000000))
    _,st=runs.execute(task);assert st['status']=='succeeded',st
    views=runs.views(task);assert len([v for v in views if v.display_id=='D31'])==16
    for v in views:
        if v.display_id=='D31':assert len(v.samples)==289
    (runs.root/task/'result.json').write_text('{}',encoding='utf8')
    assert TrialRuns(path).read(task)[1]['status']=='unavailable'
    with pytest.raises(ValueError):TrialRuns(path).views(task)

def test_controlled_duplicate_and_failed_restart(ctx):
    from leak_risk_desktop.trial_service import SCHEDULED
    w,path,_=ctx;runs=TrialRuns(path);task=runs.submit('m4','vce',{})
    with pytest.raises(ValueError,match='相同'):runs.submit('m4','vce',{})
    SCHEDULED.discard(str(runs.root/task))
    assert TrialRuns(path).read(task)[1]['status']=='interrupted'
    assert runs.submit('m4','vce',{})!=task

def test_frozen_steady_vce_link_display(ctx):
    w,path,_=ctx;runs=TrialRuns(path)
    links=helper(ROOT/'02_软件源代码/tests/integration/module3_module4/test_steady_gaussian_vce_link.py','trial_link_helpers')
    snapshot=links.linked_snapshot()
    task=runs.submit('m3','gaussian_briggs_v1.1',snapshot.model_dump(mode='json'))
    _,state=runs.execute(task);assert state['status']=='succeeded',state
    result=json.loads((runs.root/task/'result.json').read_text(encoding='utf8'))['payload']
    opts=dict(explosion_source_id='software-test',explosion_source_x_m=10.,explosion_source_y_m=0.,explosion_source_z_m=0.,r0=10)
    task=runs.submit('link','steady_vce',dict(snapshot=snapshot.model_dump(mode='json'),result=result),opts)
    _,state=runs.execute(task);assert state['status']=='succeeded',state
    data=json.loads((runs.root/task/'result.json').read_text(encoding='utf8'))
    assert data['summary']['total_flammable_volume_m3']==pytest.approx(246.5135341577818,rel=0,abs=1e-10)
    assert {v.display_id for v in runs.views(task)}=={'D34','D4'}

def test_lock_write_failure_does_not_solve(ctx,monkeypatch):
    w,path,_=ctx;runs=TrialRuns(path);task=runs.submit('m4','vce',{})
    original=Path.open
    def fail(self,*a,**kw):
        if self.name=='execution.lock':raise PermissionError('injected no write')
        return original(self,*a,**kw)
    monkeypatch.setattr(Path,'open',fail)
    monkeypatch.setattr(runs,'_compute',lambda *a:pytest.fail('must not solve'))
    assert runs.execute(task)[1]['status']=='failed'

def test_cross_project_fields_and_requests_do_not_leak(ctx,tmp_path):
    w,path,_=ctx;runs=TrialRuns(path);task=runs.submit('m4','vce',{})
    w.fire_page.name.setText('旧项目');w.risk_page.frequency_fields['frequency'].setText('.01')
    w.scenarios.dirty=False;w.session.create('另一个项目');w.session.save(tmp_path/'other.json');w.reset_context()
    assert not w.fire_page.name.text() and not w.risk_page.frequency_fields['frequency'].text()
    assert w.trial_runs().list()==[]
    with pytest.raises(OSError):w.trial_runs().read(task)

def test_ui_confirmation_cannot_approve_toxic_exposure(ctx):
    from leak_risk_desktop.trial_risk import make_risk_request
    w,path,_=ctx;runs=TrialRuns(path);task=runs.submit_scenario(prepare(w));_,st=runs.execute(task)
    assert st['status']=='succeeded'
    with pytest.raises(ValueError,match='实际审核'):
        make_risk_request(runs,task,frequency=1e-4,probability=1.,residual=0.,basis='测试不是审核',
            confirm_test=True,exposure_s=60.,concentration_min=0.,concentration_max=1e6)
