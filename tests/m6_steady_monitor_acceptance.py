"""Focused acceptance for the Module-6 steady monitoring-point chart.

Uses a copied real steady project/result and never invokes a solver.
"""
from __future__ import annotations

import csv
from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile

from PySide6.QtWidgets import QApplication

from leak_risk_desktop.trial_window import TrialMainWindow
from modules.module1_basic_data.monitor_points import MonitorPointRepository, MonitorPointService


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT/'案例测试'/'测试稳态扩散-1.json'
DYNAMIC_SOURCE = ROOT/'案例测试'/'测试动态扩散-1.json'
OUTPUT = ROOT/'04_计算与测试结果'/'106_稳态监测点浓度柱状图_V0.1'


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def protected_paths(document):
    result_root = SOURCE.with_suffix('.internal_runs')
    paths = [SOURCE, Path(document['m1_database'])]
    paths.extend(path for path in result_root.rglob('*') if path.is_file())
    paths.extend(path for path in Path(document['asset_root']).rglob('*') if path.is_file())
    return tuple(paths)


def clone_project(run_dir: Path):
    source_document = json.loads(SOURCE.read_text(encoding='utf-8'))
    project = run_dir/'稳态监测点柱状图验收副本.json'
    database = run_dir/'稳态监测点柱状图验收副本.m1.sqlite'
    assets = run_dir/'稳态监测点柱状图验收副本.assets'
    runs = project.with_suffix('.internal_runs')
    shutil.copy2(source_document['m1_database'], database)
    shutil.copytree(source_document['asset_root'], assets)
    shutil.copytree(SOURCE.with_suffix('.internal_runs'), runs)
    source_document['name'] = '稳态监测点柱状图验收副本'
    source_document['m1_database'] = str(database)
    source_document['asset_root'] = str(assets)
    # Module 6 reads the immutable run inputs/results.  Scenario references are
    # irrelevant here and are omitted so the copy cannot write original files.
    source_document['scenario_refs'] = []
    project.write_text(json.dumps(source_document, ensure_ascii=False, indent=2), encoding='utf-8')
    return project, database, source_document


def clone_dynamic_project(run_dir: Path):
    document = json.loads(DYNAMIC_SOURCE.read_text(encoding='utf-8'))
    project = run_dir/'动态展示回归副本.json'
    document['name'] = '动态展示回归副本'
    document['scenario_refs'] = []
    project.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding='utf-8')
    shutil.copytree(DYNAMIC_SOURCE.with_suffix('.internal_runs'), project.with_suffix('.internal_runs'))
    return project


def add_points(database: Path, document):
    request_path = next((SOURCE.with_suffix('.internal_runs')).glob('*/request.json'))
    request = json.loads(request_path.read_text(encoding='utf-8'))
    region = next(item for item in request['metadata']['source_records']
                  if item['source_type'] == 'm1_region_selection')
    repository = MonitorPointRepository(database, readonly=False)
    service = MonitorPointService(repository, owner_workspace_id=document['workspace_id'])
    try:
        points = (
            service.save(region_id=region['record_id'], region_version=int(region['version']),
                         name='源区监测点', x_m=1210.0, y_m=730.0, height_m=3.0),
            service.save(region_id=region['record_id'], region_version=int(region['version']),
                         name='下风向较长名称监测点', x_m=1212.5, y_m=732.5, height_m=3.0),
            service.save(region_id=region['record_id'], region_version=int(region['version']),
                         name='高度不匹配监测点', x_m=1210.0, y_m=730.0, height_m=1.5),
        )
    finally:
        repository.close()
    return points


