"""Explicit release QA entry; opens an existing project and never solves."""
import json
import os
from pathlib import Path
import sys


def main(project, output, forbidden):
    output = Path(output).resolve(); output.mkdir(parents=True, exist_ok=True)
    forbidden = os.path.normcase(os.path.abspath(forbidden))
    blocked = []
    def audit(event, args):
        if event in ('open','os.listdir','os.scandir') and args and isinstance(args[0], (str, bytes, os.PathLike)):
            path = os.path.normcase(os.path.abspath(os.fsdecode(args[0])))
            if path == forbidden or path.startswith(forbidden+os.sep):
                blocked.append(path)
                raise PermissionError('验收禁止访问原开发目录：'+path)
    sys.addaudithook(audit)
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    from .trial_window import TrialMainWindow
    from .trial_workspace import TrialScenarioWorkspace
    from .trial_service import TrialRuns
    from .project_transfer import inventory, export_project, import_project
    os.environ['WELLSTATIONRISK_SETTINGS_DIR'] = str(output/'preferences')
    app = QApplication.instance() or QApplication([])
    window = TrialMainWindow(); window.resize(1440,900)
    report = dict(project=str(project), frozen=bool(getattr(sys,'frozen',False)), executable=sys.executable,
                  solver_started=False, forbidden_directory=forbidden)
    try:
        if getattr(sys,'frozen',False):
            package=export_project(project,output/'验证迁移.wsrproject')
            project=import_project(package,output/'再次导入 中文目录')
            report['frozen_export_import'] = True
        assert window.open_project(str(project), readonly=True)
        window.show(); app.processEvents()
        rows = TrialScenarioWorkspace(window.session).items()
        assert rows and all(not error for _,_,error in rows), str([(r.artifact_id,e) for r,_,e in rows if e])
        report['scene_revisions'] = len(rows)
        window.navigate(2); app.processEvents()
        window.navigate(3); app.processEvents()
        report['calculation_page_opened'] = True
        window.navigate(6); framework=window.results_framework
        overview=framework.overview
        assert overview.context is not None
        overview.context.read_raster()
        report['map_loaded'] = True
        runs = TrialRuns(project)
        states = runs.list()
        report['runs'] = [{ 'task':t, 'model':r.get('model'), 'status':s['status']} for t,r,s in states]
        assert all(s['status'] != 'unavailable' for _,_,s in states)
        models={r['model'] for _,r,s in states if s['status']=='succeeded'}
        if 'gaussian_briggs_v1.1' in models:
            assert overview.static_result is not None
            framework.tabs.setCurrentIndex(1); framework.gas_tabs.setCurrentIndex(0)
            steady=framework.steady_page; steady.reload(); app.processEvents()
            assert steady.overview.static_result is not None
            report['steady_monitor_samples'] = len(steady.samples)
            window.grab().save(str(output/'稳态监测点.png'))
        if 'gaussian_transient_plume_v0.1' in models:
            framework.tabs.setCurrentIndex(1); framework.gas_tabs.setCurrentIndex(1)
            dynamic=framework.dynamic_page; dynamic.reload(); app.processEvents()
            assert dynamic.result is not None and len(dynamic._frames())>1
            report['dynamic_frames'] = len(dynamic._frames())
            dynamic.start(); assert dynamic.playing and dynamic.timer.isActive()
            # Trigger the configured Qt timer without waiting 30 real seconds.
            before = dynamic.frame_index
            dynamic.timer.setInterval(1); QTest.qWait(120); app.processEvents()
            assert dynamic.frame_index > before
            dynamic.stop()
            report['playback_control'] = True
            dynamic.show_receptor_curve(); app.processEvents()
            report['monitor_curve_visible'] = dynamic.curve_dialog.isVisible()
            window.grab().save(str(output/'动态扩散.png'))
            if dynamic.curve_dialog.isVisible():
                dynamic.curve_dialog.grab().save(str(output/'监测点曲线.png')); dynamic.curve_dialog.hide()
        inventory(project)
        # Exercise the missing-file path only on our newly imported QA copy.
        if getattr(sys,'frozen',False):
            missing = Path(window.session.document.scenario_refs[0].path)
            held = missing.with_name(missing.name+'.qa-held')
            missing.rename(held)
            try:
                try:
                    inventory(project)
                except ValueError as exc:
                    message = str(exc)
                    assert '缺失' in message and missing.name in message
                    assert '定位原项目配套目录' in message
                    report['missing_dependency_message'] = message
                else:
                    raise AssertionError('缺失依赖未被拦截')
            finally:
                held.rename(missing)
        assert not blocked, '存在对原目录的访问尝试'
        report['original_directory_accesses'] = blocked
        report['passed'] = True
    except Exception as exc:
        report['passed'] = False; report['error'] = repr(exc); report['original_directory_accesses'] = blocked
        raise
    finally:
        (output/'validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        window.confirm_unsaved=lambda:'discard'; window.close(); app.processEvents()
    return 0
