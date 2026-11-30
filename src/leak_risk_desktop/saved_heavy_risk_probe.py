"""Replay the saved Chongqing wind-rose risk request without admitting M3 work."""
import csv
import hashlib
import json
import math
import os
from collections import Counter
from pathlib import Path
import sys
import traceback

from PIL import Image
from PySide6.QtWidgets import QLabel
from common.windows_io import io_path
from .project_locations import write_import_root
from .project_transfer import check_archive, export_project, import_project
from .trial_window import TrialMainWindow
from .wind_rose_risk import WindRoseImport, run_wind_rose_risk


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fingerprint(runs, tasks):
    digest = hashlib.sha256()
    count = 0
    for task in sorted(tasks):
        base = io_path(runs.root / task, child_room=180)
        state = json.loads((base / 'state.json').read_bytes())
        assert state['status'] == 'succeeded'
        for name, expected in state['files'].items():
            assert _sha(base / name) == expected
        for path in sorted(base.rglob('*')):
            if not path.is_file():
                continue
            name = path.relative_to(base).as_posix()
            digest.update(f'{task}/{name} {_sha(path)}\n'.encode())
            count += 1
    return {'files':count, 'sha256':digest.hexdigest()}


def _check_exports(view, folder):
    view.tabs.setCurrentIndex(0)
    view.map.canvas.draw()
    risk = view.result.result
    assert view.map.values == {point.point.point_id:point.risk_a_inv for point in risk.individual_risk}
    view.tabs.setCurrentIndex(1)
    view.canvas.draw()
    positive = [p for p in risk.fn_curve if p.exceedance_frequency_a_inv>0]
    if len(positive)>1:
        ax = view.fig.axes[0]
        line, = [line for line in ax.lines if line.get_label()=='所选场景叠加']
        assert ax.get_xscale()==ax.get_yscale()=='log'
        assert list(line.get_xdata()) == [p.n_threshold for p in positive]
        assert list(line.get_ydata()) == [p.exceedance_frequency_a_inv for p in positive]
    view.export_to(folder)
    for suffix in ('个人风险.png', '社会风险.png'):
        with Image.open(next(folder.glob('*' + suffix))) as image:
            image.verify()
    exported = json.loads(next(folder.glob('*风险数值.json')).read_bytes())
    assert exported['request'] == view.request.model_dump(mode='json')
    assert exported['result'] == view.result.model_dump(mode='json')
    for suffix, size in [('事故叶.csv',len(risk.scenario_fatalities)), ('累计频率.csv',len(risk.fn_curve))]:
        with next(folder.glob('*' + suffix)).open(encoding='utf-8-sig', newline='') as stream:
            assert len(list(csv.reader(stream))) == size + 1
    with next(folder.glob('*累计频率.csv')).open(encoding='utf-8-sig',newline='') as stream:
        rows = list(csv.reader(stream))[1:]
    assert [(int(row[0]),float(row[1])) for row in rows] == [
        (p.n_threshold,p.exceedance_frequency_a_inv) for p in risk.fn_curve]


def _check_risk(request, risk):
    effects = request['base']['effects']
    assert len(effects)==1 and effects[0]['formula_id']=='probit_log_dose_v1'
    cfg = effects[0]
    scenarios = {s['result_dataset_id']:s for s in request['base']['scenarios']}
    times = {d['source_dataset_id']:d['effective_exposure_s']/60 for d in request['height_alignment']}
    contributions = {p.point.point_id:[] for p in risk.individual_risk}
    saved = {s.scenario_id:s for s in risk.scenario_fatalities}
    severities = []
    positive_underflows = 0
    for dataset in request['base']['datasets']:
        assert dataset['unit']=='kg/m³' and dataset['species_id']=='H2S'
        id_ = dataset['result_dataset_id']
        scenario = scenarios[id_]
        frequency = scenario['annual_frequency']
        probabilities = {}
        positive_points = set()
        for v in dataset['values']:
            point = v['point_id']
            c = v['value']
            if v['value_status']=='natural_underflow' and v.get('ln_value') is not None:
                log_c = v['ln_value'] + math.log(1e6)
            elif c is not None and c>0:
                log_c = math.log(c)+math.log(1e6)
            else:
                probabilities[point] = 0. if c==0 else None
                contributions[point].append(probabilities[point])
                continue
            positive_points.add(point)
            probit = cfg['a'] + cfg['b'] * (cfg['n'] * log_c + math.log(times[id_]))
            probabilities[point] = .5 * math.erfc((5.-probit)/math.sqrt(2.))
            contributions[point].append(frequency * probabilities[point])
        losses = []
        positive_exposure = False
        unknown = False
        for cell in request['base']['population']:
            if not cell['population_count']:
                continue
            for alloc in cell['allocations']:
                point, weight = alloc['risk_point_id'],alloc['weight']
                if weight <= 0:
                    continue
                positive_exposure |= point in positive_points
                if probabilities[point] is None:
                    unknown = True
                else:
                    losses.append(cell['population_count'] * weight * probabilities[point])
        row = saved[scenario['scenario_id']]
        if unknown:
            assert row.expected_fatalities is None
            continue
        deaths = math.fsum(losses)
        assert math.isclose(deaths,row.expected_fatalities,rel_tol=1e-10,abs_tol=1e-15)
        # Every finite positive concentration and positive exposure in the approved
        # log-dose normal CDF has positive mathematical probability, including
        # when its floating-point representation is smaller than the least subnormal.
        subnormal_loss = deaths==0. and positive_exposure
        positive_underflows += subnormal_loss
        severity = 1 if subnormal_loss else math.ceil(deaths)
        assert getattr(row,'expected_fatalities_underflow',False) == subnormal_loss
        assert row.fn_integer_fatalities == severity
        severities.append((severity,frequency))
    for p in risk.individual_risk:
        terms = contributions[p.point.point_id]
        assert len(terms)==48
        if None in terms:
            assert p.risk_a_inv is None
        else:
            assert math.isclose(p.risk_a_inv,math.fsum(terms),rel_tol=1e-10,abs_tol=1e-15)
    for p in risk.fn_curve:
        assert len(severities)==48
        expected = math.fsum(freq for severity,freq in severities if severity>=p.n_threshold)
        assert math.isclose(expected,p.exceedance_frequency_a_inv,rel_tol=1e-12)
    return positive_underflows


