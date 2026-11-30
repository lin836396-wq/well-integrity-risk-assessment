"""Fixed portable acceptance scenario using a private import of the four-weather QA project."""
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time
import traceback

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLabel, QMessageBox

from .project_locations import write_import_root
from .project_transfer import check_archive, export_project
from .saved_risk_overlay_store import load_overlay
from .trial_window import TrialMainWindow


def _verify_station_pair(runs, parent):
    """Repeat the original 275-degree native input in the installed application."""
    from common.windows_io import io_path
    from modules.module3_dispersion.degadis.parser import parse_b9_listing
    from .weather_batch import WeatherCombination, run_batch

    case = WeatherCombination(wind_direction_deg=275, wind_speed_m_s=5, wind_speed_bin='5 m/s',
                              stability_class='C', joint_probability=1, calm_flag=False,
                              source_id='original')
    batch = run_batch(runs, parent, (case,), retry_failed=True)
    record = batch['cases'][case.case_id]
    assert record['status'] == 'succeeded', record
    task_dir = io_path(runs.root / record['attempts'][-1], child_room=100)
    original_input = '314f43db9a04e4bcb430dc484dd881662524eb3d63602731d7bd23271b63749e'
    raw = next(path.parent for path in (task_dir / 'diagnostic_output').glob('*/dgdiag1.inp')
               if hashlib.sha256(path.read_bytes()).hexdigest() == original_input)
    sr3 = parse_b9_listing(raw / 'dgdiag1.Sr3')
    listing = parse_b9_listing(raw / 'dgdiag1.lis')
    rows = [r for r in sr3.rows if 393.5 <= r.distance_m < 394.5]
    assert [r.mass_concentration_kg_m3 for r in rows] == [.01525, .01524]
    assert rows[0].distance_m < rows[1].distance_m
    def pairs(profile):
        return [(r.distance_m, r.mass_concentration_kg_m3) for r in profile.rows]
    assert pairs(sr3) == pairs(listing)
    archived = json.loads((raw / 'run_result.json').read_text(encoding='utf-8'))
    assert pairs(sr3) == [(r['distance_m'], r['mass_concentration_kg_m3'])
                          for r in archived['parsed_profile']['rows']]
    return dict(task=record['attempts'][-1], input_sha256=original_input,
                solver_hashes=archived['executable_hashes'],
                rows=[(r.distance_m, r.mass_concentration_kg_m3) for r in rows])


