"""Small frozen-result checks, including real Qt controls. No consequence solver."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from modules.module5_risk.independent_grid import RiskGridConfig
from modules.module5_risk.phase2_contracts import ScenarioFatalitiesV13
from modules.module5_risk.phase2_policy import build_fn_v13
from leak_risk_desktop.saved_risk_overlay import SavedRisk, combine


def saved(task='a', rate=.001, n=2):
    grid = RiskGridConfig(grid_id='g', revision=1, project_id='p', region_id='r',
        region_version=1, crs_definition='local', xmin=0, xmax=20, ymin=0, ymax=10,
        dx=10, dy=10, height_m=0, confirmed=True)
    death = ScenarioFatalitiesV13(scenario_id=task, physical_event_id=task,
        annual_frequency=rate, expected_fatalities=float(n), population_in_scope=10,
        fn_integer_fatalities=n, fn_strategy='ceil_after_scenario_total', quality_status='SCREENING_ONLY',
        population_contributions=[dict(population_cell_id='people', population_membership_id='people',
            population_count=10, mean_death_probability=n/10, expected_fatalities=float(n),
            source_record_id='population-v1', spatial_mapping_record_id='mapping')])
    return SavedRisk(task, '任务'+task, grid,
        [dict(parent=task, weather=(1., 0., 'D'), case='source_conditions', batch=None,
              origin=task, kind='vce', sid=task, source=task, frequency=rate*4,
              probability=.25, annual=rate,
              factors=dict(weather_probability=1., wind_probability=1., immediate_probability=.5, delayed_probability=.5))],
        {'cell:0:0': rate*.2, 'cell:0:1':rate*.5},
        {'cell:0:0':(5.,5.,0.), 'cell:0:1':(15.,5.,0.)}, (death,), 'population-v1')


def test_single_and_two_saved_results():
    a, b = saved(), saved('b', .002, 5)
    one = combine([a])
    assert one['values'] == a.values
    assert one['fn'] == build_fn_v13(a.fatalities)
    two = combine([a,b])
    assert list(two['values'].values()) == pytest.approx([.0006,.0015])
    assert [p.exceedance_frequency_a_inv for p in two['fn'][:6]] == pytest.approx([.003,.003,.002,.002,.002,0])


def test_underflow_leaf_preserves_frequency_in_saved_overlay_and_plot():
    from dataclasses import asdict
    from leak_risk_desktop.saved_risk_overlay_store import OverlayResult
    from leak_risk_desktop.saved_risk_overlay_results import saved_fn_steps

    tiny = saved('tiny', .001, 0)
    leaf = tiny.fatalities[0].model_dump()
    leaf.update(expected_fatalities_underflow=True, fn_integer_fatalities=1,
                underflow_evidence=(('people', 'cell:0:0'),))
    tiny.fatalities = (ScenarioFatalitiesV13.model_validate(leaf),)
    rows = [tiny, saved('zero', .004, 0), saved('larger', .002, 2)]
    result = combine(rows)
    assert result['fn'][0].included_scenario_ids == ('larger', 'tiny')
    assert [p.exceedance_frequency_a_inv for p in result['fn'][:3]] == [.003, .002, 0.]
    packed = OverlayResult(project_id='p', calculation_run_id='overlay', input_sha256='a'*64,
                           status='succeeded', **{**result, 'rows': [asdict(row) for row in rows]})
    opened = OverlayResult.model_validate_json(packed.model_dump_json())
    assert opened.rows[0].fatalities[0].underflow_evidence == (('people', 'cell:0:0'),)
    assert not opened.rows[1].fatalities[0].expected_fatalities_underflow
    assert saved_fn_steps(opened.fn, opened.rows) == [(1, .003), (2, .002)]


def test_duplicate_leaf_and_weather_bundle():
    a, b = saved(), saved('b')
    b.leaves = deepcopy(a.leaves)
    with pytest.raises(ValueError, match='任务a 与 任务b.*重复事故分支'):
        combine([a,b])
    with pytest.raises(ValueError, match='至少'):
        combine([])


def test_independent_figure_gates():
    a, b = saved(), saved('b')
    b.grid = b.grid.model_copy(update={'height_m':1})
    assert combine([a,b])['values'] is None
    assert combine([a,b])['fn'] is not None
    b = saved('b')
    b.social_issue = '分支死亡人数未知'
    assert combine([a,b])['fn'] is None
    assert combine([a,b])['values'] is not None
    b = saved('b')
    b.population = 'population-v2'
    assert combine([a,b])['values'] is not None
    assert combine([a,b])['fn'] is not None
    b = saved('b')
    b.values['cell:0:0'] = None
    assert combine([a,b])['values'] is None
    assert combine([a,b])['fn'] is not None


def test_mutually_exclusive_ignition_and_mismatch():
    a, b = saved(), saved('b')
    b.leaves[0].update(parent='a', origin='a', kind='toxic_dispersion')
    b.leaves[0]['factors'].pop('delayed_probability')
    b.leaves[0]['factors']['conditional_delayed_probability'] = .5
    assert combine([a,b])['branches'] == 2
    b.leaves[0]['factors']['conditional_delayed_probability'] = .8
    assert combine([a,b])['values'] is not None
    a.leaves[0]['kind'] = 'jet_fire'
    b.leaves[0]['kind'] = 'fireball'
    assert combine([a,b])['fn'] is not None


def test_unbound_parent_and_unknown_social():
    a,b=saved(),saved('b')
    b.leaves[0]['parent_verified']=False
    assert combine([a,b])['values'] is not None
    assert combine([b])['values']==b.values


def test_persisted_overlay_and_readonly_display(tmp_path, monkeypatch):
    from overlay_acceptance_fixture import create
    from leak_risk_desktop.trial_service import TrialRuns
    from leak_risk_desktop.saved_risk_overlay import candidates
    from leak_risk_desktop.saved_risk_overlay_store import submit_overlay, load_overlay, overlay_rows
    project = create(tmp_path/'case')
    runs = TrialRuns(project)
    tasks = [r.task for r in candidates(runs)]
    task = submit_overlay(runs, tasks)
    output = load_overlay(TrialRuns(project), task)
    assert list(output['values'].values()) == pytest.approx([.0006, .0015])
    assert [p.exceedance_frequency_a_inv for p in output['fn'][:6]] == pytest.approx([.003,.003,.002,.002,.002,0])
    assert output['branches'] == 2 and len(output['source_bindings']) == 2
    assert {r.task for r in candidates(runs)} == set(tasks)
    assert submit_overlay(runs, list(reversed(tasks))) != task
    assert len(overlay_rows(runs)) == 1
    assert load_overlay(runs, task)["values"] == output["values"]
    monkeypatch.setattr(runs, '_compute', lambda *a, **k: pytest.fail('M6 must not calculate'))
    monkeypatch.setattr('leak_risk_desktop.saved_risk_overlay.combine', lambda *a: pytest.fail('M6 must not aggregate'))
    monkeypatch.setattr('modules.module5_risk.phase2_policy.build_fn_v13', lambda *a: pytest.fail('M6 must not rebuild FN'))
    assert load_overlay(runs, task)['values'] == output['values']
    result = runs.root/task/'result.json'
    result.write_text(result.read_text(encoding='utf-8')+' ', encoding='utf-8')
    with pytest.raises(ValueError, match='不可用'):
        load_overlay(runs, task)


def test_latest_catalogue_excludes_aggregate(monkeypatch):
    from leak_risk_desktop import saved_risk_overlay as service
    from leak_risk_desktop.latest_results import daily_rows
    def request(stamp, metadata=None):
        return dict(created_at=stamp, workspace_id='p', kind='m5', model='risk_v14',
            inputs=dict(independent_grid=dict(region_id='r', grid_id='g'),
                        base=dict(selected_scenario_ids=['s'], scenarios=[dict(scenario_id='s', consequence_type='vce')])),
            metadata=metadata or {})
    runs = SimpleNamespace(list=lambda: [('old',request('1'),{}), ('new',request('2'),{}),
        ('overlay',request('3',{'saved_risk_overlay':True}),{})])
    # Aggregates use their own model/identity when persisted in a future version.
    monkeypatch.setattr(service, 'daily_rows', lambda runs: [('new',request('2'),{'status':'succeeded'}),
        ('overlay',request('3',{'saved_risk_overlay':True}),{'status':'succeeded'}),
        ('running',request('4'),{'status':'running'})])
    monkeypatch.setattr(service, 'read_saved', lambda runs, task: saved(task))
    assert [r.task for r in service.candidates(runs)]==['new']
    runs.list=lambda: [('old',request('1'),{}), ('new',request('2'),{})]
    assert [t for t,_,_ in daily_rows(runs)]==['new']


@pytest.mark.parametrize('issue,ir_issue,social_issue,status', [
    ('缺少分支来源快照', '', '', 'succeeded'),
    ('', '个人风险未知', '人口资料不完整', 'partial'),
    ('', '', '', 'failed'),
])
def test_unusable_latest_never_falls_back(monkeypatch, issue, ir_issue, social_issue, status):
    from leak_risk_desktop import saved_risk_overlay as service
    def request(stamp):
        return dict(created_at=stamp, workspace_id='p', kind='m5', model='risk_v14',
                    inputs=dict(base=dict(selected_scenario_ids=['s'],
                        scenarios=[dict(scenario_id='s', consequence_type='vce')])))
    records = [('old', request('1'), {'status':'succeeded'}),
               ('new', request('2'), {'status':status})]
    runs = SimpleNamespace(list=lambda: records)
    read = []
    def reader(runs, task):
        read.append(task)
        row = saved(task)
        if task == 'new':
            row.issue, row.ir_issue, row.social_issue = issue, ir_issue, social_issue
        return row
    monkeypatch.setattr(service, 'read_saved', reader)
    assert service.candidates(runs) == []
    assert 'old' not in read
    assert len(runs.list()) == 2


def test_candidate_availability_and_empty_controls(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from leak_risk_desktop import saved_risk_overlay as service
    from leak_risk_desktop.saved_risk_overlay_dialog import SavedRiskOverlayDialog
    app = QApplication.instance() or QApplication([])
    rows = [saved(name) for name in ('both', 'ir', 'social', 'neither', 'legacy')]
    rows[1].social_issue = '人口资料不完整'
    rows[2].ir_issue = '个人风险有未知位置'
    rows[3].ir_issue = rows[3].social_issue = '数值不完整'
    rows[4].issue = '缺少分支来源与频率参数快照'
    monkeypatch.setattr(service, 'daily_rows', lambda runs: [
        (r.task, {'model':'risk_v14'}, {'status':'succeeded'}) for r in rows])
    monkeypatch.setattr(service, 'read_saved', lambda runs, task: next(r for r in rows if r.task==task))
    visible = service.candidates(None)
    assert [r.task for r in visible] == ['both', 'ir', 'social']
    panel = SavedRiskOverlayDialog(SimpleNamespace(session=SimpleNamespace(readonly=False)))
    try:
        panel.loaded_key = panel.project_key()
        panel.fill(visible)
        assert panel.table.item(1,4).text() == '可用'
        assert panel.table.item(1,5).text() == '人口资料不完整'
        assert panel.table.item(2,4).text() == '个人风险有未知位置'
        assert panel.table.item(2,5).text() == '可用'
        QTest.mouseClick(panel.buttons['全选'], Qt.MouseButton.LeftButton)
        assert panel.selected() == ['both', 'ir', 'social']
        assert panel.buttons['叠加计算'].isEnabled()
        QTest.mouseClick(panel.buttons['反选'], Qt.MouseButton.LeftButton)
        assert not panel.selected() and not panel.buttons['叠加计算'].isEnabled()
        panel.fill([])
        assert panel.table.rowCount() == 0
        assert panel.note.text() == '当前项目暂无可用于叠加的风险结果'
        assert all(not panel.buttons[t].isEnabled() for t in ('全选', '反选', '叠加计算'))
        assert panel.buttons['刷新结果'].isEnabled()
    finally:
        panel.close()


def test_overlay_persists_unknown_without_zero(tmp_path):
    import json
    from overlay_acceptance_fixture import create
    from leak_risk_desktop.trial_service import TrialRuns, atomic, sha
    from leak_risk_desktop.saved_risk_overlay import candidates
    from leak_risk_desktop.saved_risk_overlay_store import submit_overlay, load_overlay
    runs=TrialRuns(create(tmp_path/'case'))
    source=candidates(runs)[0].task
    folder=runs.root/source
    original=json.loads((folder/'result.json').read_text(encoding='utf-8'))
    original['result']['individual_risk'][0]['risk_a_inv']=None
    original['result']['ir_quality_status']='INVALID'
    atomic(folder/'result.json',original)
    state=json.loads((folder/'state.json').read_text(encoding='utf-8'))
    state['files']['result.json']=sha((folder/'result.json').read_bytes())
    atomic(folder/'state.json',state)
    task=submit_overlay(runs,[source])
    output=load_overlay(TrialRuns(runs.path),task)
    assert output['status']=='partial' and output['values'] is None
    assert output['fn'] is not None and '未知' in ' '.join(output['ir_issues'])
    assert None in output['rows'][0].values.values()
    with pytest.raises(ValueError,match='重复'):
        submit_overlay(runs,[source,source])


def test_m5_save_m6_view_and_reopen(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QPushButton, QMessageBox
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from leak_risk_desktop.trial_window import TrialMainWindow
    from overlay_acceptance_fixture import create
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.StandardButton.Discard)
    monkeypatch.setenv('WELLSTATIONRISK_SETTINGS_DIR',str(tmp_path/'settings'))
    from leak_risk_desktop.visual_theme import settings
    settings().setValue('projects/import_root', str(tmp_path))
    settings().sync()
    project = create(tmp_path/'case')
    window = TrialMainWindow()
    try:
        window.open_project(str(project)); window.show(); window.navigate(5)
        window.risk_page.open_saved_risk_overlay()
        panel = window.risk_page.saved_overlay
        def wait():
            for _ in range(2000):
                app.processEvents()
                if panel.worker is None:return
                QTest.qWait(10)
            pytest.fail('overlay reader timeout')
        wait()
        assert panel.isVisible() and panel.table.rowCount() == 2
        assert not hasattr(panel, 'map') and not hasattr(panel, 'figure')
        QTest.mouseClick(panel.buttons['全选'],Qt.MouseButton.LeftButton)
        QTest.mouseClick(panel.buttons['反选'],Qt.MouseButton.LeftButton)
        assert not panel.selected() and not panel.buttons['叠加计算'].isEnabled()
        QTest.mouseClick(panel.buttons['全选'],Qt.MouseButton.LeftButton)
        from PySide6.QtCore import QTimer
        ticks = []
        heartbeat = QTimer(); heartbeat.timeout.connect(lambda: ticks.append(1)); heartbeat.start(1)
        states = []
        original_start = panel.start
        def start_with_record(tasks=None):
            original_start(tasks)
            if panel.worker is not None:
                panel.worker.progress.connect(lambda state: states.append(state))
        panel.start = start_with_record
        QTest.mouseClick(panel.buttons['叠加计算'],Qt.MouseButton.LeftButton)
        assert not panel.buttons['叠加计算'].isEnabled()
        wait(); heartbeat.stop()
        assert ticks and panel.progress.value() == 100
        stages = {s.get('stage') for s in states}
        assert {'读取已保存结果','个人风险逐点汇总','社会风险 F–N 汇总','正在保存结果'} <= stages

        assert '已保存' in panel.note.text()
        task = panel.output['calculation_run_id']
        assert list(panel.output['values'].values()) == pytest.approx([.0006,.0015])
        from leak_risk_desktop.m6_risk import RiskResultsPage
        with monkeypatch.context() as navigation:
            navigation.setattr(RiskResultsPage, 'select', lambda self: pytest.fail('overlay navigation loaded a single result'))
            QTest.mouseClick(panel.open_results,Qt.MouseButton.LeftButton);app.processEvents()
        page = window.results_framework.risk_results_page
        view = page.saved_overlay
        assert view.isVisible() and not page.records.isVisible()
        assert not {'全选','反选','叠加计算'} & {b.text() for b in view.findChildren(QPushButton)}
        assert view.output['calculation_run_id'] == task
        assert view.map.values == panel.output['values']
        curve=next(line for line in view.figure.axes[0].lines if line.get_label()=='所选场景叠加')
        assert curve.get_ydata()[0] == pytest.approx(.003)
        assert [c.get_label() for c in view.figure.axes[0].collections]==['可接受区','ALARP区','不可接受区']
        assert 'INDEPENDENT-1' in view.parameters.toPlainText()
        assert 'SHA256' in view.parameters.toPlainText()
        view.canvas.draw()
        label = view.figure.axes[0].xaxis.label.get_window_extent(view.canvas.get_renderer())
        assert label.y0 >= 0 and label.y1 <= view.figure.bbox.height
        view.map.canvas.draw()
        renderer = view.map.canvas.get_renderer()
        for artist in (view.map.ax.title,view.map._colourbar_ax.yaxis.label):
            bounds=artist.get_window_extent(renderer)
            assert bounds.x0>=0 and bounds.x1<=view.map.fig.bbox.width
            assert bounds.y0>=0 and bounds.y1<=view.map.fig.bbox.height
        # New project session, new catalogue, no arithmetic permitted on reopen.
        from leak_risk_desktop.saved_risk_overlay_store import load_overlay
        from leak_risk_desktop.trial_service import TrialRuns
        assert load_overlay(TrialRuns(project),task)['values'] == view.map.values
        window.navigate(0)
        window.open_project(str(project));window.navigate(6)
        window.results_framework.tabs.setCurrentIndex(3)
        view=window.results_framework.risk_results_page.saved_overlay
        window.results_framework.risk_results_page.tabs.setCurrentWidget(view)
        app.processEvents()
        assert view.output['calculation_run_id'] == task
        assert len(view.output['rows']) == 2
        window.navigate(5);window.risk_page.open_saved_risk_overlay();wait()
        panel.reload();wait()
        assert panel.table.rowCount() == 2  # Saved overlays are not source candidates.
        window.session.readonly=True
        panel.choose(False);panel.selection_changed()
        assert not panel.buttons['叠加计算'].isEnabled()
        panel.calculate()
        assert '只读' in panel.note.text()
    finally:
        window.risk_page.saved_overlay.shutdown()
        window.hide();window.deleteLater()


def document_examples():
    """V1.2 sections 8/13.2 numerical fixtures: four explicitly independent accidents.

    These are frozen algebra inputs, not a publication or a production identity override.
    Individual risk contributions and total fatalities are transcribed separately.
    """
    records=[
        ('vce',2e-6,20.,20,[2e-6,1e-6,0,0,0,0]),
        ('jet_fire',5e-7,27.2,28,[3e-7,1.5e-7,5e-8,0,4.5e-7,0]),
        ('fireball',2e-7,43.05,44,[1.8e-7,1.7e-7,1e-8,0,2e-7,0]),
        ('toxic_dispersion',7.99425e-6,33.15,34,[7.5945375e-6,6.3954e-6,4e-6,1.6e-6,7.99425e-7,4e-7])]
    result=[]
    for kind,rate,expected,n,values in records:
        row=saved('doc-'+kind,rate)
        row.name='技术说明书独立场景 '+kind
        row.grid=row.grid.model_copy(update={'xmax':60})
        row.values={f'cell:0:{i}':v for i,v in enumerate(values)}
        row.points={f'cell:0:{i}':(i*10+5.,5.,0.) for i in range(6)}
        row.leaves[0]['kind']=kind
        f=row.fatalities[0]
        ledger=f.population_contributions[0].model_copy(update={
            'population_count':63.,'expected_fatalities':expected,'mean_death_probability':expected/63.})
        row.fatalities=(f.model_copy(update={'expected_fatalities':expected,'fn_integer_fatalities':n,
            'population_in_scope':63.,'population_contributions':(ledger,)}),)
        result.append(row)
    return result


def test_document_four_independent_scenarios():
    rows=document_examples()
    for row in rows:
        out=combine([row])
        assert out['values']==row.values
        assert out['fn']==build_fn_v13(row.fatalities)
    out=combine(rows)
    assert list(out['values'].values())==pytest.approx([1.00745375e-5,7.7154e-6,4.06e-6,1.6e-6,1.449425e-6,4e-7],rel=1e-12)
    fn={p.n_threshold:p.exceedance_frequency_a_inv for p in out['fn']}
    assert [fn[n] for n in (20,21,28,29,34,35,44,45)]==pytest.approx(
        [1.069425e-5,8.69425e-6,8.69425e-6,8.19425e-6,8.19425e-6,2e-7,2e-7,0],rel=1e-12)


def test_persisted_ui_acceptance_fixture(tmp_path, monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from overlay_acceptance_fixture import create
    from leak_risk_desktop.trial_service import TrialRuns
    from leak_risk_desktop.saved_risk_overlay import candidates
    runs = TrialRuns(create(tmp_path/'fixture'))
    rows = candidates(runs)
    assert len(rows) == 2 and all(not r.issue for r in rows)
    output = combine(rows)
    assert list(output['values'].values()) == pytest.approx([.0006, .0015])
    assert [p.exceedance_frequency_a_inv for p in output['fn'][:6]] == pytest.approx([.003,.003,.002,.002,.002,0])
    from leak_risk_desktop.saved_risk_overlay import read_saved
    assert read_saved(runs, rows[0].task).values == rows[0].values
    # Updating a saved file invalidates both hash and numerical-contract caches.
    import json
    from leak_risk_desktop.trial_service import raw, sha
    path = runs.root/rows[0].task/'result.json'
    result = json.loads(path.read_text(encoding='utf-8'))
    result['input_sha256'] = 'f'*64
    path.write_bytes(raw(result))
    state_path = path.with_name('state.json')
    state = json.loads(state_path.read_text(encoding='utf-8'))
    state['files']['result.json'] = sha(path.read_bytes())
    state_path.write_bytes(raw(state))
    assert '绑定不一致' in read_saved(runs, rows[0].task).issue


def test_frozen_files_through_real_reader(tmp_path, monkeypatch):
    """Serialize small contracts and exercise the real reader without a risk solve."""
    import json
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from module5_phase2_support import make_v13
    from modules.module5_risk.v14 import RiskRequestV14, RiskResultV14
    from modules.module5_risk.independent_grid import PopulationAtom
    from modules.module5_risk.phase2_contracts import RiskResultV13
    from modules.module5_risk.scenario_frequency import POLICY
    from leak_risk_desktop.saved_risk_overlay import read_saved, candidates
    base=make_v13('vce').model_dump(mode='json')
    g=saved().grid.model_copy(update={'project_id':base['project_id']})
    base['risk_grid']=g.definition()[0].model_dump(mode='json')
    factors=dict(frequency=.004,weather_probability=1.,wind_probability=1.,
                 immediate_probability=.5,delayed_probability=.5)
    base['scenarios'][0].update(release_frequency_a_inv=.004,conditional_probability=.25,
        annual_frequency=.001,probability_definition=POLICY)
    for i,p in enumerate(base['population']):
        p['population_cell_id']=f'cell:0:{i}'
        p['allocations']=[dict(risk_point_id=f'cell:0:{i}',weight=1.)]
    atom=PopulationAtom(atom_id='p',region_id='r',region_version=1,xmin=0,xmax=20,ymin=0,ymax=10,
        people=66,basis='test frozen population',source_id='SRC')
    q=RiskRequestV14(base=base,independent_grid=g,population_atoms=(atom,),source_tasks=('source',),
        selection_basis={'S':dict(task='source',result_id='D',factors=factors)})
    original=saved('S')
    result=RiskResultV13(project_id=q.base.project_id,calculation_run_id=q.base.calculation_run_id,
        execution_status='succeeded',quality_status='SCREENING_ONLY',societal_quality_status='SCREENING_ONLY',
        judgement_status='NOT_JUDGED',started_at='test',finished_at='test',input_sha256=q.sha256(),
        individual_risk=[dict(point=p,risk_a_inv=original.values[p.point_id],coverage_ratio=1.,
            quality_status='SCREENING_ONLY',judgement_status='NOT_JUDGED') for p in q.base.risk_grid.points],
        grouped_risk=(),contributions=(),scenario_fatalities=original.fatalities,
        fn_curve=build_fn_v13(original.fatalities),issues=(),traceability=(),selection=None,
        screening_comparison=None,exposure_audit=(),ir_quality_status='SCREENING_ONLY',physical_result_sha256=None)
    out=RiskResultV14(input_sha256=q.sha256(),grid=g,targets=(),result=result,status='succeeded')
    records={
        'risk':dict(kind='m5',model='risk_v14',inputs=q.model_dump(mode='json'),metadata=dict(name='frozen fixture')),
        'source':dict(kind='m4',model='vce',inputs=dict(scenario_id='S',source_x_m=0,source_y_m=0,source_z_m=0),
            metadata=dict(region_id='r',region_version=1,linked_task_id='parent')),
        'parent':dict(kind='m3',model='gaussian_briggs_v1.1',inputs=dict(scenario_id='EVENT',wind_x_m_s=1.,wind_y_m_s=0.,stability_class='D'),
            metadata=dict(region_id='r',region_version=1))}
    for task,record in records.items():
        folder=tmp_path/task;folder.mkdir()
        record.update(workspace_id=q.base.project_id,created_at='1',task_id=task)
        (folder/'request.json').write_text(json.dumps(record),encoding='utf8')
        (folder/'dataset.json').write_text('{}',encoding='utf8')
    (tmp_path/'risk/result.json').write_text(out.model_dump_json(),encoding='utf8')
    class Files:
        root=tmp_path
        owner=q.base.project_id
        def request(self,task):return json.loads((self.root/task/'request.json').read_text(encoding='utf8'))
        def read(self,task):return self.request(task),{'status':'succeeded'}
        def list(self):return [(t,*self.read(t)) for t in records]
    runs=Files()
    loaded=read_saved(runs,'risk')
    assert not loaded.issue and not loaded.ir_issue and not loaded.social_issue
    assert combine([loaded])['values']==original.values
    assert len(candidates(runs))==1
    broken=out.model_dump(mode='json');broken['input_sha256']='f'*64
    (tmp_path/'risk/result.json').write_text(json.dumps(broken),encoding='utf8')
    assert '绑定不一致' in read_saved(runs,'risk').issue


def test_coordinates_not_ids_and_fractional_branch_totals():
    a, b = saved(), saved('b')
    b.points = {'other': a.points['cell:0:1'], 'first': a.points['cell:0:0']}
    b.values = {'other': .7, 'first': .3}
    b.population = 'different'
    result = combine([a, b])
    assert result['values'] == pytest.approx({'cell:0:0': .3002, 'cell:0:1': .7005})
    b.points['first'] = (5., 5., 1.)
    assert combine([a,b])['values'] is None
    f = a.fatalities[0]
    a.fatalities = (f.model_copy(update={'expected_fatalities':2.1,'fn_integer_fatalities':2}),)
    fn = {p.n_threshold:p.exceedance_frequency_a_inv for p in combine([a])['fn']}
    assert fn[3] == .001 and fn[4] == 0


def test_candidate_labels_hide_internal_ids():
    from PySide6.QtWidgets import QApplication
    from leak_risk_desktop.saved_risk_overlay_dialog import SavedRiskOverlayDialog
    app = QApplication.instance() or QApplication([])
    host = SimpleNamespace(session=SimpleNamespace(path='p', document=SimpleNamespace(workspace_id='p'),readonly=False))
    dialog = SavedRiskOverlayDialog(host)
    a,b=saved(),saved('b')
    a.name='高石009-H18火球事故场景 [0123456789abcdef0123456789abcdef]'
    b.name='高石009-H18喷射火事故'
    for row in (a,b): row.leaves[0]['parent_name']='高石009-H18泄漏 [abcdef0123456789]'
    dialog.fill([a,b])
    assert dialog.table.item(0,0).text()=='高石009-H18火球事故场景'
    assert dialog.table.item(1,0).text()==b.name
    assert dialog.table.item(0,1).text()=='高石009-H18泄漏'
    for i in range(2):
        for j in range(6):
            assert '[' not in dialog.table.item(i,j).toolTip()
    dialog.deleteLater()
    app.processEvents()


def test_weather_branches_are_separate_even_with_same_source_ids():
    a, b = saved(), saved('b')
    a.fatalities = (a.fatalities[0].model_copy(update={'expected_fatalities':19.2,'annual_frequency':2e-6}),
                    a.fatalities[0].model_copy(update={'expected_fatalities':27.1,'annual_frequency':5e-7}))
    b.fatalities = (b.fatalities[0].model_copy(update={'scenario_id':a.fatalities[0].scenario_id,
                    'expected_fatalities':33.1,'annual_frequency':8e-6}),
                    b.fatalities[0].model_copy(update={'expected_fatalities':43.1,'annual_frequency':2e-7}))
    out=combine([a,b])
    fn={p.n_threshold:p.exceedance_frequency_a_inv for p in out['fn']}
    assert [fn[k] for k in (20,28,34,44)] == pytest.approx([1.07e-5,8.7e-6,8.2e-6,2e-7])
    assert fn[45] == 0


def test_local_origins_and_missing_coordinates_are_not_zero():
    a,b=saved(),saved('b')
    b.grid=b.grid.model_copy(update={'region_id':'another-region'})
    assert combine([a,b])['values'] is None
    assert combine([a,b])['fn'] is not None
    b=saved('b')
    del b.points['cell:0:0']
    assert combine([a,b])['values'] is None


def test_failed_state_has_no_success_progress():
    from PySide6.QtWidgets import QApplication
    from leak_risk_desktop.saved_risk_overlay_dialog import SavedRiskOverlayDialog
    app=QApplication.instance() or QApplication([])
    host=SimpleNamespace(session=SimpleNamespace(path='p',document=SimpleNamespace(workspace_id='p'),readonly=False))
    panel=SavedRiskOverlayDialog(host)
    panel.read_key=panel.project_key()
    panel.update_progress({'stage':'社会风险 F–N 汇总','work_progress':{'percent':78}})
    panel.read_failed('分支死亡人数缺失')
    assert panel.progress.value()==78 and panel.progress.format()=='失败'
    assert not panel.open_results.isEnabled()
    panel.deleteLater();app.processEvents()


@pytest.mark.parametrize('deaths,expected', [
    ([2], [(1,.001),(2,.001)]),
    ([1], [(1,.001)]),
    ([2,2], [(1,.003),(2,.003)]),
    ([2,5], [(1,.003),(2,.003),(5,.002)]),
    ([1,5], [(1,.003),(5,.002)]),
    ([0,5], [(1,.002),(5,.002)]),
    ([0,0], []),
    ([1001,1005], [(1,.003),(1001,.003),(1005,.002)]),
])
def test_saved_fn_sparse_steps_and_closed_endpoints(deaths, expected, monkeypatch):
    import numpy as np
    from PySide6.QtWidgets import QApplication
    from leak_risk_desktop.saved_risk_overlay_results import SavedRiskOverlayResults, saved_fn_steps
    from leak_risk_desktop import saved_risk_overlay, saved_risk_overlay_store, m6_gis_data
    rows=[]
    for i,n in enumerate(deaths):
        row=saved(str(i), (i+1)*.001)
        row.fatalities=(row.fatalities[0].model_copy(update={'expected_fatalities':float(n), 'fn_integer_fatalities':n}),)
        rows.append(row)
    output=combine(rows)
    assert saved_fn_steps(output['fn'], rows) == expected
    # Display must not run M5 arithmetic, task submission or a consequence solver.
    for module, name in ((saved_risk_overlay,'combine'), (saved_risk_overlay,'saved_fn'),
                         (saved_risk_overlay_store,'submit_overlay')):
        monkeypatch.setattr(module,name,lambda *a,**kw:pytest.fail('M6 attempted calculation'))
    monkeypatch.setattr(m6_gis_data,'M1SpatialReader',lambda *a:SimpleNamespace(list_regions=lambda:[]))
    app=QApplication.instance() or QApplication([])
    view=SavedRiskOverlayResults(SimpleNamespace(session=SimpleNamespace(path=None)))
    view.resize(1060,500)
    try:
        view.show();view.display(output);app.processEvents()
        ax=view.figure.axes[0]
        assert '\n' not in view.note.text() and not view.note.wordWrap()
        assert view.note.height()<40
        assert view.canvas.height()>.7*view.height()
        assert view.map.canvas.height()<=view.map.canvas.maximumHeight()
        assert view.map.canvas.isVisible() and view.canvas.isVisible()
        if expected:
            line=ax.lines[0]
            assert line.get_drawstyle()=='steps-pre'
            assert list(line.get_xdata())==[p[0] for p in expected]
            assert list(line.get_ydata())==[p[1] for p in expected]
            # All plotted segments are horizontal or vertical, never diagonal.
            delta=np.diff(line.get_path().vertices,axis=0)
            assert np.all((delta[:,0]==0)|(delta[:,1]==0))
            assert all(y>0 for artist in ax.lines for y in artist.get_ydata())
            assert f'N > {expected[-1][0]}' in '\n'.join(t.get_text() for t in ax.texts)
            assert len(ax.lines[1].get_xdata())<=len(set(deaths))+1
        else:
            assert not ax.lines and '均为 0' in ax.texts[0].get_text()
    finally:
        view.hide();view.deleteLater();app.processEvents()


@pytest.mark.parametrize('first,last', [(2,5),(1100,1500)])
def test_ordinary_fn_chart_and_hover_include_closed_endpoints(first,last):
    from PySide6.QtWidgets import QApplication
    from test_v197_risk_result_display import _fixture, _page
    app=QApplication.instance() or QApplication([])
    q,result,context=_fixture()
    page=_page(q,result,context)
    leaves=[saved('a',.001).fatalities[0],saved('b',.002).fatalities[0]]
    leaves=tuple(leaf.model_copy(update={'fn_integer_fatalities':n,'expected_fatalities':float(n)})
                 for leaf,n in zip(leaves,(first,last)))
    # Specify independent saved values. Current files contain threshold 1..1000
    # and larger branch endpoints, but no intermediate samples above 1000.
    from modules.module5_risk.phase2_contracts import FNCurvePointV13
    fn=tuple(FNCurvePointV13(n_threshold=n,exceedance_frequency_a_inv=.003 if n<=first else .002 if n<=last else 0,
                              included_scenario_ids=tuple(leaf.scenario_id for leaf in leaves if leaf.fn_integer_fatalities>=n),
                              n_basis='ceil_scenario_expected_fatalities',judgement_status='NOT_JUDGED')
             for n in sorted(set(range(1,1001))|{first,last}))
    page.result=result.model_copy(update={'result':result.result.model_copy(update={'fn_curve':fn,'scenario_fatalities':leaves})})
    try:
        page.draw_fn()
        ax=page.fig.axes[0]
        line=next(line for line in ax.lines if line.get_label()=='所选场景叠加')
        vertices=line.get_path().vertices
        drops=[x for (x,y),(x2,y2) in zip(vertices,vertices[1:]) if x==x2 and y!=y2]
        assert drops==[first] and ax.get_xlim()[1]>=last
        assert ax.get_legend_handles_labels()[1].count('单场景（见明细）')==1
        for x,expected in [(first,'0.003'),(first+.1,'0.002'),(last,'0.002')]:
            page.legacy_fn_hover(SimpleNamespace(xdata=x,ydata=.003))
            assert expected in page.canvas.toolTip()
        page.legacy_fn_hover(SimpleNamespace(xdata=None,ydata=None))
        assert page.canvas.toolTip()==''
    finally:
        page.close();page.deleteLater();app.processEvents()


def test_document_saved_fn_plot_thresholds_and_missing_values():
    from leak_risk_desktop.saved_risk_overlay_results import saved_fn_steps, saved_time
    rows=document_examples();out=combine(rows)
    points=dict(saved_fn_steps(out['fn'],rows))
    assert [points[n] for n in (20,28,34,44)]==pytest.approx([1.069425e-5,8.69425e-6,8.19425e-6,2e-7],rel=1e-12)
    with pytest.raises(ValueError,match='缺少死亡人数阈值'):
        saved_fn_steps(tuple(p for p in out['fn'] if p.n_threshold!=28),rows)
    rows[0].fatalities=(rows[0].fatalities[0].model_copy(update={'expected_fatalities':None}),)
    with pytest.raises(ValueError,match='未知'):
        saved_fn_steps(out['fn'],rows)
    assert saved_time('2026-11-25T00:16:37.101874+00:00')=='2026-11-25 08:16:37'


@pytest.mark.parametrize('deaths', [[233,0], [0,0], [20,28,34,44]])
def test_overlay_reuses_current_social_criteria_without_judging(deaths, monkeypatch):
    import numpy as np
    from PySide6.QtWidgets import QApplication
    from test_v197_risk_result_display import _fixture, _page
    from leak_risk_desktop.saved_risk_overlay_results import SavedRiskOverlayResults, saved_fn_steps
    from leak_risk_desktop import m6_gis_data, saved_risk_overlay, saved_risk_overlay_store
    q,result,context=_fixture()
    assert q.base.criteria.approval_status=='approved'
    # A deliberately different saved configuration proves no default criteria
    # were silently substituted by the overlay presentation.
    criteria=q.base.criteria.model_copy(update={'fn_control_points':tuple(
        p.model_copy(update={'lower_a_inv':p.lower_a_inv*3,'upper_a_inv':p.upper_a_inv*3})
        for p in q.base.criteria.fn_control_points)})
    q=q.model_copy(update={'base':q.base.model_copy(update={'criteria':criteria})})
    rows=[]
    for i,n in enumerate(deaths):
        row=saved(str(i),(i+1)*1e-6)
        row.fatalities=(row.fatalities[0].model_copy(update={
            'expected_fatalities':float(n),'fn_integer_fatalities':n}),)
        rows.append(row)
    output=combine(rows)
    expected=saved_fn_steps(output['fn'],rows)
    before=tuple((p.n_threshold,p.exceedance_frequency_a_inv) for p in output['fn'])
    for module,name in ((saved_risk_overlay,'combine'),(saved_risk_overlay,'saved_fn'),
                        (saved_risk_overlay_store,'submit_overlay')):
        monkeypatch.setattr(module,name,lambda *a,**kw:pytest.fail('M6 attempted calculation'))
    monkeypatch.setattr(m6_gis_data,'M1SpatialReader',lambda *a:SimpleNamespace(list_regions=lambda:[]))
    app=QApplication.instance() or QApplication([])
    ordinary=_page(q,result,context)
    view=SavedRiskOverlayResults(SimpleNamespace(session=SimpleNamespace(path=None)),
        criteria_provider=lambda:ordinary.request.base.criteria)
    try:
        ordinary.draw_fn()
        view.resize(1060,580);view.show();view.display(output);app.processEvents();view.canvas.draw()
        ax=view.figure.axes[0];normal=ordinary.fig.axes[0]
        assert ax.get_xscale()==ax.get_yscale()=='log'
        assert ax.get_xlabel()==normal.get_xlabel() and ax.get_ylabel()==normal.get_ylabel()
        for a,b in ((ax.xaxis,normal.xaxis),(ax.yaxis,normal.yaxis)):
            assert type(a.get_major_formatter()) is type(b.get_major_formatter())
            assert a.get_major_formatter()(10)==b.get_major_formatter()(10)
            assert a.get_ticklabels()[0].get_family()==b.get_ticklabels()[0].get_family()
        for label in ('可接受边界','不可接受边界'):
            a=next(l for l in ax.lines if l.get_label()==label)
            b=next(l for l in normal.lines if l.get_label()==label)
            np.testing.assert_array_equal(a.get_xydata(),b.get_xydata())
            assert a.get_color()==b.get_color()
        assert [c.get_label() for c in ax.collections]==['可接受区','ALARP区','不可接受区']
        assert 'NOT_JUDGED' in ax.get_title() and '仅作对照背景' in ax.get_title()
        curves=[l for l in ax.lines if l.get_label()=='所选场景叠加']
        texts='\n'.join(t.get_text() for t in ax.texts)
        if expected:
            assert len(curves)==1
            np.testing.assert_array_equal(curves[0].get_xydata(),expected)
            assert '均为 0' not in texts
            delta=np.diff(curves[0].get_path().vertices,axis=0)
            assert np.all((delta[:,0]==0)|(delta[:,1]==0))
        else:
            assert not curves and '均为 0' in texts
        assert all(y>0 for l in ax.lines for y in l.get_ydata())
        assert before==tuple((p.n_threshold,p.exceedance_frequency_a_inv) for p in output['fn'])
        assert all(p.judgement_status=='NOT_JUDGED' for p in output['fn'])
        assert ax.bbox.height/view.figure.bbox.height>.7
    finally:
        view.hide();view.deleteLater();ordinary.deleteLater();app.processEvents()


def test_fn_legend_tracks_canvas_resize_without_changing_saved_curve():
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.backend_bases import ResizeEvent
    from matplotlib.font_manager import FontProperties
    from leak_risk_desktop.fn_plot_style import setup_fn_axes, draw_fn_background, finish_fn_plot
    from test_v197_risk_result_display import _fixture
    fig=Figure(figsize=(8,5),layout='constrained');canvas=FigureCanvasAgg(fig)
    ax=fig.add_subplot();font=FontProperties(family='Microsoft YaHei')
    setup_fn_axes(ax,font)
    draw_fn_background(ax,_fixture()[0].base.criteria,[1.692481375e-5])
    line,=ax.step([1,233],[1.692481375e-5]*2,where='pre',label='所选场景叠加')
    finish_fn_plot(fig,ax,font)
    original=line.get_xydata().copy();limits=(ax.get_xlim(),ax.get_ylim())
    for width,columns in ((4,2),(8,3),(4,2)):
        fig.set_size_inches(width,5)
        ResizeEvent('resize_event',canvas)._process();canvas.draw()
        assert ax.get_legend()._ncols==columns
        assert (line.get_xydata()==original).all()
        assert (ax.get_xlim(),ax.get_ylim())==limits
        assert len(ax.lines)==3
        assert ax.bbox.height/fig.bbox.height>.8


@pytest.mark.parametrize('status,approval', [('succeeded','approved'),('partial','approved'),
    ('failed','approved'),('succeeded','draft'),('succeeded',None)])
def test_direct_overlay_uses_same_latest_saved_criteria_without_loading_single_result(monkeypatch,status,approval):
    from pathlib import Path
    from PySide6.QtWidgets import QApplication
    from test_v197_risk_result_display import _fixture, _page
    from leak_risk_desktop import saved_risk_overlay, m6_gis_data
    app=QApplication.instance() or QApplication([])
    q,result,context=_fixture();page=_page(q,result,context)
    criteria=q.base.criteria.model_copy(update={'approval_status':approval}) if approval else None
    request=dict(model='risk_v14',kind='m5',workspace_id=q.base.project_id,
        inputs=q.model_dump(mode='json'),metadata={'name':'实际保存结果'})
    request['inputs']['base']['criteria']=criteria.model_dump(mode='json') if criteria else None
    old=deepcopy(request);old['inputs']['base']['criteria']=q.base.criteria.model_dump(mode='json')
    other=deepcopy(old);other['inputs']['independent_grid']['grid_id']='another-grid'
    state={'status':status};rows=[('other',other,{'status':'succeeded'}),('latest',request,state)]
    reads=[]
    def read(task):
        reads.append(task);assert task=='latest';return request,state
    runs=SimpleNamespace(owner=q.base.project_id,read=read,request=lambda task:old)
    page.host.session=SimpleNamespace(path=Path('not-read.json'))
    page.host.risk_page.data={'result_display':{'selected_task':'old'}}
    page.host.trial_runs=lambda:runs
    monkeypatch.setattr(saved_risk_overlay,'overlay_catalogue',lambda runs:rows)
    monkeypatch.setattr(m6_gis_data,'M1SpatialReader',lambda *args:SimpleNamespace(list_regions=lambda:[]))
    page.request=None
    try:
        assert page.risk_result_choices()[1]=='latest'
        assert page.saved_overlay.criteria_provider()==(criteria if status in ('succeeded','partial') else None)
        assert reads==['latest'] and page.request is None and page.records.count()==0
        page.saved_overlay.display(combine([saved()]))
        ax=page.saved_overlay.figure.axes[0]
        assert bool(ax.collections)==(status in ('succeeded','partial') and approval=='approved')
        assert next(l for l in ax.lines if l.get_label()=='所选场景叠加').get_ydata()[0]==.001
        assert 'NOT_JUDGED' in ax.get_title()
        # Visiting ordinary results resolves the very same task, without
        # consuming a different default configuration or an older success.
        selected=[];page.action=lambda fn:selected.append(page.records.currentData())
        page.reload();assert selected==['latest']
        assert page.records.currentData()=='latest'
        if status=='failed':assert '当前任务不可用' in page.saved_overlay.criteria_note
    finally:
        page.deleteLater();app.processEvents()


def test_overlay_wider_compact_map_resize_and_interactions(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from leak_risk_desktop.saved_risk_overlay_results import SavedRiskOverlayResults
    from leak_risk_desktop import m6_gis_data
    monkeypatch.setattr(m6_gis_data,'M1SpatialReader',lambda *a:SimpleNamespace(list_regions=lambda:[]))
    app=QApplication.instance() or QApplication([])
    view=SavedRiskOverlayResults(SimpleNamespace(session=SimpleNamespace(path=None)))
    output=combine([saved()])
    def settle():
        for _ in range(5):app.processEvents()
        view.map.canvas.draw();view.canvas.draw()
    try:
        view.resize(1060,580);view.show();view.display(output);settle()
        expected_fn=view.figure.axes[0].lines[0].get_xydata().copy()
        for width,height in ((1060,580),(1280,680),(900,460)):
            view.resize(width,height);settle()
            left,right=view.plots.sizes()
            assert left/(left+right)==pytest.approx(.6,abs=.02)
            m=view.map
            assert m.ax.get_aspect()==1
            assert m.ax.get_xlim()==pytest.approx((0,20)) and m.ax.get_ylim()==pytest.approx((0,10))
            assert m.ax.bbox.width/m.ax.bbox.height==pytest.approx(2)
            # Only title/coordinate margins remain inside the wide landscape canvas.
            scale=m.fig.dpi/100
            assert m.fig.bbox.height-m.ax.bbox.height <= 83*scale
            renderer=m.canvas.get_renderer()
            for artist in (m.ax.title,m.ax.xaxis.label,m.ax.yaxis.label,m._colourbar_ax.yaxis.label):
                bounds=artist.get_window_extent(renderer)
                assert bounds.x0>=-1 and bounds.x1<=m.fig.bbox.width+1
                assert bounds.y0>=-1 and bounds.y1<=m.fig.bbox.height+1
            assert (view.figure.axes[0].lines[0].get_xydata()==expected_fn).all()
        m.zoom(SimpleNamespace(inaxes=m.ax,xdata=10.,ydata=5.,button='up'));settle()
        zoomed=(m.ax.get_xlim(),m.ax.get_ylim())
        assert zoomed[0]==pytest.approx((2,18))
        view.resize(1200,620);settle()
        assert m.ax.get_xlim()==zoomed[0] and m.ax.get_ylim()==zoomed[1]
        m.press(SimpleNamespace(inaxes=m.ax,xdata=10.,ydata=5.,button=2,x=200.,y=150.))
        m.move(SimpleNamespace(inaxes=m.ax,xdata=11.,ydata=5.,x=220.,y=150.))
        m.release(SimpleNamespace())
        assert m.ax.get_xlim()!=zoomed[0]
        m.fit_map();settle()
        m.press(SimpleNamespace(inaxes=m.ax,xdata=5.,ydata=5.,button=1,key=None,dblclick=False))
        assert m.selected=='cell:0:0' and m.values==output['values']
        assert m.ax.get_xlim()==pytest.approx((0,20))
        assert (view.figure.axes[0].lines[0].get_xydata()==expected_fn).all()
    finally:
        view.hide();view.deleteLater();app.processEvents()
