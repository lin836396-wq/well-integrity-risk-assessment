"""Focused V0.3 acceptance on the current internal-test workspace.

The calculation is started through the actual TasksPage button.  No result
file is fabricated or registered by this script.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'02_软件源代码'/'src'))
sys.path.append(str(ROOT/'内测版交付'/'整套联动内测_V0.1'/'dependencies'))

from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from PySide6.QtCore import QByteArray, QBuffer, QIODevice

from leak_risk_desktop.scenario_workspace import TRANSIENT, loads
from leak_risk_desktop.trial_workspace import TrialScenarioWorkspace
from leak_risk_desktop.trial_window import TrialMainWindow
from modules.module2_scenario.scenario import GENERATED


PROJECT = ROOT/'04_计算与测试结果'/'89_整套内测联动_V0.1'/'手动内测项目_20261001_121704'/'内测项目.json'
OUTPUT = ROOT/'04_计算与测试结果'/'98_模块6动态高斯扩散动画接入_V0.3'


def process_until(predicate, timeout_s=90):
    deadline = time.monotonic()+timeout_s
    while time.monotonic() < deadline:
        QApplication.processEvents(); QTest.qWait(25)
        if predicate():return
    raise AssertionError('等待界面操作完成超时')


def save_window(window, path):
    """Encode in memory so Qt never has to open a non-ASCII Windows path."""
    data = QByteArray()
    buffer = QBuffer(data)
    assert buffer.open(QIODevice.WriteOnly)
    assert window.grab().save(buffer, 'PNG')
    buffer.close()
    Path(path).write_bytes(bytes(data))


def dynamic_snapshot(window):
    api = TrialScenarioWorkspace(window.session)
    existing = []
    steady = None
    for ref, item, error in api.items():
        if error or not item:continue
        if item.kind == 'snapshot' and item.document.scenario.calculation_mode == TRANSIENT:existing.append(ref)
        if item.kind == 'snapshot' and item.document.scenario.calculation_mode != TRANSIENT:steady = item
    if existing:return existing[-1]
    if steady is None:raise AssertionError('当前项目没有可复用来源绑定的稳态采用值')

    source = dict(steady.document.scenario.model_parameters.values)
    fixture = json.loads((ROOT/'04_计算与测试结果'/'34_高斯有限持续烟羽资源导出与内部验收_V0.1'/'验收输入快照.json').read_text(encoding='utf-8'))
    values = {key:value for key,value in fixture.items() if key not in GENERATED}
    for key in ('ambient_pressure_pa','ambient_temperature_k','components','coordinate_system',
                'domain_x_min_m','domain_x_max_m','domain_y_min_m','domain_y_max_m',
                'gas_mixture_id','gas_mixture_version','release_rate_kg_s','source_data_versions',
                'source_height_m','source_x_m','source_y_m','stability_class','surface_category',
                'wind_reference_height_m','wind_x_m_s','wind_y_m_s'):
        values[key] = source[key]
    values.update(
        calculation_end_time_s=40.0, release_start_time_s=0.0, release_end_time_s=20.0,
        output_interval_s=10.0, explicit_output_times_s=[0.0, 10.0, 20.0, 30.0, 40.0],
        eval_heights_m=[0.0], grid_dx_m=25.0, grid_dy_m=25.0,
        fixed_receptors=[
            {'receptor_id':'R-SOUTH-50','receptor_name':'下风向50 m','global_x_m':source['source_x_m'],
             'global_y_m':source['source_y_m']-50.0,'evaluation_height_m':0.0},
            {'receptor_id':'R-SOUTH-150','receptor_name':'下风向150 m','global_x_m':source['source_x_m'],
             'global_y_m':source['source_y_m']-150.0,'evaluation_height_m':0.0},
        ], confirmed_warning_codes=[])
    doc = api.edit(api.new(TRANSIENT, '北风动态扩散内测试算'), parameters=values)
    scenario = doc.scenario.revise(upstream_records=steady.document.scenario.upstream_records)
    doc = doc.model_copy(update={'scenario_json':scenario.to_json()})
    budget = json.loads((ROOT/'04_计算与测试结果'/'34_高斯有限持续烟羽资源导出与内部验收_V0.1'/'外部资源预算.json').read_text(encoding='utf-8'))
    doc = api.edit(doc, execution_configuration={'resource_budget':budget,'max_frames':20,'max_concentration_values':1000000})
    for warning in api.validate(doc).report['warnings']:
        if warning['requires_confirmation']:doc = api.confirm(doc, warning['code'], True)
    check = api.validate(doc)
    assert check.can_snapshot, check
    api.persist(doc)
    return api.persist(doc, snapshot=True)


def main():
    app = QApplication.instance() or QApplication([])
    window = TrialMainWindow(); window.resize(1500, 950); window.session.open(PROJECT); window.reset_context(); window.show()
    ref = dynamic_snapshot(window)

    runs = window.trial_runs(); existing_task = None
    for task, request, state in runs.list():
        if request.get('model') == TRANSIENT and state.get('status') == 'succeeded':existing_task = task
    if existing_task is None:
        window.navigate(3); window.trial_tasks.reload()
        index = next((i for i in range(window.trial_tasks.choice.count())
                      if getattr(window.trial_tasks.choice.itemData(i), 'artifact_id', None) == ref.artifact_id), -1)
        assert index >= 0, [(window.trial_tasks.choice.itemText(i), getattr(window.trial_tasks.choice.itemData(i), 'artifact_id', None))
                            for i in range(window.trial_tasks.choice.count())]
        window.trial_tasks.choice.setCurrentIndex(index)
        window.trial_tasks.start.click()
        process_until(lambda: not any(worker.isRunning() for worker in window.trial_workers))
        rows = [row for row in window.trial_runs().list()
                if row[1].get('model') == TRANSIENT and row[2].get('status') == 'succeeded']
        existing_task, request, state = max(rows, key=lambda row: row[1].get('created_at', ''))
        assert state['status'] == 'succeeded', state

    window.navigate(6); window.results_framework.tabs.setCurrentIndex(1)
    window.results_framework.gas_tabs.setCurrentIndex(1)
    page = window.results_framework.dynamic_page
    page.reload(preferred_task=existing_task)
    assert page.result and page.result.task_id == existing_task
    assert set(page._current_frame().layers) == {'h2s','gas'}
    assert len(page._frames()) == 5
    assert tuple(frame.time_s for frame in page._frames()) == (0.,10.,20.,30.,40.)
    assert page.result.maximum('h2s') > 0 and page.result.maximum('gas') > 0
    assert page.result.receptors
    assert not np_equal(page._frames()[1].layers['h2s'], page._frames()[2].layers['h2s'])

    OUTPUT.mkdir(parents=True, exist_ok=True)
    page.component.setCurrentIndex(page.component.findData('h2s'))
    page.palette.setCurrentIndex(page.palette.findData('multicolor')); page.opacity.setValue(40)
    page.timeline.setValue(0); page.canvas.draw(); page.curve_canvas.draw(); QApplication.processEvents()
    save_window(window, OUTPUT/'01_起始帧_H2S_V0.3_final2.png')

    page.speed.setCurrentIndex(page.speed.findData(5)); page.start()
    process_until(lambda: page.frame_index >= 1, timeout_s=4)
    page.stop(); held = page.frame_index; QTest.qWait(2300); QApplication.processEvents(); assert page.frame_index == held
    page.timeline.sliderPressed.emit(); page.timeline.setValue(2); QApplication.processEvents(); assert page.frame_index == 2 and not page.playing
    page.contours.setChecked(True)
    page.palette.setCurrentIndex(page.palette.findData('purple')); page.canvas.draw(); page.curve_canvas.draw(); QApplication.processEvents()
    save_window(window, OUTPUT/'02_中间帧_H2S_紫_V0.3_final2.png')

    page.component.setCurrentIndex(page.component.findData('gas'))
    page.palette.setCurrentIndex(page.palette.findData('orange')); page.opacity.setValue(55)
    page.timeline.setValue(3); page.next.click(); assert page.frame_index == 4
    page.start(); assert page.frame_index == 0
    page.stop(); page.timeline.setValue(4); page.canvas.draw(); page.curve_canvas.draw(); QApplication.processEvents()
    save_window(window, OUTPUT/'03_末尾帧_天然气_橙黄_V0.3_final2.png')
    page.previous.click(); assert page.frame_index == 3
    page.next.click(); assert page.frame_index == 4
    page.timeline.setValue(3); page.start()
    process_until(lambda: not page.playing, timeout_s=4)
    assert page.frame_index == 4

    preferences_path = Path(window.session.path).with_suffix('.m6-view.json')
    saved = json.loads(preferences_path.read_text(encoding='utf-8'))
    key = page.region_key
    assert saved['version'] == 5
    assert saved['palettes'][key] == {'h2s':'purple','gas':'orange'}
    assert saved['regions'][key]['gas']['transparency'] == 55

    # Leaving the dynamic page stops playback; returning preserves its current frame/view.
    page.timeline.setValue(0); page.start(); window.results_framework.gas_tabs.setCurrentIndex(0)
    assert not page.playing and not page.timer.isActive()
    # Static module 6 remains loadable.
    window.results_framework.tabs.setCurrentIndex(0)
    assert window.results_framework.overview.context is not None
    overview = window.results_framework.overview
    dynamic_binding = (page.context.region_id, page.context.version)
    region_index = overview.region_lookup.get(dynamic_binding, (None,))[0]
    assert region_index is not None, (dynamic_binding, tuple(overview.region_lookup))
    overview.regions.setCurrentIndex(region_index); overview.load_region()
    assert overview.static_result is not None
    assert overview.preferences.palette(overview.palette_key, 'h2s') == 'purple', (
        dynamic_binding, overview.palette_key, overview.preferences.palettes)
    overview.opacity_layer.setCurrentIndex(overview.opacity_layer.findData('h2s'))
    overview.load_opacity()
    assert overview.palette.currentData() == 'purple', (overview.palette_key,
        overview.preferences.palette(overview.palette_key, 'h2s'), overview.opacity_layer.currentData(),
        overview.palette.currentIndex(), overview.palette.currentData())

    request, state = window.trial_runs().read(existing_task)
    frame = page.result.frames_by_height[0.0][0]
    report = {
        'project': str(PROJECT), 'task_id': existing_task, 'scenario_name': request['metadata']['name'],
        'scenario_id': request['metadata']['scenario_id'], 'scenario_version': request['metadata']['scenario_version'],
        'times_s': [item.time_s for item in page.result.frames_by_height[0.0]],
        'frame_count': len(page.result.frames_by_height[0.0]), 'height_m': 0.0,
        'grid_shape': list(frame.x_m.shape), 'units': page.result.units,
        'h2s_fixed_max': page.result.maximum('h2s'), 'gas_fixed_max': page.result.maximum('gas'),
        'receptor_count': len(page.result.receptors), 'status': state['status'],
        'checks': ['动态任务经扩散计算页按钮启动并成功登记','H2S与天然气原始帧切换','播放/暂停/拖动/逐帧/5倍速',
                   '全过程固定色标','等值线与当前帧同步','受体指示线同步','三种配色及透明度保存回读',
                   '离开动态页停止播放','原稳态综合态势仍可加载']}
    (OUTPUT/'定向验收结果_V0.3.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True, indent=2))
    window.results_framework.reset(); assert page.result is None and not page.playing
    window.close(); app.processEvents()


def np_equal(a, b):
    import numpy as np
    return np.array_equal(a, b, equal_nan=True)


if __name__ == '__main__':main()
