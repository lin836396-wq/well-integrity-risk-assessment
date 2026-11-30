"""Focused display-only smoothing acceptance using copies of current real results."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '02_软件源代码' / 'src'))
sys.path.append(str(ROOT / '内测版交付' / '整套联动内测_V0.1' / 'dependencies'))

import numpy as np
from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from leak_risk_desktop.scenario_workspace import TRANSIENT
from leak_risk_desktop.trial_window import TrialMainWindow


OUTPUT = ROOT / '04_计算与测试结果' / '104_浓度云图空间平滑显示_V0.1'
DYNAMIC_PROJECT = ROOT / '案例测试' / '测试动态扩散-1.json'
STATIC_PROJECT = ROOT / '案例测试' / '测试稳态扩散-1.json'


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def save_widget(widget, path: Path) -> None:
    data = QByteArray()
    buffer = QBuffer(data)
    assert buffer.open(QIODevice.WriteOnly)
    assert widget.grab().save(buffer, 'PNG')
    buffer.close()
    path.write_bytes(bytes(data))


def process_until(predicate, timeout_s: float) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QApplication.processEvents()
        QTest.qWait(25)
        if predicate():
            return
    raise AssertionError('动画未在预期时间内前进')


def project_copy(source: Path, destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    copied = destination / source.name
    shutil.copy2(source, copied)
    stem = source.stem
    for suffix in ('.m1.sqlite',):
        candidate = source.with_name(stem + suffix)
        if candidate.exists():
            shutil.copy2(candidate, destination / candidate.name)
    for suffix in ('.assets', '.scenarios', '.internal_runs'):
        candidate = source.with_name(stem + suffix)
        if candidate.exists():
            shutil.copytree(candidate, destination / candidate.name)
    return copied


def capture_static(app: QApplication, project: Path, report: dict) -> None:
    window = TrialMainWindow()
    window.resize(1500, 950)
    window.session.open(project)
    window.reset_context()
    window.show()
    window.navigate(6)
    app.processEvents()
    page = window.results_framework.overview
    page.reload()
    app.processEvents()
    assert page.static_result is not None
    source_hash = sha256(Path(page.static_result.layers['h2s'].source_reference))
    original_maxima = {key: float(np.nanmax(layer.values)) for key, layer in page.static_result.layers.items()}
    original_arrays = {key: layer.values.copy() for key, layer in page.static_result.layers.items()}
    page.preferences.path = OUTPUT / 'static-display-preferences.json'

    screenshots = []
    for key, title in (('h2s', 'H2S'), ('gas', '天然气')):
        page.values()['h2s']['visible'] = key == 'h2s'
        page.values()['gas']['visible'] = key == 'gas'
        page.opacity_layer.setCurrentIndex(page.opacity_layer.findData(key))
        page.load_opacity()
        page.fit_map()
        baseline_view = page._view_limits
        for enabled, suffix in ((False, '原始网格'), (True, '平滑显示')):
            page.smooth.setChecked(enabled)
            page.redraw()
            page.canvas.draw()
            app.processEvents()
            assert page._view_limits == baseline_view
            path = OUTPUT / f'01_稳态_{title}_{suffix}.png'
            save_widget(window, path)
            screenshots.append(path.name)
    assert source_hash == sha256(Path(page.static_result.layers['h2s'].source_reference))
    for key, layer in page.static_result.layers.items():
        assert np.array_equal(layer.values, original_arrays[key], equal_nan=True)
        assert float(np.nanmax(layer.values)) == original_maxima[key]
    report['static'] = {
        'project': str(STATIC_PROJECT),
        'task_id': page.static_result.task_id,
        'grid_shape': list(page.static_result.layers['h2s'].values.shape),
        'maxima_unchanged': original_maxima,
        'result_sha256_unchanged': source_hash,
        'screenshots': screenshots,
    }
    window.close()
    app.processEvents()


def capture_dynamic(app: QApplication, project: Path, report: dict) -> None:
    window = TrialMainWindow()
    window.resize(1500, 950)
    window.session.open(project)
    window.reset_context()
    window.show()
    rows = [row for row in window.trial_runs().list()
            if row[1].get('model') == TRANSIENT and row[2].get('status') == 'succeeded']
    assert rows
    task_id, request, state = max(rows, key=lambda row: row[1].get('created_at', ''))
    window.navigate(6)
    framework = window.results_framework
    framework.tabs.setCurrentIndex(1)
    framework.gas_tabs.setCurrentIndex(1)
    page = framework.dynamic_page
    page.reload(preferred_task=task_id)
    app.processEvents()
    assert page.result is not None and page.result.task_id == task_id
    page.preferences.path = OUTPUT / 'dynamic-display-preferences.json'
    frames = page._frames()
    assert len(frames) >= 3
    result_path = Path(page.result.source_reference)
    source_hash = sha256(result_path)
    maxima = {key: page.result.maximum(key) for key in ('h2s', 'gas')}
    native_h2s = [frame.layers['h2s'].copy() for frame in frames]
    receptor_native = [{key: values.copy() for key, values in item.layers.items()}
                       for item in page.result.receptors]
    times = tuple(frame.time_s for frame in frames)
    view = None
    timings = {}
    screenshots = []

    page.component.setCurrentIndex(page.component.findData('h2s'))
    page.contours.setChecked(True)
    page.fit_button.click()
    indices = (0, len(frames) // 2, len(frames) - 1)
    labels = ('起始', '中间', '末尾')
    for frame_index, label in zip(indices, labels):
        page.timeline.setValue(frame_index)
        if view is None:
            view = page._view_limits
        for enabled, suffix in ((False, '原始网格'), (True, '平滑显示')):
            started = time.perf_counter()
            page.smooth.setChecked(enabled)
            page._redraw()
            page.canvas.draw()
            app.processEvents()
            timings[f'{label}_{suffix}_ms'] = round((time.perf_counter() - started) * 1000, 1)
            assert page._view_limits == view
            if page.ax.child_axes:
                renderer = page.canvas.get_renderer()
                map_box = page.ax.get_window_extent(renderer)
                bar_box = page.ax.child_axes[0].get_window_extent(renderer)
                assert abs(map_box.y0 - bar_box.y0) <= 1.0
                assert abs(map_box.y1 - bar_box.y1) <= 1.0
                assert page.map_tools.isVisible()
                assert page.map_tools.parentWidget() is not page.canvas
                assert page.map_tools.height() < 80
            path = OUTPUT / f'02_动态_H2S_{label}_{suffix}.png'
            save_widget(window, path)
            screenshots.append(path.name)

    # The gas layer uses the same smoother and persists its preference independently.
    page.component.setCurrentIndex(page.component.findData('gas'))
    page.timeline.setValue(indices[1])
    for enabled, suffix in ((False, '原始网格'), (True, '平滑显示')):
        page.smooth.setChecked(enabled)
        page._redraw()
        page.canvas.draw()
        app.processEvents()
        assert page._view_limits == view
        path = OUTPUT / f'03_动态_天然气_中间_{suffix}.png'
        save_widget(window, path)
        screenshots.append(path.name)

    # Palette and opacity still redraw against the same fixed result maximum.
    page.palette.setCurrentIndex(page.palette.findData('purple'))
    page.opacity.setValue(55)
    page._redraw()
    assert page.result.maximum('gas') == maxima['gas']
    assert page._view_limits == view

    # Exercise the existing GIS view transform with the smoothed scalar layer.
    xlim, ylim = page.ax.get_xlim(), page.ax.get_ylim()
    center_x, center_y = sum(xlim) / 2, sum(ylim) / 2
    page._zoom(SimpleNamespace(inaxes=page.ax, xdata=center_x, ydata=center_y, step=1))
    zoomed_view = page._view_limits
    assert zoomed_view != view
    page.smooth.setChecked(False); page._redraw(); assert page._view_limits == zoomed_view
    page.smooth.setChecked(True); page._redraw(); assert page._view_limits == zoomed_view
    page._press(SimpleNamespace(inaxes=page.ax, xdata=center_x, ydata=center_y, button=2))
    page._move(SimpleNamespace(inaxes=page.ax, xdata=center_x + 12, ydata=center_y + 8))
    page._release(SimpleNamespace())
    panned_view = page._view_limits
    assert panned_view != zoomed_view
    page.smooth.setChecked(False); page._redraw(); assert page._view_limits == panned_view
    page.smooth.setChecked(True); page._redraw(); assert page._view_limits == panned_view
    page.fit_button.click()
    assert page._view_limits == ((0., page.context.frame.pixel_width),
                                 (0., page.context.frame.pixel_height))

    page.curve_button.click()
    app.processEvents()
    assert page.curve_dialog.isVisible()
    assert page.curve_fig.axes and len(page.curve_fig.axes[0].lines) >= 2
    curve_path = OUTPUT / '06_动态监测点浓度时间曲线弹窗.png'
    save_widget(page.curve_dialog, curve_path)
    screenshots.append(curve_path.name)

    # Playback uses the original 10 s time spacing at 5x and remains event-driven.
    page.timeline.setValue(0)
    page.speed.setCurrentIndex(page.speed.findData(5))
    page.start()
    assert page.playing and page.timer.isActive()
    process_until(lambda: page.frame_index >= 1, 3.5)
    page.stop()
    assert not page.playing and not page.timer.isActive() and page.frame_index >= 1

    assert tuple(frame.time_s for frame in frames) == times
    assert source_hash == sha256(result_path)
    assert all(np.array_equal(frame.layers['h2s'], original, equal_nan=True)
               for frame, original in zip(frames, native_h2s))
    for item, original in zip(page.result.receptors, receptor_native):
        for key, values in original.items():
            assert np.array_equal(item.layers[key], values, equal_nan=True)
    assert {key: page.result.maximum(key) for key in maxima} == maxima

    inputs = request['inputs']
    options = request['options']
    budget = options['resource_budget']
    shape = frames[0].x_m.shape
    report['dynamic'] = {
        'project': str(DYNAMIC_PROJECT),
        'task_id': task_id,
        'status': state['status'],
        'grid_spacing_m': [inputs['grid_dx_m'], inputs['grid_dy_m']],
        'grid_shape': list(shape),
        'grid_nodes': int(np.prod(shape)),
        'time_range_s': [times[0], times[-1]],
        'frame_count': len(frames),
        'save_interval_s': inputs['output_interval_s'],
        'units': page.result.units,
        'fixed_maxima': maxima,
        'resource_options': {
            'max_frames': options['max_frames'],
            'max_concentration_values': options['max_concentration_values'],
            'max_grid_points': budget['max_grid_points'],
            'max_output_times': budget['max_output_times'],
        },
        'actual_concentration_values': int(np.prod(shape) * len(frames) * 2),
        'result_sha256_unchanged': source_hash,
        'redraw_timings_ms': timings,
        'screenshots': screenshots,
    }
    window.close()
    app.processEvents()


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    source_results = list(DYNAMIC_PROJECT.with_name(DYNAMIC_PROJECT.stem + '.internal_runs').glob('*/result.json'))
    source_results += list(STATIC_PROJECT.with_name(STATIC_PROJECT.stem + '.internal_runs').glob('*/result.json'))
    before = {str(path): sha256(path) for path in source_results}
    report = {'display_only': True, 'source_result_hashes_before': before}
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory(prefix='current-case-', dir=OUTPUT) as temp_name:
        temp = Path(temp_name)
        dynamic_copy = project_copy(DYNAMIC_PROJECT, temp / 'dynamic')
        static_copy = project_copy(STATIC_PROJECT, temp / 'static')
        capture_static(app, static_copy, report)
        capture_dynamic(app, dynamic_copy, report)
    after = {str(path): sha256(path) for path in source_results}
    assert after == before
    report['source_result_hashes_after'] = after
    report['checks'] = [
        '当前稳态H2S和天然气结果平滑开关可用',
        '当前动态起始、中间、末尾帧平滑开关可用',
        '动态H2S和天然气共用标量插值实现',
        '视图范围在开关、配色和透明度变化后保持不变',
        '缩放和中键平移后底图与平滑云图继续共用同一视图变换',
        '动态页适应窗口按钮恢复完整地图范围',
        '适应窗口工具栏位于Matplotlib绘图画布外部',
        '动态色标上下边与地图图像严格对齐',
        '监测点浓度时间曲线使用独立弹窗显示',
        '色标仍使用全部原始时间帧固定最大值',
        '原始结果数组、监测点曲线及结果文件哈希不变',
        '播放仍使用Qt非阻塞定时器',
    ]
    (OUTPUT / '定向验收结果.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
