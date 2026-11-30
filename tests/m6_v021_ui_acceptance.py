"""One-shot UI acceptance for the M3-complete to M6-map chain.

This script uses the current internal-test project and drives the same Qt
buttons and completion callback as an operator; it does not call the solver
service directly.
"""
from pathlib import Path
import sys
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from leak_risk_desktop.trial_window import TrialMainWindow


ROOT = Path(__file__).resolve().parents[2]
PROJECT = (ROOT / '04_计算与测试结果/89_整套内测联动_V0.1/'
           '手动内测项目_20261001_121704/内测项目.json')
OUTPUT = ROOT / '04_计算与测试结果/97_模块6静态扩散结果接入_V0.2/V0.2.1_阻断修复'


def capture(window, name, app):
    app.processEvents()
    target = OUTPUT / name
    if not window.grab().save(str(target)):
        raise RuntimeError(f'截图保存失败：{target}')
    return target


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    window = TrialMainWindow()
    window.resize(1600, 1000)
    window.open_project(PROJECT)
    window.show()
    app.processEvents()

    window.navigate(6)
    page = window.results_framework.overview
    satellite = next(i for i in range(page.regions.count())
                     if page.reader.load(page.regions.itemData(i)).frame.extent == (0., 2440., 0., 1250.))
    page.regions.setCurrentIndex(satellite)
    app.processEvents()
    if page.result_state != '区域不匹配':
        raise AssertionError(page.result_notice.text())
    other = next(i for i in range(1, page.sources.count())
                 if (page.sources.itemData(i, Qt.ItemDataRole.UserRole+3) or {}).get('region_index') is not None)
    page.sources.setCurrentIndex(other)
    app.processEvents()
    if page.switch_result_map.isHidden():
        raise AssertionError('区域不匹配时未提供切换到结果地图的操作。')
    mismatch = capture(window, '31_当前地图结果区域不匹配_明确提示.png', app)

    # Click the newest saved steady scenario's real calculation button.  Move
    # to M6 before processing completion so the live-page refresh is exercised.
    window.navigate(3)
    tasks = window.trial_tasks
    candidates = [(tasks.choice.itemData(i).version, i) for i in range(tasks.choice.count())
                  if tasks.choice.itemData(i) is not None]
    _, newest = max(candidates)
    selected_ref = tasks.choice.itemData(newest)
    tasks.choice.setCurrentIndex(newest)
    matching = [(task, request, state) for task, request, state in window.trial_runs().list()
                if state.get('status') == 'succeeded' and
                request.get('metadata', {}).get('native_reference', {}).get('artifact_id') == selected_ref.artifact_id]
    if matching:
        # A retry after screenshot/QA failure must not repeat an immutable
        # calculation.  Re-enter M6 through its normal preferred-result path.
        task_id, request, state = matching[0]
        window._m6_preferred_task = task_id
        window.navigate(6)
    else:
        before = {task for task, _, _ in window.trial_runs().list()}
        tasks.start.click()
        window.navigate(6)
        deadline = time.monotonic() + 60
        while any(worker.isRunning() for worker in window.trial_workers):
            app.processEvents()
            if time.monotonic() > deadline:
                raise TimeoutError('扩散计算在60秒内未完成。')
            time.sleep(.03)
        app.processEvents()
        after = window.trial_runs().list()
        created = [(task, request, state) for task, request, state in after if task not in before]
        if len(created) != 1:
            raise AssertionError(f'本次界面操作新增任务数量不是1：{len(created)}')
        task_id, request, state = created[0]
    if state.get('status') != 'succeeded':
        raise AssertionError(state)
    if request.get('metadata', {}).get('native_reference', {}).get('artifact_id') != selected_ref.artifact_id:
        raise AssertionError('计算结果未绑定界面所选场景。')

    page = window.results_framework.overview
    if not page.static_result or page.static_result.task_id != task_id:
        raise AssertionError('计算完成后模块6未自动刷新到新结果。')
    if page.context.region_id != page.static_result.region_id:
        raise AssertionError('新结果与当前地图区域不一致。')

    page.layer_controls['gas'].setChecked(False)
    page.layer_controls['h2s'].setChecked(True)
    page.opacity_layer.setCurrentIndex(page.opacity_layer.findData('h2s'))
    page.opacity.setValue(45)
    app.processEvents()
    if set(page.result_artists) != {'h2s'} or abs(page.result_opacity['h2s'] - .55) > 1e-9:
        raise AssertionError('H2S图层开关或透明度未生效。')
    h2s = capture(window, '32_实际计算后_H2S云图_透明度45.png', app)

    page.layer_controls['h2s'].setChecked(False)
    page.layer_controls['gas'].setChecked(True)
    page.opacity_layer.setCurrentIndex(page.opacity_layer.findData('gas'))
    page.opacity.setValue(55)
    app.processEvents()
    if set(page.result_artists) != {'gas'} or abs(page.result_opacity['gas'] - .45) > 1e-9:
        raise AssertionError('天然气图层开关或透明度未生效。')
    gas = capture(window, '33_实际计算后_天然气云图_透明度55.png', app)

    print('task_id=' + task_id)
    print('scenario_artifact=' + selected_ref.artifact_id)
    print('scenario_version=' + str(request['metadata']['scenario_version']))
    print('region_id=' + page.context.region_id)
    print('region_version=' + str(page.context.version))
    print('result_state=' + page.result_state)
    print('h2s_screenshot=' + str(h2s))
    print('gas_screenshot=' + str(gas))
    print('mismatch_screenshot=' + str(mismatch))
    window.confirm_unsaved = lambda: 'discard'
    window.close()
    app.processEvents()


if __name__ == '__main__':
    main()
