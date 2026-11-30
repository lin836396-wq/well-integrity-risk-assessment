"""Read-only module 6 playback of verified module 3 transient results."""
from __future__ import annotations
from .map_layout import map_axes, metric, map_colorbar, colorbar_axis

from common import feature_flags as features

import logging
import csv
import re
import numpy as np
from pathlib import Path
from uuid import uuid4
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
                               QPushButton, QSlider, QCheckBox, QSplitter, QGroupBox,
                               QSizePolicy, QDialog, QFileDialog)

from .m6_gis_data import M1SpatialReader
from .m6_map_canvas import PALETTES, SmoothFieldCache, concentration_colormap
from .m6_result_layers import TrialM3DynamicResultProvider
from .visual_theme import style_matplotlib_figure


class DynamicDispersionPage(QWidget):
    """A small GIS player; it never calculates or invents a result time frame."""

    def __init__(self, host, overview):
        super().__init__()
        self.host = host
        self.overview = overview
        self.reader = None
        self.provider = None
        self.context = None
        self.raster = None
        self.result = None
        self.frame_index = 0
        self.playing = False
        self._view_limits = None
        self._pan_state = None
        self._preferred_task = None
        self._curve_component_initialized = False
        self.smooth_cache = SmoothFieldCache(max_entries=8)
        self.timer = QTimer(self); self.timer.setSingleShot(True); self.timer.timeout.connect(self._advance)

        root = QVBoxLayout(self); root.setContentsMargins(4, 4, 4, 4); root.setSpacing(5)
        selectors = QHBoxLayout(); selectors.setSpacing(6)
        selectors.addWidget(QLabel('区域'))
        self.regions = QComboBox(); selectors.addWidget(self.regions, 1)
        selectors.addWidget(QLabel('动态结果'))
        self.results = QComboBox(); selectors.addWidget(self.results, 2)
        self.refresh_button = QPushButton('刷新'); self.refresh_button.clicked.connect(self.reload)
        selectors.addWidget(self.refresh_button); root.addLayout(selectors)
        self.notice = QLabel('暂无动态结果'); self.notice.setWordWrap(True)
        self.notice.setProperty('visualRole', 'secondary'); root.addWidget(self.notice)
        self.weather_used = QLabel('计算采用气象：请选择动态结果')
        self.weather_used.setProperty('visualRole', 'secondary'); root.addWidget(self.weather_used)

        content = QSplitter(Qt.Orientation.Horizontal); content.setChildrenCollapsible(False); root.addWidget(content, 1)
        from matplotlib.figure import Figure
        from matplotlib.font_manager import FontProperties
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        self.font = FontProperties(fname='C:/Windows/Fonts/msyh.ttc')
        self.fig = Figure(figsize=(8, 5), dpi=100, constrained_layout=True)
        style_matplotlib_figure(self.fig)
        self.canvas = FigureCanvasQTAgg(self.fig); self.canvas.setMinimumSize(350, 260)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.canvas.setCursor(Qt.CursorShape.CrossCursor)
        left = QWidget(); ll = QVBoxLayout(left); ll.setContentsMargins(0, 0, 0, 0)
        
        self.map_area = left
        ll.addWidget(self.canvas, 1)
        self.map_tools = QWidget(left)
        self.map_tools.setObjectName('M6MapTools')
        self.map_tools.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        map_tools = QHBoxLayout(self.map_tools); map_tools.setContentsMargins(0, 2, 0, 0); map_tools.setSpacing(8)
        self.fit_button = QPushButton('适应窗口')
        self.fit_button.clicked.connect(self.fit_map)
        map_tools.addWidget(self.fit_button)
        self.cursor = QLabel('滚轮缩放｜按住中键平移｜左键查询当前帧')
        self.cursor.setProperty('visualRole', 'secondary'); map_tools.addWidget(self.cursor, 1)
        ll.addWidget(self.map_tools)
        content.addWidget(left)

        right = QWidget(); right.setMinimumWidth(0)
        rl = QVBoxLayout(right); rl.setContentsMargins(5, 0, 0, 0)
        settings = QGroupBox('动态图层设置'); form = QVBoxLayout(settings)
        self.component = QComboBox(); self.component.addItem('H2S浓度云图', 'h2s'); self.component.addItem('天然气浓度云图', 'gas')
        self.height = QComboBox(); self.contours = QCheckBox('显示等值线')
        self.palette = QComboBox()
        for key, title in PALETTES:self.palette.addItem(title, key)
        self.opacity = QSlider(Qt.Orientation.Horizontal); self.opacity.setRange(0, 100)
        self.opacity_label = QLabel('透明度：40%')
        for title, widget in (('组分', self.component), ('显示高度', self.height), ('云图配色', self.palette)):
            form.addWidget(QLabel(title)); form.addWidget(widget)
        self.smooth = QCheckBox('平滑显示'); self.smooth.setChecked(True)
        self.smooth_note = QLabel('双线性显示，不改变计算结果。')
        self.smooth_note.setWordWrap(True); self.smooth_note.setProperty('visualRole', 'secondary')
        form.addWidget(self.contours); form.addWidget(self.smooth); form.addWidget(self.smooth_note)
        form.addWidget(self.opacity_label); form.addWidget(self.opacity)
        rl.addWidget(settings)

        receptor_group = QGroupBox('监测点结果'); receptor_layout = QVBoxLayout(receptor_group)
        self.receptor = QComboBox(); receptor_layout.addWidget(self.receptor)
        self.curve_button = QPushButton('查看浓度—时间曲线')
        receptor_layout.addWidget(self.curve_button)
        rl.addWidget(receptor_group); rl.addStretch()
        self.curve_dialog = QDialog(self)
        self.curve_dialog.setWindowTitle('监测点浓度—时间曲线')
        self.curve_dialog.resize(760, 500)
        curve_dialog_layout = QVBoxLayout(self.curve_dialog)
        curve_selector = QHBoxLayout()
        curve_selector.addWidget(QLabel('显示物质：'))
        self.curve_component = QComboBox()
        self.curve_component.addItem('天然气', 'gas')
        self.curve_component.addItem('硫化氢', 'h2s')
        curve_selector.addWidget(self.curve_component)
        curve_selector.addStretch(1)
        self.curve_export = QPushButton('导出曲线与数据')
        curve_selector.addWidget(self.curve_export)
        curve_dialog_layout.addLayout(curve_selector)
        self.curve_notice = QLabel('')
        self.curve_notice.setWordWrap(True)
        self.curve_notice.setProperty('visualRole', 'secondary')
        curve_dialog_layout.addWidget(self.curve_notice)
        self.curve_fig = Figure(figsize=(3.2, 1.8), dpi=100, constrained_layout=True)
        self.curve_canvas = FigureCanvasQTAgg(self.curve_fig)
        self.curve_canvas.setMinimumSize(560, 340)
        curve_dialog_layout.addWidget(self.curve_canvas, 1)
        from PySide6.QtWidgets import QScrollArea
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setWidget(right)
        from .map_layout import sidebar
        sidebar(scroll);content.addWidget(scroll); content.setStretchFactor(0, 3); content.setStretchFactor(1, 1)
        content.setSizes([920, 310])

        controls = QHBoxLayout(); controls.setSpacing(5)
        self.previous = QPushButton('上一帧'); self.play = QPushButton('播放')
        self.pause = QPushButton('暂停'); self.next = QPushButton('下一帧')
        self.timeline = QSlider(Qt.Orientation.Horizontal); self.timeline.setRange(0, 0)
        self.time_label = QLabel('当前时间：— s'); self.speed = QComboBox()
        for value in (1, 2, 5):self.speed.addItem(f'{value}×', value)
        for widget in (self.previous, self.play, self.pause, self.next):controls.addWidget(widget)
        for widget in (self.previous, self.play, self.pause, self.next):widget.setMinimumWidth(0)
        controls.addWidget(self.timeline, 1); controls.addWidget(self.time_label); controls.addWidget(QLabel('倍速')); controls.addWidget(self.speed)
        # Keep the primary controls visible even when the host page itself scrolls.
        root.insertLayout(2, controls)

        self.regions.currentIndexChanged.connect(self._load_region)
        self.results.currentIndexChanged.connect(self._load_result)
        self.component.currentIndexChanged.connect(self._component_changed)
        self.height.currentIndexChanged.connect(self._height_changed)
        self.contours.toggled.connect(lambda _checked: self._redraw())
        self.palette.currentIndexChanged.connect(self._palette_changed)
        self.opacity.valueChanged.connect(self._opacity_changed)
        self.smooth.toggled.connect(self._smoothing_changed)
        self.receptor.currentIndexChanged.connect(lambda _index: (self._redraw_curve(), self._redraw()))
        self.curve_button.clicked.connect(self.show_receptor_curve)
        self.curve_component.currentIndexChanged.connect(lambda _index: self._redraw_curve())
        self.curve_export.clicked.connect(self._export_curve_dialog)
        self.previous.clicked.connect(lambda: self._step(-1)); self.next.clicked.connect(lambda: self._step(1))
        self.play.clicked.connect(self.start); self.pause.clicked.connect(self.stop)
        self.timeline.sliderPressed.connect(self.stop); self.timeline.valueChanged.connect(self._seek)
        self.speed.currentIndexChanged.connect(self._speed_changed)
        self.canvas.mpl_connect('scroll_event', self._zoom)
        self.canvas.mpl_connect('button_press_event', self._press)
        self.canvas.mpl_connect('motion_notify_event', self._move)
        self.canvas.mpl_connect('button_release_event', self._release)
        self.canvas.mpl_connect('draw_event', lambda _event: self._position_map_tools())
        self.reset()

    @property
    def preferences(self):
        return self.overview.preferences

    @property
    def region_key(self):
        if self.context is None:return ''
        return f'{self.context.region_id}:{self.context.version}'

    def reset(self):
        self.stop(); self.reader = None; self.provider = None; self.context = None
        self.curve_dialog.hide()
        self.raster = None; self.result = None; self.frame_index = 0; self._view_limits = None
        self._curve_component_initialized = False
        self.smooth_cache.clear()
        self.regions.blockSignals(True); self.results.blockSignals(True)
        self.regions.clear(); self.results.clear(); self.regions.blockSignals(False); self.results.blockSignals(False)
        self.height.clear(); self.receptor.clear(); self.timeline.setRange(0, 0)
        self.notice.setText('暂无动态结果'); self.time_label.setText('当前时间：— s')
        self.weather_used.setText('计算采用气象：请选择动态结果')
        self._update_enabled(); self._redraw(reset_view=True); self._redraw_curve()

    def reload(self, preferred_task=None):
        selected_region = (self.context.region_id, self.context.version) if self.context else None
        selected_task = preferred_task or (self.result.task_id if self.result else None)
        self.stop(); self.result = None; self._preferred_task = selected_task
        self.regions.blockSignals(True); self.regions.clear(); self.regions.blockSignals(False)
        if not self.host.session.path or not self.host.session.saved:
            self.reset(); return
        try:
            self.reader = M1SpatialReader(self.host.session)
            self.provider = TrialM3DynamicResultProvider(self.host.trial_runs())
            rows = self.reader.list_regions(); target_index = None
            wanted_binding = None
            if selected_task:
                try:
                    request, _ = self.host.trial_runs().read(selected_task)
                    wanted_binding = self.provider._region_identity(request)
                except (OSError, ValueError, KeyError, TypeError):
                    logging.getLogger(__name__).exception('M6 dynamic preferred task identity failed')
            self.regions.blockSignals(True)
            for index, (ref, name, _state) in enumerate(rows):
                self.regions.addItem(f'{name} · 第{ref.version}版', ref)
                binding = (ref.record_id, ref.version)
                if binding == (wanted_binding or selected_region):target_index = index
            if target_index is not None:self.regions.setCurrentIndex(target_index)
            self.regions.blockSignals(False)
            if self.regions.count():self._load_region()
            else:self.notice.setText('暂无可用于动态展示的区域资料。')
        except Exception as exc:
            logging.getLogger(__name__).exception('M6 dynamic catalog read failed')
            self.notice.setText('动态结果目录或区域资料无法读取：'+str(exc))
            self._update_enabled(); self._redraw(reset_view=True)

    def _load_region(self, *_):
        self.stop(); self.result = None; self.context = None; self.raster = None
        self.smooth_cache.clear()
        self.results.blockSignals(True); self.results.clear(); self.results.addItem('请选择动态结果', None)
        ref = self.regions.currentData(); first = None; mismatch = 0
        try:
            if ref is None:raise ValueError('请选择区域。')
            self.context = self.reader.load(ref)
            self.raster = self.context.read_raster()
            from .latest_results import daily_rows,resolve_selection
            daily=daily_rows(self.host.trial_runs())
            for task, request, state in daily:
                if request.get('kind') != 'm3' or request.get('model') != 'gaussian_transient_plume_v0.1':continue
                name = request.get('metadata', {}).get('name') or '动态扩散结果'
                try:binding = self.provider._region_identity(request)
                except (ValueError, KeyError, TypeError) as exc:
                    self.results.addItem(f'【无法匹配】{name}', dict(task=task, issue='区域登记无效：'+str(exc))); continue
                if binding != (self.context.region_id, self.context.version):
                    mismatch += 1
                    self.results.addItem(f'【其他地图】{name}', dict(task=task, issue=f'结果绑定区域第{binding[1]}版，与当前地图不一致。'))
                    continue
                status = state.get('status'); label = {'succeeded':'计算完成','queued':'等待计算','running':'正在计算','failed':'计算失败','interrupted':'上次未完成','unavailable':'结果不可用'}.get(status,'状态异常')
                issue = '' if status == 'succeeded' else f'{label}：{state.get("message") or "未提供说明"}'
                self.results.addItem(f'{name} · {label}', dict(task=task, issue=issue))
                if first is None:first = self.results.count()-1
            wanted = resolve_selection(self.host.trial_runs(),self._preferred_task,daily); self._preferred_task = None; selected = None
            if wanted:
                for index in range(1, self.results.count()):
                    data = self.results.itemData(index) or {}
                    if data.get('task') == wanted:selected = index; break
            if selected is None:selected = first
            if selected is not None:self.results.setCurrentIndex(selected)
            elif mismatch:self.notice.setText('当前地图没有匹配的动态结果；请选择其绑定区域，或通过扩散计算入口计算当前场景。')
            else:self.notice.setText('暂无动态结果；请通过已有扩散计算入口运行动态场景。')
        except Exception as exc:
            logging.getLogger(__name__).exception('M6 dynamic region load failed')
            self.notice.setText('动态地图无法加载：'+str(exc))
        finally:
            self.results.blockSignals(False)
        self._load_result()

    def _load_result(self, *_):
        self.stop(); self.result = None; self.frame_index = 0
        self._curve_component_initialized = False
        self.smooth_cache.clear()
        self.weather_used.setText('计算采用气象：请选择动态结果')
        data = self.results.currentData() or {}
        if data.get('issue'):
            self.notice.setText(data['issue']+' 不会使用静态结果冒充动画。')
        elif data.get('task') and self.context:
            try:
                self.result = self.provider.read_task(data['task'], self.context)
                self.notice.setText(f'已加载“{self.result.task_name}”；区域版本、坐标和原始帧序列均已核验。')
                request, _state = self.host.trial_runs().read(data['task'])
                from .m6_spatial import historical_weather_text
                self.weather_used.setText(historical_weather_text(request.get('inputs')))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                logging.getLogger(__name__).exception('M6 dynamic result read failed')
                self.notice.setText(f'动态结果无法显示：{exc} 不会强行叠加。')
        elif self.results.count() <= 1:
            self.notice.setText('暂无动态结果；请通过已有扩散计算入口运行动态场景。')
        self._populate_result_controls(); self._update_enabled(); self._redraw(reset_view=True); self._redraw_curve()

    def _populate_result_controls(self):
        self.height.blockSignals(True); self.height.clear()
        self.receptor.blockSignals(True); self.receptor.clear()
        if self.result:
            for value in self.result.frames_by_height:self.height.addItem(f'{value:g} m', value)
            frame = next(iter(self.result.frames_by_height.values()))[0]
            for index in range(self.component.count()):
                self.component.model().item(index).setEnabled(self.component.itemData(index) in frame.layers)
            if self.component.currentData() not in frame.layers:
                self.component.setCurrentIndex(0 if 'h2s' in frame.layers else 1)
            for item in self.result.receptors:self.receptor.addItem(f'{item.receptor_name} · {item.height_m:g} m', item.receptor_id)
        self.height.blockSignals(False); self.receptor.blockSignals(False)
        self._load_layer_settings()
        frames = self._frames(); self.timeline.setRange(0, max(0, len(frames)-1)); self.timeline.setValue(0)

    def _frames(self):
        if not self.result or self.height.currentData() is None:return ()
        return self.result.frames(float(self.height.currentData()))

    def _current_frame(self):
        frames = self._frames()
        return frames[self.frame_index] if frames and self.frame_index < len(frames) else None

    def _values(self):
        if self.preferences and self.region_key:return self.preferences.layers(self.region_key)
        from .m6_view_state import default_layers
        return default_layers()

    def _load_layer_settings(self):
        key = self.component.currentData() or 'h2s'; values = self._values()[key]
        palette_id = self.preferences.palette(self.region_key, key) if self.preferences else 'multicolor'
        index = self.palette.findData(palette_id)
        self.palette.blockSignals(True); self.palette.setCurrentIndex(max(0, index)); self.palette.blockSignals(False)
        self.opacity.blockSignals(True); self.opacity.setValue(values['transparency']); self.opacity.blockSignals(False)
        self.opacity_label.setText(f'透明度：{values["transparency"]}%')
        smooth = self.preferences.smoothing(self.region_key, key) if self.preferences else True
        self.smooth.blockSignals(True); self.smooth.setChecked(smooth); self.smooth.blockSignals(False)
        self._update_smoothing_notice('')

    def _persist(self):
        if self.preferences:self.preferences.save()

    def _palette_changed(self, *_):
        if self.result:
            if self.preferences:self.preferences.set_palette(self.region_key, self.component.currentData(), self.palette.currentData())
            self._persist(); self._redraw()

    def _opacity_changed(self, value):
        self.opacity_label.setText(f'透明度：{value}%')
        if self.result:
            self._values()[self.component.currentData()]['transparency'] = value; self._persist(); self._redraw()

    def _smoothing_changed(self, enabled):
        if self.result and self.preferences:
            self.preferences.set_smoothing(self.region_key, self.component.currentData(), bool(enabled))
            self._persist()
        self._redraw()

    def _update_smoothing_notice(self, issue=''):
        if issue and self.smooth.isChecked():
            self.smooth_note.setText(f'当前网格无法平滑，已保留原始显示：{issue}。')
        elif self.smooth.isChecked():
            self.smooth_note.setText('双线性显示，不改变计算精度。')
        else:
            self.smooth_note.setText('正在显示原始网格色块。')

    def _component_changed(self, *_):
        self._load_layer_settings(); self._redraw(); self._redraw_curve()

    def _height_changed(self, *_):
        self.stop(); self.frame_index = min(self.frame_index, max(0, len(self._frames())-1))
        self.timeline.setRange(0, max(0, len(self._frames())-1)); self.timeline.setValue(self.frame_index)
        self._redraw(); self._update_enabled()

    def _update_enabled(self):
        available = bool(self._frames())
        for widget in (self.play, self.pause, self.previous, self.next, self.timeline, self.speed,
                       self.component, self.height, self.palette, self.opacity, self.contours, self.smooth):widget.setEnabled(available)
        has_receptors = bool(self.result and self.result.receptors)
        self.receptor.setEnabled(has_receptors)
        self.curve_button.setEnabled(has_receptors)
        self.pause.setEnabled(available and self.playing)

    def _seek(self, value):
        frames = self._frames()
        if not frames:return
        self.frame_index = max(0, min(int(value), len(frames)-1)); self._redraw(); self._redraw_curve(); self._update_time()

    def _step(self, delta):
        self.stop(); frames = self._frames()
        if frames:self.timeline.setValue(max(0, min(len(frames)-1, self.frame_index+delta)))

    def start(self):
        frames = self._frames()
        if not frames:return
        if self.frame_index >= len(frames)-1:self.timeline.setValue(0)
        self.playing = True; self._update_enabled(); self._schedule()

    def stop(self):
        self.timer.stop(); self.playing = False; self._update_enabled()

    def _schedule(self):
        frames = self._frames()
        if not self.playing or self.frame_index >= len(frames)-1:
            self.stop(); return
        delta = frames[self.frame_index+1].time_s - frames[self.frame_index].time_s
        self.timer.start(max(1, round(delta*1000/float(self.speed.currentData() or 1))))

    def _advance(self):
        frames = self._frames()
        if not self.playing or not frames:return
        self.timeline.setValue(min(len(frames)-1, self.frame_index+1))
        if self.frame_index >= len(frames)-1:self.stop()
        else:self._schedule()

    def _speed_changed(self, *_):
        if self.playing:self.timer.stop(); self._schedule()

    def deactivate(self):
        self.stop()
        self.curve_dialog.hide()

    def _update_time(self):
        frame = self._current_frame()
        self.time_label.setText('当前时间：— s' if frame is None else f'当前时间：{frame.time_s:g} s　｜　第 {self.frame_index+1}/{len(self._frames())} 帧')

    def _redraw(self, reset_view=False):
        self._update_canvas_height()
        owner=(str(self.host.session.path),self.region_key)
        previous=self._view_limits if getattr(self,'_viewport_owner',None)==owner else None
        self._viewport_owner=owner
        self.fig.clear(); ax = map_axes(self.fig); self.ax = ax
        frame = self._current_frame(); c = self.context
        if frame is None or c is None:
            ax.set_axis_off(); ax.text(.5, .5, '暂无动态结果', ha='center', va='center', transform=ax.transAxes, fontproperties=self.font)
            style_matplotlib_figure(self.fig); self.canvas.draw_idle(); self._update_time(); return
        from matplotlib.colors import PowerNorm
        from matplotlib.ticker import FuncFormatter
        base_alpha = 1-self._values()['base_map']['transparency']/100
        if self._values()['base_map']['visible'] and base_alpha:
            ax.imshow(self.raster, extent=c.frame.raster_extent, origin='upper', alpha=base_alpha,
                      interpolation='lanczos', resample=True, zorder=0)
        key = self.component.currentData(); values = frame.layers[key]
        xd, yd = c.frame.local_grid_to_display(frame.x_m, frame.y_m)
        field = np.ma.masked_where(~np.isfinite(values) | (values <= 0), values)
        maximum = self.result.maximum(key); opacity = 1-self._values()[key]['transparency']/100
        if maximum > 0 and field.count():
            palette_id = self.preferences.palette(self.region_key, key) if self.preferences else 'multicolor'
            cmap = concentration_colormap(key, palette_id, opacity)
            norm = PowerNorm(gamma=.25, vmin=0., vmax=maximum)
            smoothed = None; reason = ''
            if self.smooth.isChecked():
                smoothed, reason = self.smooth_cache.get(
                    (self.result.task_id, frame.height_m, self.frame_index, key),
                    xd, yd, values, self.canvas.width(), self.canvas.height())
            if smoothed is not None:
                artist = ax.imshow(smoothed.values, extent=smoothed.extent, origin='lower',
                                   interpolation='nearest', cmap=cmap, norm=norm, zorder=2)
            else:
                artist = ax.pcolormesh(xd, yd, field, shading='nearest', cmap=cmap,
                                       norm=norm, zorder=2)
            self._update_smoothing_notice(reason)
            # The equal-aspect GIS axes can become shorter than its original
            # subplot slot.  An axes-relative colourbar follows the final map
            # box, so its top and bottom stay aligned with the displayed image.
            colorbar_ax = colorbar_axis(self.fig)
            bar = self.fig.colorbar(artist, cax=colorbar_ax)
            title = r'H$_2$S浓度云图' if key == 'h2s' else '天然气浓度云图'
            bar.set_label(f'{title}（{self.result.units[key]}）', fontproperties=self.font)
            if self.contours.isChecked():
                levels = maximum*np.asarray((.01, .05, .10, .25, .50, .75))
                ax.contour(xd, yd, np.ma.masked_invalid(values), levels=levels,
                           colors='#fff7ae', linewidths=1.0, alpha=.9, zorder=3)
        else:
            self._update_smoothing_notice('')
        source = c.frame.local_to_display(*self.result.source_xy_m)
        ax.scatter(*source, marker='*', s=175, color='#d62828', edgecolor='white', zorder=6)
        ax.annotate('泄漏点', source, xytext=(7, -15), textcoords='offset points', fontproperties=self.font)
        selected_monitor=self.receptor.currentData()
        for monitor in self.result.receptors:
            point=c.frame.local_to_display(monitor.x_m,monitor.y_m)
            selected=monitor.receptor_id==selected_monitor
            ax.scatter(*point,marker='o',s=75 if selected else 48,color='#ffd54f' if selected else '#7a0177',edgecolor='white',linewidth=1.2,zorder=7)
            ax.annotate(monitor.receptor_name,point,xytext=(6,6),textcoords='offset points',fontproperties=self.font,fontsize=8,zorder=8)
        if previous is None:
            ax.set_xlim(0, c.frame.pixel_width); ax.set_ylim(0, c.frame.pixel_height)
        else:
            ax.set_xlim(*previous[0]); ax.set_ylim(*previous[1])
        # Keep the equal-aspect GIS view visible near the controls when the
        # containing page is taller than the map.  This changes presentation
        # only; coordinates, limits and layer transforms remain untouched.
        metric(ax,c.frame); ax.set_anchor('N'); ax.margins(0)
        ax.xaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f'{c.frame.display_to_local(float(value), 0.)[0]:g}'))
        ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f'{c.frame.display_to_local(0., float(value))[1]:g}'))
        ax.set_xlabel('X（m，向东）', fontproperties=self.font); ax.set_ylabel('Y（m，向北）', fontproperties=self.font)
        title = r'H$_2$S' if key == 'h2s' else '天然气'
        ax.set_title(f'{c.name} · {title}动态浓度 · {frame.time_s:g} s · {frame.height_m:g} m', fontproperties=self.font)
        style_matplotlib_figure(self.fig)
        self._store_view(); self.canvas.draw_idle(); self._update_time()

    def _redraw_curve(self):
        key = self.curve_component.currentData() or 'gas'
        valid = self._draw_curve_figure(self.curve_fig, key)
        self.curve_export.setEnabled(valid)
        self.curve_canvas.draw_idle()

    @staticmethod
    def _component_name(key):
        return '硫化氢' if key == 'h2s' else '天然气'

    def _selected_receptor_series(self):
        receptor_id = self.receptor.currentData()
        return next((item for item in (self.result.receptors if self.result else ())
                     if item.receptor_id == receptor_id), None)

    def _curve_values(self, key):
        series = self._selected_receptor_series()
        if series is None or key not in series.layers:
            return series, None
        values = np.asarray(series.layers[key], dtype=float)
        if len(values) != len(series.times_s) or not np.any(np.isfinite(values)):
            return series, None
        return series, values

    def _draw_curve_figure(self, figure, key, *, theme=None):
        figure.clear(); ax = figure.add_subplot(111)
        series, values = self._curve_values(key)
        name = self._component_name(key)
        unit = self.result.units.get(key, '') if self.result else ''
        valid = series is not None and values is not None and bool(unit)
        if valid:
            ax.plot(series.times_s, values, color='#7a0177' if key == 'h2s' else '#d95f0e', linewidth=1.7)
            frame = self._current_frame()
            if frame:ax.axvline(frame.time_s, color='#d62828', linewidth=1.2, linestyle='--', label='当前动画时间')
            ax.set_xlabel('时间（s）', fontproperties=self.font)
            ax.set_ylabel(f'浓度（{unit}）', fontproperties=self.font)
            ax.set_title(f'{series.receptor_name} · {series.height_m:g} m · {name}', fontproperties=self.font, fontsize=10)
            ax.grid(True, alpha=.22)
            self.curve_notice.setText(f'当前显示：{name}｜单位：{unit}｜原始监测点时间序列')
        else:
            ax.set_axis_off()
            text = ('暂无监测点结果' if not self.result or not self.result.receptors
                    else '该结果暂无此物质的监测点数据')
            ax.text(.5, .5, text, ha='center', va='center', transform=ax.transAxes, fontproperties=self.font)
            self.curve_notice.setText(text)
        style_matplotlib_figure(figure, theme)
        return valid

    @staticmethod
    def _safe_curve_name(value):
        text = re.sub(r'[<>:"/\\|?*]+', '_', value).strip(' ._')
        return text[:64] or '动态监测点浓度时间曲线'

    def export_curve_to(self, directory):
        key = self.curve_component.currentData() or 'gas'
        series, values = self._curve_values(key)
        if series is None or values is None or not self.result or key not in self.result.units:
            raise ValueError('该结果暂无此物质的监测点数据，不能导出。')
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=False)
        name = self._component_name(key); unit = self.result.units[key]
        stem = self._safe_curve_name(f'{self.result.task_name}_{series.receptor_name}_{series.height_m:g}m_{name}')
        image = directory/(stem+'.png'); table = directory/(stem+'.csv')
        from matplotlib.figure import Figure
        export_figure = Figure(figsize=(8.5, 5.2), dpi=180, constrained_layout=True)
        self._draw_curve_figure(export_figure, key, theme='light')
        export_figure.savefig(image, dpi=180, bbox_inches='tight', facecolor='white')
        with table.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['场景/动态结果名称', self.result.task_name])
            writer.writerow(['结果任务标识', self.result.task_id])
            writer.writerow(['监测点标识', series.receptor_id])
            writer.writerow(['监测点名称', series.receptor_name])
            writer.writerow(['监测点X（m）', f'{series.x_m:g}'])
            writer.writerow(['监测点Y（m）', f'{series.y_m:g}'])
            writer.writerow(['监测高度（m）', f'{series.height_m:g}'])
            writer.writerow(['物质', name])
            writer.writerow(['单位', unit])
            writer.writerow(['结果来源', self.result.source_reference])
            writer.writerow(['数据说明', '模块3保存的原始监测点时间序列；未使用云图像素或比例换算'])
            writer.writerow([])
            writer.writerow(['时间（s）', f'{name}浓度（{unit}）'])
            for time_s, value in zip(series.times_s, values):
                writer.writerow([f'{time_s:.12g}', '' if not np.isfinite(value) else f'{value:.12g}'])
        return {'image': image, 'table': table}

    def _export_curve_dialog(self):
        folder = QFileDialog.getExistingDirectory(self.curve_dialog, '选择动态监测点曲线导出位置')
        if not folder:return
        destination = Path(folder)/('动态监测点曲线_'+uuid4().hex[:8])
        try:
            outputs = self.export_curve_to(destination)
            self.curve_notice.setText(f'已导出：{outputs["image"].name}、{outputs["table"].name}')
        except (OSError, ValueError) as exc:
            self.curve_notice.setText(str(exc))

    def on_visual_theme_changed(self, _theme):
        self._redraw(reset_view=False)
        self._redraw_curve()

    def show_receptor_curve(self):
        if not self.result or not self.result.receptors or self.receptor.currentData() is None:
            return
        if not self._curve_component_initialized:
            index = self.curve_component.findData(self.component.currentData() or 'h2s')
            self.curve_component.blockSignals(True)
            self.curve_component.setCurrentIndex(max(0, index))
            self.curve_component.blockSignals(False)
            self._curve_component_initialized = True
        self._redraw_curve()
        self.curve_dialog.show()
        self.curve_dialog.raise_()
        self.curve_dialog.activateWindow()

    def _store_view(self):
        if hasattr(self, 'ax') and self.context:self._view_limits = (self.ax.get_xlim(), self.ax.get_ylim())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, lambda: (self._update_canvas_height(), self._position_map_tools()))

    def _update_canvas_height(self):
        # The layout, not raster dimensions, owns the available map height.
        if hasattr(self,'canvas'):self.canvas.setMaximumHeight(16777215)

    def _position_map_tools(self):
        # Managed by the vertical layout, outside the drawing canvas.
        pass

    def fit_map(self):
        """Restore the full registered map extent, matching the steady page."""
        self._pan_state = None
        self.canvas.setCursor(Qt.CursorShape.CrossCursor)
        self._view_limits=None
        self._redraw(reset_view=True)

    def _zoom(self, event):
        if self.context is None or event.inaxes is not self.ax or event.xdata is None or event.ydata is None:return
        xlim, ylim = self.ax.get_xlim(), self.ax.get_ylim(); factor = .82 if event.step > 0 else 1/.82
        width, height = (xlim[1]-xlim[0])*factor, (ylim[1]-ylim[0])*factor
        fullx, fully = self.context.frame.pixel_width, self.context.frame.pixel_height
        if width < fullx*.01 or height < fully*.01 or width > fullx*8 or height > fully*8:return
        rx=(event.xdata-xlim[0])/(xlim[1]-xlim[0]); ry=(event.ydata-ylim[0])/(ylim[1]-ylim[0])
        self.ax.set_xlim(event.xdata-rx*width,event.xdata+(1-rx)*width); self.ax.set_ylim(event.ydata-ry*height,event.ydata+(1-ry)*height)
        self._store_view(); self.canvas.draw_idle()

    def _press(self, event):
        if event.inaxes is not self.ax or event.xdata is None or event.ydata is None:return
        if event.button == 2:
            self._pan_state=(event.xdata,event.ydata,self.ax.get_xlim(),self.ax.get_ylim()); self.canvas.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif event.button == 1 and self.context:
            try:
                x, y = self.context.frame.display_to_local(event.xdata, event.ydata)
            except ValueError:
                self.cursor.setText('所点位置在当前地图范围之外。')
                return
            nearest=None;distance=None
            for monitor in (self.result.receptors if self.result else ()):
                px,py=self.context.frame.local_to_display(monitor.x_m,monitor.y_m);d=float(np.hypot(px-event.xdata,py-event.ydata))
                if distance is None or d<distance:nearest,distance=monitor,d
            tolerance=.03*min(abs(self.ax.get_xlim()[1]-self.ax.get_xlim()[0]),abs(self.ax.get_ylim()[1]-self.ax.get_ylim()[0]))
            if nearest is not None and distance<=tolerance:
                index=self.receptor.findData(nearest.receptor_id)
                if index>=0:self.receptor.setCurrentIndex(index)
                self.cursor.setText(f'监测点：{nearest.receptor_name}｜X={nearest.x_m:.2f} m，Y={nearest.y_m:.2f} m，Z={nearest.height_m:.2f} m｜已显示浓度—时间曲线')
                self._redraw_curve();self._redraw();self.show_receptor_curve()
            else:self.cursor.setText(f'当前帧：{self._current_frame().time_s:g} s｜局部坐标 X={x:.2f} m，Y={y:.2f} m｜该位置没有本次计算的监测点结果')

    def _move(self, event):
        if features.MAP_HOVER and self._pan_state is None:
            self.canvas.setToolTip('')
            if self.context and self.result and event.inaxes is self.ax and event.xdata is not None and event.ydata is not None:
                from .plot_hover import nearest_grid
                x,y=self.context.frame.display_to_local(event.xdata,event.ydata);frame=self._current_frame();key=self.component.currentData()
                sample=nearest_grid(frame.x_m,frame.y_m,frame.layers[key],x,y)
                value='无有效结果' if sample is None or sample[2] is None else f'网格：{sample[0]}:{sample[1]}（最近原始节点）；浓度：{sample[2]:.8g} {self.result.units[key]}'
                self.canvas.setToolTip(f'X={x:.3f} m；Y={y:.3f} m\n{value}\n时间：{frame.time_s:g} s；计算高度：{frame.height_m:g} m\n来源场景：{self.result.task_name}')
        if self._pan_state is None or event.inaxes is not self.ax or event.xdata is None or event.ydata is None:return
        x,y,xlim,ylim=self._pan_state; dx=event.xdata-x; dy=event.ydata-y
        self.ax.set_xlim(xlim[0]-dx,xlim[1]-dx); self.ax.set_ylim(ylim[0]-dy,ylim[1]-dy); self.canvas.draw_idle()

    def _release(self, _event):
        if self._pan_state is not None:
            self._pan_state=None; self.canvas.setCursor(Qt.CursorShape.CrossCursor); self._store_view()