def run(app, package, destination):
    package = Path(package).resolve(strict=True)
    folder = Path(destination).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    os.environ['WELLSTATIONRISK_SETTINGS_DIR'] = str(folder / 'settings')
    write_import_root(folder)
    report = {'frozen': bool(getattr(sys, 'frozen', False)), 'executable': sys.executable,
              'software_version': app.applicationVersion(), 'stages': []}

    def mark(name):
        report['stages'].append(name)
        (folder / 'check.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')

    def capture_modal():
        modal = app.activeModalWidget()
        if isinstance(modal, QMessageBox):
            report.setdefault('dialogs', []).append(modal.text())
            modal.reject()

    watcher = QTimer()
    watcher.timeout.connect(capture_modal)
    watcher.start(150)
    mark('starting')

    def until(ready, label, timeout=300):
        deadline = time.monotonic() + timeout
        while not ready():
            app.processEvents()
            if time.monotonic() > deadline:
                raise TimeoutError(label)
            time.sleep(.02)
        app.processEvents()

    def open_copy(archive, root):
        window = TrialMainWindow()
        window.resize(1440, 900)
        window.show()
        assert window._begin_project_load('package', archive, root)
        until(lambda: window._project_load_worker is None, 'project import')
        assert window.session.path and window.session.path.is_relative_to(root), window.session.path
        return window

    try:
        window = open_copy(package, folder / '中文工程副本')
        report['sidebar'] = window.findChild(QLabel, 'SidebarFootnote').text()
        assert app.applicationVersion() in report['sidebar']
        mark('import')
        window.navigate(1)
        window.navigate(2)
        assert window.scenarios.history.count() > 0
        window.navigate(3)
        runs = window.trial_runs()
        old = {t for t, _, _ in runs.list()}
        window.trial_tasks.run_selected()
        worker = window.trial_workers[-1]
        task = worker.task
        until(lambda: not worker.isRunning(), 'consequence')
        request, state = runs.read(task)
        assert task not in old and state['status'] == 'succeeded', state
        report['consequence_task'] = task
        window.trial_tasks.view_result()
        overview = window.results_framework.overview
        assert overview.static_result and overview.static_result.task_id == task
        assert 'gas' in overview.static_result.layers
        overview.canvas.draw()
        mark('consequence')
        report['station_pair_275_5'] = _verify_station_pair(runs, task)
        mark('275 degrees at 5 m/s')
        window.navigate(4)
        window.navigate(5)
        page = window.risk_page
        page.open_wind_rose_risk()
        dialog = page._wind_rose_dialog
        dialog.use_saved.click()
        assert dialog.document and len(dialog.document.active_records) == 4
        assert dialog.source.currentData() == task, (task, dialog.source.currentData(), dialog.source_note.text())
        report['risk_base'] = dialog.source.currentData()
        dialog.start.click()
        assert dialog.worker is not None, dialog.status.text()
        until(lambda: dialog.worker is None, 'wind rose risk')
        assert dialog.progress.value() == 100, dialog.status.text()
        dialog.close()
        view = window.results_framework.risk_results_page
        assert view.result and view.request
        risk_task = view.records.currentData()
        risk = view.result.result
        assert len(risk.scenario_fatalities) == 4
        source_tasks = view.request.source_tasks
        assert len(set(source_tasks)) == 4 and old.isdisjoint(source_tasks)
        for weather_task in source_tasks:
            weather_request, weather_state = runs.read(weather_task)
            assert weather_state['status'] == 'succeeded'
            assert weather_request['metadata']['source_task_id'] == task
        report['new_weather_tasks'] = list(source_tasks)
        for point in risk.fn_curve:
            expected = math.fsum(row.annual_frequency for row in risk.scenario_fatalities
                                 if (1 if getattr(row, 'expected_fatalities_underflow', False)
                                     else math.ceil(row.expected_fatalities)) >= point.n_threshold)
            assert math.isclose(point.exceedance_frequency_a_inv, expected, rel_tol=1e-12)
        report['F1'] = next(p.exceedance_frequency_a_inv for p in risk.fn_curve if p.n_threshold == 1)
        assert math.isclose(report['F1'], 6e-5, rel_tol=1e-12)
        report['risk_task'] = risk_task
        report['max_ir'] = max(p.risk_a_inv for p in risk.individual_risk if p.risk_a_inv is not None)
        assert report['max_ir'] > 0
        view.tabs.setCurrentIndex(0)
        assert view.map.grid is not None
        view.map.canvas.draw()
        view.tabs.setCurrentIndex(1)
        view.canvas.draw()
        assert view.fig.axes[0].get_xscale() == 'log' and any(p.exceedance_frequency_a_inv > 0 for p in risk.fn_curve)
        mark('risk maps and FN')
        result_dir = folder / '结果导出'
        view.export_to(result_dir)
        assert len(list(result_dir.glob('*.png'))) == 2 and list(result_dir.glob('*风险数值.json'))
        window.navigate(5)
        page.open_saved_risk_overlay()
        panel = page.saved_overlay
        until(lambda: panel.worker is None, 'overlay sources')
        idx = next(i for i, row in enumerate(panel.rows) if row.task == risk_task and row.wind_rose)
        panel.table.item(idx, 0).setCheckState(Qt.CheckState.Checked)
        panel.buttons['叠加计算'].click()
        until(lambda: panel.worker is None, 'overlay calculation')
        assert panel.output and panel.output['branches'] == 4, panel.note.text()
        panel.open_results.click()
        graph = view.saved_overlay
        assert graph.output and graph.fn_levels and graph.map.grid is not None
        graph.canvas.draw()
        graph.map.canvas.draw()
        overlay_task = graph.output['calculation_run_id']
        report['overlay_task'] = overlay_task
        report['fn_levels'] = graph.fn_levels
        mark('overlay')
        assert window.save_project()
        archive = export_project(window.session.path, folder / '全流程回读.wsrproject',
                                 editor_state=window.fire_page.export_editor(), risk_editor_state=page.export_editor())
        check_archive(archive)
        digest = hashlib.sha256((runs.root / overlay_task / 'result.json').read_bytes()).hexdigest()
        assert window.close()
        window = open_copy(archive, folder / '导出后重开')
        reopened = window.trial_runs()
        saved = load_overlay(reopened, overlay_task)
        assert saved['values'] == graph.output['values'] and saved['fn'] == graph.output['fn']
        assert hashlib.sha256((reopened.root / overlay_task / 'result.json').read_bytes()).hexdigest() == digest
        assert window.close()
        mark('export and reopen')
        return 0
    except Exception:
        report['error'] = traceback.format_exc()
        mark('failed')
        return 1