def close_window(window, app):
    window.confirm_unsaved = lambda: 'discard'
    window.close()
    app.processEvents()


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    document = json.loads(SOURCE.read_text(encoding='utf-8'))
    before = {path: digest(path) for path in protected_paths(document)}
    run_dir = Path(tempfile.mkdtemp(prefix='verification-', dir=OUTPUT))
    project, database, copied_document = clone_project(run_dir)
    points = add_points(database, copied_document)

    app = QApplication.instance() or QApplication([])
    window = TrialMainWindow()
    window.open_project(str(project))
    window.navigate(6)
    framework = window.results_framework
    framework.tabs.setCurrentIndex(1)
    framework.gas_tabs.setCurrentIndex(0)
    page = framework.steady_page
    page.reload()
    app.processEvents()

    assert framework.gas_tabs.tabText(0) == '稳态监测点浓度'
    assert page.overview.static_result is not None
    assert len(page.samples) == 3
    gas_order = [item.monitor_id for item in page.samples]
    gas = {item.monitor_name: item for item in page.samples}
    result = page.overview.static_result
    gas_layer = result.layers['gas']
    max_index = tuple(int(value) for value in __import__('numpy').unravel_index(
        __import__('numpy').nanargmax(gas_layer.values), gas_layer.values.shape))
    assert gas['源区监测点'].value == float(gas_layer.values[max_index])
    assert gas['源区监测点'].unit == 'kg/m³'
    assert gas['高度不匹配监测点'].value is None
    assert '1.5 m' in gas['高度不匹配监测点'].reason and '3 m' in gas['高度不匹配监测点'].reason

    page.component.setCurrentIndex(page.component.findData('h2s'))
    app.processEvents()
    h2s_order = [item.monitor_id for item in page.samples]
    h2s = {item.monitor_name: item for item in page.samples}
    assert h2s_order == gas_order
    assert h2s['源区监测点'].unit == 'mg/m³'
    assert h2s['源区监测点'].value == float(result.layers['h2s'].values[max_index])
    assert '原始稳态浓度网格' in page.notice.text()

    framework.overview.sources.setCurrentIndex(0)
    app.processEvents()
    assert framework.overview.static_result is None and not page.samples
    assert '选择' in page.notice.text() or '完成稳态计算' in page.notice.text()
    page.reload(preferred_task=result.task_id)
    app.processEvents()
    assert page.overview.static_result is not None and len(page.samples) == 3

    exports = {}
    for key in ('h2s', 'gas'):
        page.component.setCurrentIndex(page.component.findData(key))
        app.processEvents()
        destination = run_dir/f'export_{key}'
        outputs = page.export_to(destination)
        assert outputs['image'].is_file() and outputs['table'].is_file()
        rows = list(csv.reader(outputs['table'].open(encoding='utf-8-sig')))
        assert ['物质', '硫化氢' if key == 'h2s' else '天然气'] in rows
        assert ['单位', result.layers[key].unit] in rows
        assert any(row and row[0] == '取值方式' and '未使用平滑显示图像' in row[1] for row in rows)
        exports[key] = {name: str(path) for name, path in outputs.items()}

    page.component.setCurrentIndex(page.component.findData('gas'))
    window.resize(1500, 900)
    window.show()
    app.processEvents()
    screenshot = OUTPUT/'01_稳态监测点浓度柱状图.png'
    assert window.grab().save(str(screenshot))

    # Reset and reload the same copied project: no stale samples or selection
    # may survive outside its project/result identity.
    framework.reset()
    assert not framework.steady_page.samples
    framework.reload()
    framework.tabs.setCurrentIndex(1)
    framework.gas_tabs.setCurrentIndex(0)
    app.processEvents()
    assert len(framework.steady_page.samples) == 3

    framework.tabs.setCurrentIndex(4)
    app.processEvents()
    data_output_preserved = (
        framework.tabs.tabText(4) == '数据输出'
        and framework.browser.isVisible()
        and framework.browser.list.count() > 0
        and framework.browser.tabs.tabText(1) == '数值表'
    )
    close_window(window, app)

    dynamic_project = clone_dynamic_project(run_dir)
    dynamic_window = TrialMainWindow()
    dynamic_window.open_project(str(dynamic_project))
    dynamic_window.navigate(6)
    dynamic_framework = dynamic_window.results_framework
    dynamic_framework.tabs.setCurrentIndex(1)
    dynamic_framework.gas_tabs.setCurrentIndex(1)
    dynamic = dynamic_framework.dynamic_page
    dynamic.reload()
    app.processEvents()
    assert dynamic.result is not None and len(dynamic._frames()) > 1
    assert dynamic.result.receptors
    dynamic.start()
    assert dynamic.playing and dynamic.timer.isActive()
    dynamic.stop()
    assert not dynamic.playing and not dynamic.timer.isActive()
    dynamic.timeline.setValue(1)
    dynamic._redraw_curve()
    assert dynamic.curve_fig.axes and len(dynamic.curve_fig.axes[0].lines) >= 2
    dynamic.show_receptor_curve()
    app.processEvents()
    assert dynamic.curve_dialog.isVisible()
    dynamic.curve_dialog.hide()
    dynamic_playback_preserved = True
    close_window(dynamic_window, app)

    after = {path: digest(path) for path in before}
    assert before == after
    report = {
        'source_project': str(SOURCE),
        'verification_copy': str(project),
        'steady_task': result.task_id,
        'scenario_id': result.scenario_id,
        'scenario_version': result.scenario_version,
        'grid_shape': list(result.layers['gas'].values.shape),
        'evaluation_height_m': result.evaluation_height_m,
        'monitor_order': [point.name for point in points],
        'gas_unit': result.layers['gas'].unit,
        'h2s_unit': result.layers['h2s'].unit,
        'gas_values': {name: item.value for name, item in gas.items()},
        'h2s_values': {name: item.value for name, item in h2s.items()},
        'missing_reason': gas['高度不匹配监测点'].reason,
        'exports': exports,
        'dynamic_playback_preserved': dynamic_playback_preserved,
        'data_output_preserved': data_output_preserved,
        'solver_started': False,
        'protected_hashes_unchanged': True,
        'screenshot': str(screenshot),
    }
    (OUTPUT/'定向验收结果.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