def run(app, package, destination):
    package = Path(package).resolve(strict=True)
    folder = Path(destination).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    os.environ['WELLSTATIONRISK_SETTINGS_DIR'] = str(folder / 'settings')
    write_import_root(folder)
    report = {'package_sha256':_sha(package), 'version':app.applicationVersion(),
              'executable':sys.executable, 'frozen':bool(getattr(sys,'frozen',False))}
    try:
        project = import_project(package, folder / '工程副本')
        w = TrialMainWindow()
        w.resize(1440,900)
        w.show()
        report['sidebar'] = w.findChild(QLabel, 'SidebarFootnote').text()
        assert app.applicationVersion() in report['sidebar']
        assert w.open_project(str(project))
        w.navigate(5)
        runs = w.trial_runs()
        prior = 'e32d818bd7894357baad5ac797e0b25f'
        old_request = json.loads((runs.root / prior / 'risk_request.json').read_bytes())
        meta = runs.request(prior)['metadata']
        tasks = old_request['source_tasks']
        assert len(set(tasks)) == len(tasks) == 48
        before = _fingerprint(runs,tasks)
        original_ids = {task for task, _, _ in runs.list_models(('degadis_diagnostic_v0.1.2',))}
        parent = meta['base_source_task']
        page = w.risk_page
        args = page.wind_rose_risk_inputs(parent,'toxic_dispersion')
        document = WindRoseImport.model_validate(meta['wind_rose_source'])
        reused = []
        def progress(event):
            if event.get('status') == 'reused':
                reused.append(event['case_id'])
        # Guard the exact submit path used by the desktop batch coordinator.
        submit = runs.submit
        def risk_only(kind, *args, **kwargs):
            if kind != 'm5':
                raise RuntimeError('验收只允许复算模块 5，已有后果未命中。')
            return submit(kind, *args, **kwargs)
        runs.submit = risk_only
        try:
            outcome = run_wind_rose_risk(runs,document,parent,args['row'],'toxic_dispersion',
                                         args['risk_arguments'],progress=progress)
        finally:
            del runs.submit
        assert list(outcome['m3_tasks']) == tasks and len(set(reused)) == 48
        assert original_ids == {t for t, _, _ in runs.list_models(('degadis_diagnostic_v0.1.2',))}
        assert before == _fingerprint(runs,tasks)
        result_task = outcome['task']
        assert prior != result_task
        w._m5_preferred_task = result_task
        page.show_results()
        view = w.results_framework.risk_results_page
        view.reload()
        assert view.records.currentData() == result_task
        q = view.request.model_dump(mode='json')
        assert q['source_tasks'] == tasks and q['base']['risk_grid'] == old_request['base']['risk_grid']
        for key in ('population_atoms','population_plan','targets','population_policy','toxic_exposures'):
            assert q[key] == old_request[key], key
        assert [(s['scenario_id'],s['annual_frequency']) for s in q['base']['scenarios']] == [
            (s['scenario_id'],s['annual_frequency']) for s in old_request['base']['scenarios']]
        _check_exports(view,folder / '结果导出')
        risk = view.result.result
        positive_underflows = _check_risk(q,risk)
        ir = [p.risk_a_inv for p in risk.individual_risk if p.risk_a_inv is not None]
        states = Counter((v['value_status'],v['source_state']) for dataset in q['base']['datasets'] for v in dataset['values'])
        unknown = sum(p.expected_fatalities is None for p in risk.scenario_fatalities)
        assert w.save_project()
        out = export_project(project, folder / '风险复算回读.wsrproject',
                             editor_state=w.fire_page.export_editor(),risk_editor_state=page.export_editor())
        check_archive(out)
        saved = _sha(runs.root / result_task / 'result.json')
        assert w.close()
        w = TrialMainWindow()
        assert w.open_project(str(import_project(out,folder / '工程回读')))
        reopened = w.trial_runs()
        assert saved == _sha(reopened.root / result_task / 'result.json')
        assert before == _fingerprint(reopened,tasks)
        assert w.close()
        report.update(risk_model_status=view.result.status, task=result_task, reused=len(reused), M3=before,
                      concentration_states={f'{a}/{b}':n for (a,b),n in sorted(states.items())},
                      max_ir=max(ir,default=None), known_ir=len(ir), points=len(risk.individual_risk),
                      scenarios=len(risk.scenario_fatalities), unknown_scenarios=unknown,
                      positive_fatality_underflows=positive_underflows,
                      fn_points=len(risk.fn_curve), F1=next((p.exceedance_frequency_a_inv for p in risk.fn_curve if p.n_threshold==1),None),
                      exported_result_sha256=saved, archive_sha256=_sha(out), reopened=True)
        report['complete_risk'] = (report['risk_model_status']=='succeeded' and len(ir)==len(risk.individual_risk)
                                   and unknown==0 and len(risk.fn_curve)>0)
        return 0 if report['complete_risk'] else 2
    except Exception:
        report['error'] = traceback.format_exc()
        return 1
    finally:
        (folder / 'check.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
