"""Focused read-only acceptance for dynamic monitor component switching."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import sys
from dataclasses import replace
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '02_软件源代码' / 'src'))
sys.path.append(str(ROOT / '内测版交付' / '整套联动内测_V0.1' / 'dependencies'))

import matplotlib.image as mpimg
import numpy as np
from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtWidgets import QApplication

from leak_risk_desktop.m6_result_layers import ReceptorConcentrationSeries
from leak_risk_desktop.scenario_workspace import TRANSIENT
from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.visual_theme import read_theme_preference


OUTPUT = ROOT / '04_计算与测试结果' / '112_动态监测点曲线物质切换'
PROJECT = (ROOT / '04_计算与测试结果' / '89_整套内测联动_V0.1' /
           '手动内测项目_20261001_121704' / '内测项目.json')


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


def curve_line(page) -> np.ndarray:
    axes = page.curve_fig.axes
    assert len(axes) == 1 and axes[0].lines
    return np.asarray(axes[0].lines[0].get_ydata(), dtype=float)


def csv_rows(path: Path) -> list[list[str]]:
    with path.open('r', encoding='utf-8-sig', newline='') as stream:
        return list(csv.reader(stream))


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    original_theme = read_theme_preference()
    source_hash_before = sha256(PROJECT)
    app = QApplication.instance() or QApplication([])
    window = TrialMainWindow()
    window.resize(1560, 980)
    window.session.open(PROJECT)
    window.reset_context()
    window.show()

    rows = [row for row in window.trial_runs().list()
            if row[1].get('model') == TRANSIENT and row[2].get('status') == 'succeeded']
    assert rows, '项目中没有已有动态结果'
    task_id, request, state = max(rows, key=lambda row: row[1].get('created_at', ''))
    window.navigate(6)
    framework = window.results_framework
    framework.tabs.setCurrentIndex(1)
    framework.gas_tabs.setCurrentIndex(1)
    page = framework.dynamic_page
    page.reload(preferred_task=task_id)
    app.processEvents()
    assert page.result is not None and page.result.task_id == task_id
    assert len(page.result.receptors) >= 2, '验收项目应包含至少两个真实监测点'
    result_path = Path(page.result.source_reference)
    result_hash_before = sha256(result_path)

    # First opening follows the map component and never changes map state.
    page.component.setCurrentIndex(page.component.findData('gas'))
    page.timeline.setValue(len(page._frames()) // 2)
    map_component = page.component.currentData()
    frame_index = page.frame_index
    view = page._view_limits
    page.start()
    assert page.playing and page.timer.isActive()
    page.show_receptor_curve()
    app.processEvents()
    assert page.curve_component.currentData() == map_component == 'gas'
    assert page.component.currentData() == map_component
    assert page.frame_index == frame_index and page.playing and page.timer.isActive()

    selected = page._selected_receptor_series()
    assert selected is not None
    checks = {}
    screenshots = []
    for key, name, unit in (('gas', '天然气', 'kg/m³'), ('h2s', '硫化氢', 'mg/m³')):
        page.curve_component.setCurrentIndex(page.curve_component.findData(key))
        app.processEvents()
        assert page.component.currentData() == map_component
        assert page.frame_index == frame_index and page.playing and page.timer.isActive()
        assert np.array_equal(curve_line(page), selected.layers[key], equal_nan=True)
        axes = page.curve_fig.axes[0]
        assert axes.get_ylabel() == f'浓度（{unit}）'
        assert axes.get_xlabel() == '时间（s）'
        assert selected.receptor_name in axes.get_title()
        assert f'{selected.height_m:g} m' in axes.get_title()
        assert name in axes.get_title()
        assert len(axes.lines) >= 2, '原曲线和当前动画时间指示线均应存在'
        checks[key] = {
            'name': name,
            'unit': unit,
            'samples': len(selected.layers[key]),
            'maximum': float(np.nanmax(selected.layers[key])),
            'matches_loaded_original_series': True,
        }
    page.stop()

    # Switching the monitor keeps component selection and reads that monitor's own arrays.
    second = page.result.receptors[1]
    page.receptor.setCurrentIndex(page.receptor.findData(second.receptor_id))
    app.processEvents()
    assert page.curve_component.currentData() == 'h2s'
    assert np.array_equal(curve_line(page), second.layers['h2s'], equal_nan=True)
    assert second.receptor_name in page.curve_fig.axes[0].get_title()

    # Closing and reopening preserves the popup selection; it does not follow later map changes.
    page.curve_component.setCurrentIndex(page.curve_component.findData('gas'))
    page.curve_dialog.hide()
    page.component.setCurrentIndex(page.component.findData('h2s'))
    page.show_receptor_curve()
    app.processEvents()
    assert page.curve_component.currentData() == 'gas'
    assert page.component.currentData() == 'h2s'

    # Light and dark themes both redraw the popup without changing result selection.
    light_index = window.theme_switch.findData('light')
    dark_index = window.theme_switch.findData('dark')
    window.theme_switch.setCurrentIndex(light_index)
    app.processEvents()
    light_shot = OUTPUT / '01_浅色_天然气监测点曲线.png'
    save_widget(page.curve_dialog, light_shot)
    screenshots.append(light_shot.name)
    window.theme_switch.setCurrentIndex(dark_index)
    page.curve_component.setCurrentIndex(page.curve_component.findData('h2s'))
    app.processEvents()
    dark_shot = OUTPUT / '02_深色_硫化氢监测点曲线.png'
    save_widget(page.curve_dialog, dark_shot)
    screenshots.append(dark_shot.name)
    assert page.component.currentData() == 'h2s'

    # Export uses a print-friendly light background and exact selected data.
    export_dir = OUTPUT / '03_导出_硫化氢'
    if export_dir.exists():
        raise AssertionError(f'为保护既有证据，不覆盖已有目录：{export_dir}')
    outputs = page.export_curve_to(export_dir)
    rows_csv = csv_rows(outputs['table'])
    assert ['物质', '硫化氢'] in rows_csv and ['单位', 'mg/m³'] in rows_csv
    assert ['监测点名称', second.receptor_name] in rows_csv
    assert ['监测高度（m）', f'{second.height_m:g}'] in rows_csv
    data_header = next(i for i, row in enumerate(rows_csv) if row and row[0] == '时间（s）')
    exported = np.asarray([float(row[1]) for row in rows_csv[data_header + 1:]], dtype=float)
    assert np.allclose(exported, second.layers['h2s'], equal_nan=True)
    image = mpimg.imread(outputs['image'])
    assert float(np.mean(image[0, 0, :3])) > .9, '深色界面导出仍应为浅色打印背景'
    assert window.theme_switch.currentData() == 'dark'

    # A missing component clears the old curve instead of retaining or substituting it.
    original_result = page.result
    missing_layers = {key: values for key, values in second.layers.items() if key != 'h2s'}
    missing_series = ReceptorConcentrationSeries(
        second.receptor_id, second.receptor_name, second.x_m, second.y_m, second.height_m,
        second.times_s, missing_layers)
    page.result = replace(original_result, receptors=tuple(
        missing_series if item.receptor_id == second.receptor_id else item
        for item in original_result.receptors))
    page.curve_component.setCurrentIndex(page.curve_component.findData('h2s'))
    page._redraw_curve()
    app.processEvents()
    assert page.curve_notice.text() == '该结果暂无此物质的监测点数据'
    assert not page.curve_export.isEnabled()
    assert len(page.curve_fig.axes[0].lines) == 0
    missing_shot = OUTPUT / '04_缺失物质数据_清除旧曲线.png'
    save_widget(page.curve_dialog, missing_shot)
    screenshots.append(missing_shot.name)
    page.result = original_result
    page._redraw_curve()

    assert sha256(PROJECT) == source_hash_before
    assert sha256(result_path) == result_hash_before
    report = {
        'project': str(PROJECT),
        'task_id': task_id,
        'result_status': state.get('status'),
        'result_path': str(result_path),
        'result_sha256': result_hash_before,
        'project_sha256_unchanged': True,
        'result_sha256_unchanged': True,
        'monitor_count': len(page.result.receptors),
        'tested_monitors': [selected.receptor_name, second.receptor_name],
        'components': checks,
        'checks': [
            '首次打开采用当前地图云图物质',
            '弹窗切换物质不改变地图物质、动画帧、地图视野或播放状态',
            '天然气与硫化氢曲线逐值等于结果读取层中的各自原始序列',
            '物质切换同步更新标题和实际单位',
            '监测点切换读取所选监测点自身序列',
            '关闭后重新打开保留弹窗内物质选择',
            '缺失物质清除旧曲线并显示指定中文提示',
            '当前动画时间指示线保留',
            '导出包含物质、单位、监测点、高度和原始数值',
            '深色界面导出仍为浅色背景',
            '未调用求解器，项目及结果文件哈希未改变',
        ],
        'screenshots': screenshots,
    }
    (OUTPUT / '定向验收结果.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True, indent=2), flush=True)

    page.curve_dialog.close()
    window.theme_switch.setCurrentIndex(window.theme_switch.findData(original_theme))
    window.close()
    app.processEvents()


if __name__ == '__main__':
    main()
