"""Steady monitoring-point chart backed by verified native M3 grids."""
from __future__ import annotations

import csv
from pathlib import Path
import re
from uuid import uuid4

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QPushButton,
    QFileDialog, QSizePolicy,
)

from .m6_result_layers import sample_static_monitor
from .visual_theme import current_theme, plot_font, style_matplotlib_figure, theme_colors


COMPONENTS = (
    ('天然气', 'gas'),
    ('硫化氢', 'h2s'),
)


class SteadyMonitorPage(QWidget):
    """Read-only chart for Module-1 points sampled from one steady result."""

    def __init__(self, host, overview):
        super().__init__()
        self.host = host
        self.overview = overview
        self.samples = ()
        self.selected_monitor_id = None
        self._syncing = False

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        selectors = QHBoxLayout()
        selectors.setSpacing(8)
        selectors.addWidget(QLabel('稳态结果'))
        self.results = QComboBox()
        selectors.addWidget(self.results, 1)
        selectors.addWidget(QLabel('物质'))
        self.component = QComboBox()
        for title, key in COMPONENTS:
            self.component.addItem(title, key)
        selectors.addWidget(self.component)
        self.refresh_button = QPushButton('刷新')
        selectors.addWidget(self.refresh_button)
        self.export_button = QPushButton('导出柱状图及数值…')
        selectors.addWidget(self.export_button)
        root.addLayout(selectors)

        status_row = QHBoxLayout()
        self.notice = QLabel('请选择或完成稳态计算。')
        self.notice.setWordWrap(True)
        self.notice.setProperty('visualRole', 'secondary')
        status_row.addWidget(self.notice, 1)
        self.go_monitors = QPushButton('前往基础数据管理')
        self.go_monitors.hide()
        status_row.addWidget(self.go_monitors)
        root.addLayout(status_row)

        from matplotlib.figure import Figure
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        self.font = plot_font()
        self.fig = Figure(figsize=(9, 5.6), dpi=100, constrained_layout=True)
        style_matplotlib_figure(self.fig)
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.canvas.setMinimumSize(520, 320)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        root.addWidget(self.canvas, 1)

        actions = QHBoxLayout()
        self.cursor = QLabel('单击柱子可查看监测点、坐标、高度和取值说明。')
        self.cursor.setProperty('visualRole', 'secondary')
        actions.addWidget(self.cursor, 1)
        root.addLayout(actions)

        self.results.currentIndexChanged.connect(self._result_changed)
        self.component.currentIndexChanged.connect(self._component_changed)
        self.refresh_button.clicked.connect(self.reload)
        self.go_monitors.clicked.connect(self._go_to_monitors)
        self.export_button.clicked.connect(self._export_dialog)
        self.canvas.mpl_connect('button_press_event', self._chart_clicked)
        self.canvas.mpl_connect('motion_notify_event', self._chart_hovered)
        self.overview.sources.currentIndexChanged.connect(self._overview_changed)
        self.reset()

    def reset(self):
        self.samples = ()
        self.selected_monitor_id = None
        self._syncing = True
        self.results.clear()
        self._syncing = False
        self.notice.setText('请选择或完成稳态计算。')
        self.go_monitors.hide()
        self.export_button.setEnabled(False)
        self.cursor.setText('单击柱子可查看监测点、坐标、高度和取值说明。')
        self._draw()

    def reload(self, preferred_task=None):
        wanted = preferred_task or self.overview.source_task
        self._syncing = True
        self.results.clear()
        self.results.addItem('请选择稳态结果', None)
        selected = 0
        for index in range(1, self.overview.sources.count()):
            task = self.overview.sources.itemData(index, Qt.ItemDataRole.UserRole+2)
            if not task:
                continue
            meta = self.overview.sources.itemData(index, Qt.ItemDataRole.UserRole+3) or {}
            self.results.addItem(self.overview.sources.itemText(index), (index, task, meta))
            if task == wanted:
                selected = self.results.count()-1
        self.results.setCurrentIndex(selected)
        self._syncing = False
        self._result_changed()

    def _overview_changed(self, *_):
        if not self._syncing:
            self.reload(preferred_task=self.overview.source_task)

    def _result_changed(self, *_):
        if self._syncing:
            return
        data = self.results.currentData()
        if data:
            overview_index = data[0]
            if self.overview.sources.currentIndex() != overview_index:
                self._syncing = True
                self.overview.sources.setCurrentIndex(overview_index)
                self._syncing = False
        elif self.overview.sources.currentIndex() != 0:
            self._syncing = True
            self.overview.sources.setCurrentIndex(0)
            self._syncing = False
        self._refresh_samples()

    def _component_changed(self, *_):
        self._refresh_samples()

    def _refresh_samples(self):
        result = self.overview.static_result
        context = self.overview.context
        key = self.component.currentData() or 'gas'
        if result:
            for index in range(self.component.count()):
                self.component.model().item(index).setEnabled(self.component.itemData(index) in result.layers)
            if key not in result.layers:
                available = next((i for i in range(self.component.count())
                                  if self.component.itemData(i) in result.layers), -1)
                if available >= 0:
                    self.component.blockSignals(True)
                    self.component.setCurrentIndex(available)
                    self.component.blockSignals(False)
                    key = self.component.currentData()
        if result is None:
            self.samples = ()
            self.notice.setText(self.overview.result_message or '请选择或完成稳态计算。')
            self.go_monitors.hide()
            self.export_button.setEnabled(False)
        elif context is None:
            self.samples = ()
            self.notice.setText('稳态结果的区域资料无法读取。')
            self.go_monitors.hide()
            self.export_button.setEnabled(False)
        elif not context.monitors:
            self.samples = ()
            self.notice.setText('尚未设置监测点。')
            self.go_monitors.show()
            self.export_button.setEnabled(False)
        else:
            self.samples = tuple(sample_static_monitor(result, monitor, key)
                                 for monitor in context.monitors)
            ids = {item.monitor_id for item in self.samples}
            if self.selected_monitor_id not in ids:
                self.selected_monitor_id = next(iter(ids), None)
            missing = sum(item.value is None for item in self.samples)
            component = self.component.currentText()
            unit = result.layers[key].unit if key in result.layers else '—'
            message = (f'{component}｜单位：{unit}｜结果高度：{result.evaluation_height_m:g} m｜'
                       '取值方式：原始稳态浓度网格双线性取值。')
            if missing:
                message += f' {missing}个监测点暂无数据，单击对应位置可查看具体原因。'
            self.notice.setText(message)
            self.go_monitors.hide()
            self.export_button.setEnabled(True)
        self._draw()

    @staticmethod
    def _value_text(value):
        if value is None:
            return ''
        if value == 0:
            return '0'
        return f'{value:.4g}'

    def _draw(self, theme=None, draw_canvas=True):
        theme = theme or current_theme()
        colors = theme_colors(theme)
        self.fig.clear()
        ax = self.fig.add_subplot(111)
        if draw_canvas:
            self.ax = ax
        result = self.overview.static_result
        key = self.component.currentData() or 'gas'
        if result is None:
            ax.set_axis_off()
            ax.text(.5, .5, '请选择或完成稳态计算', ha='center', va='center',
                    transform=ax.transAxes, fontproperties=self.font, color=colors['text'])
            style_matplotlib_figure(self.fig, theme)
            if draw_canvas:self.canvas.draw_idle()
            return
        if not self.samples:
            ax.set_axis_off()
            text = '尚未设置监测点' if self.overview.context and not self.overview.context.monitors else '暂无可显示的稳态监测点浓度'
            ax.text(.5, .5, text, ha='center', va='center', transform=ax.transAxes,
                    fontproperties=self.font, fontsize=13, color=colors['muted'])
            style_matplotlib_figure(self.fig, theme)
            if draw_canvas:self.canvas.draw_idle()
            return

        positions = np.arange(len(self.samples), dtype=float)
        valid_values = [item.value for item in self.samples if item.value is not None]
        maximum = max(valid_values, default=0.0)
        upper = maximum*1.24 if maximum > 0 else 1.0
        color = '#0F766E' if key == 'gas' else '#C2410C'
        for index, item in enumerate(self.samples):
            selected = item.monitor_id == self.selected_monitor_id
            if item.value is None:
                ax.text(index, upper*.055, '暂无数据', ha='center', va='bottom', rotation=90,
                        fontproperties=self.font, fontsize=8, color=colors['muted'])
                ax.plot([index-.24, index+.24], [0, 0], color=colors['muted'], linewidth=2)
                continue
            ax.bar(index, item.value, width=.64, color=color, alpha=.86,
                   edgecolor=colors['text'] if selected else colors['panel'],
                   linewidth=2.2 if selected else .8)
            ax.text(index, item.value+upper*.018, self._value_text(item.value),
                    ha='center', va='bottom', fontproperties=self.font, fontsize=8,
                    color=colors['text'])
        labels = [item.monitor_name for item in self.samples]
        rotation = 45 if len(labels) > 9 or max(map(len, labels), default=0) > 12 else (
            25 if len(labels) > 5 or max(map(len, labels), default=0) > 8 else 0)
        ax.set_xticks(positions, labels, rotation=rotation,
                      ha='right' if rotation else 'center', fontproperties=self.font)
        unit = result.layers[key].unit if key in result.layers else ''
        ax.set_ylabel(f'浓度（{unit}）', fontproperties=self.font)
        ax.set_xlabel('监测点', fontproperties=self.font)
        ax.set_ylim(bottom=0, top=upper)
        ax.set_xlim(-.65, len(self.samples)-.35)
        ax.grid(axis='y', color=colors['grid'], linewidth=.8, alpha=.8)
        ax.set_axisbelow(True)
        component = self.component.currentText()
        ax.set_title(f'{result.task_name} · {component}稳态监测点浓度',
                     fontproperties=self.font, fontsize=13)
        ax.text(1., 1.01, f'结果平面：{result.evaluation_height_m:g} m｜原始网格取值',
                ha='right', va='bottom', transform=ax.transAxes,
                fontproperties=self.font, fontsize=8, color=colors['muted'])
        for item in (*ax.get_xticklabels(), *ax.get_yticklabels()):
            item.set_fontproperties(self.font)
        style_matplotlib_figure(self.fig, theme)
        if draw_canvas:self.canvas.draw_idle()

    def on_visual_theme_changed(self, _theme):
        self._draw()

    def _sample_at(self, event):
        if event.inaxes is not getattr(self, 'ax', None) or event.xdata is None or not self.samples:
            return None
        index = int(round(float(event.xdata)))
        if index < 0 or index >= len(self.samples) or abs(event.xdata-index) > .42:
            return None
        return self.samples[index]

    def _sample_text(self, item):
        value = ('暂无数据：'+item.reason if item.value is None
                 else f'{self._value_text(item.value)} {item.unit}｜{item.method}')
        return (f'{item.monitor_name}｜X={item.x_m:g} m，Y={item.y_m:g} m，Z={item.height_m:g} m｜{value}')

    def _chart_clicked(self, event):
        item = self._sample_at(event)
        if item is None:
            return
        self.selected_monitor_id = item.monitor_id
        self.cursor.setText(self._sample_text(item))
        self._draw()

    def _chart_hovered(self, event):
        item = self._sample_at(event)
        if item is not None:
            self.cursor.setText(self._sample_text(item))

    def _go_to_monitors(self):
        self.host.navigate(1)
        m1 = getattr(self.host, 'm1_data', None)
        tabs = getattr(m1, 'tabs', None)
        if tabs is not None:
            index = next((i for i in range(tabs.count()) if tabs.tabText(i) == '监测点'), -1)
            if index >= 0:
                tabs.setCurrentIndex(index)
        self.host.status.setText('请在“基础数据管理—监测点”添加与稳态结果高度一致的监测点。')

    @staticmethod
    def _safe_name(value):
        text = re.sub(r'[<>:"/\\|?*]+', '_', value).strip(' ._')
        return text[:48] or '稳态监测点浓度'

    def export_to(self, directory):
        result = self.overview.static_result
        key = self.component.currentData() or 'gas'
        if result is None or not self.samples or key not in result.layers:
            raise ValueError('当前没有可导出的稳态监测点浓度。')
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=False)
        component = self.component.currentText()
        unit = result.layers[key].unit
        stem = self._safe_name(f'{result.task_name}_{component}_稳态监测点浓度')
        image = directory/(stem+'.png')
        table = directory/(stem+'.csv')
        from matplotlib.figure import Figure
        export_figure = Figure(figsize=(9, 5.6), dpi=180, constrained_layout=True)
        visible_figure = self.fig
        try:
            self.fig = export_figure
            self._draw(theme='light', draw_canvas=False)
            export_figure.savefig(image, dpi=180, bbox_inches='tight', facecolor='white')
        finally:
            self.fig = visible_figure
        with table.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['场景', result.task_name])
            writer.writerow(['场景标识', result.scenario_id])
            writer.writerow(['场景版本', result.scenario_version])
            writer.writerow(['物质', component])
            writer.writerow(['单位', unit])
            writer.writerow(['结果高度（m）', f'{result.evaluation_height_m:g}'])
            writer.writerow(['结果来源', result.layers[key].source_reference])
            writer.writerow(['取值方式', '原始稳态浓度网格双线性取值；未使用平滑显示图像'])
            writer.writerow([])
            writer.writerow(['监测点标识', '监测点名称', 'X（m）', 'Y（m）', 'Z（m）',
                             f'浓度（{unit}）', '状态', '说明'])
            for item in self.samples:
                writer.writerow([
                    item.monitor_id, item.monitor_name, f'{item.x_m:g}', f'{item.y_m:g}',
                    f'{item.height_m:g}', '' if item.value is None else f'{item.value:.12g}',
                    '暂无数据' if item.value is None else '有效', item.reason or item.method,
                ])
        return {'image': image, 'table': table}

    def _export_dialog(self):
        folder = QFileDialog.getExistingDirectory(self, '选择稳态监测点浓度导出位置')
        if not folder:
            return
        destination = Path(folder)/('稳态监测点浓度_'+uuid4().hex[:8])
        try:
            outputs = self.export_to(destination)
            self.cursor.setText(f'已导出：{outputs["image"].name}、{outputs["table"].name}')
        except (OSError, ValueError) as exc:
            self.host.report(exc)


__all__ = ['SteadyMonitorPage']
