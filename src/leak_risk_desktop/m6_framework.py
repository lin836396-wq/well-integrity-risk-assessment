"""Module 6 GIS shell, independent of calculation availability."""
from common import feature_flags as features
import logging
from dataclasses import dataclass
from enum import IntEnum
from PySide6.QtCore import Qt, QTimer, QEvent, QPoint
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
                               QTabWidget, QGroupBox, QCheckBox, QSlider, QScrollArea,
                               QPushButton, QSplitter, QMessageBox, QSizePolicy)
from .m6_gis_data import M1SpatialReader, source_point, source_wind
from .m6_view_state import (LAYERS, default_layers, ViewPreferences,
                            CONTOUR_LAYER_IDS, DEFAULT_CONTOUR_COUNT,
                            MIN_CONTOUR_COUNT, MAX_CONTOUR_COUNT)
from .m6_result_layers import RESULT_LAYERS, TrialM3StaticResultProvider
from .m6_map_canvas import PALETTES, SmoothFieldCache
from .visual_theme import plot_font, style_matplotlib_figure
from .map_theme import type_legend
from .concentration_hover import ConcentrationQuery, ConcentrationPopup


TRANSPARENCY_LAYERS = frozenset(RESULT_LAYERS) | {'base_map', 'population', 'targets'}


class NoticeKind(IntEnum):
    GUIDANCE = 0
    EMPTY = 1
    MISSING = 2
    MISMATCH = 3
    ERROR = 4


@dataclass(frozen=True)
class ResultNotice:
    kind: NoticeKind
    state: str
    message: str


class OverviewPage(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.context = None
        self.source = None
        self.wind = None
        self.source_task = None
        self.static_result = None
        self.result_message = ''
        self.result_state = '尚未计算'
        self.result_meta = None
        self._catalog_notice = None
        self.region_lookup = {}
        self._preferred_task = None
        self.result_provider: TrialM3StaticResultProvider | None = None
        self.region_key = ''
        self.palette_key = ''
        self.preferences = None
        self.loading = False
        self.smooth_cache = SmoothFieldCache(max_entries=4)
        self.layer_controls = {}
        self.layer_status = {}
        self._pan_state = None
        self._view_limits = None
        self._active_contour_layer = None
        self._session_contour_counts = {}
        self._contour_redraw_timer = QTimer(self)
        self._contour_redraw_timer.setSingleShot(True)
        self._contour_redraw_timer.setInterval(90)
        self._contour_redraw_timer.timeout.connect(self._apply_contour_count_change)
        self._gas_label_timer = QTimer(self)
        self._gas_label_timer.setSingleShot(True);self._gas_label_timer.setInterval(90)
        self._gas_label_timer.timeout.connect(self._refresh_gas_labels)
        box = QVBoxLayout(self); box.setContentsMargins(8, 6, 8, 6); box.setSpacing(5)
        row = QHBoxLayout(); row.setSpacing(6); row.addWidget(QLabel('区域：'))
        self.regions = QComboBox(); row.addWidget(self.regions, 1)
        refresh = QPushButton('刷新'); refresh.clicked.connect(self.reload); row.addWidget(refresh)
        details = QPushButton('查看详情'); details.clicked.connect(self.show_details); row.addWidget(details)
        box.addLayout(row)
        status_row=QHBoxLayout();status_row.setSpacing(8)
        self.summary = QLabel('范围：—　｜　井站：0　｜　人口区域：0　｜　敏感目标：0')
        self.summary.setObjectName('M6CompactStatus');status_row.addWidget(self.summary,1)
        self.load_status = QLabel('暂无资料'); self.load_status.setObjectName('M6LoadStatus')
        status_row.addWidget(self.load_status)
        box.addLayout(status_row)
        self.weather_used = QLabel('计算采用气象：请选择计算结果')
        self.weather_used.setProperty('visualRole', 'secondary')
        box.addWidget(self.weather_used)
        content = QSplitter(Qt.Orientation.Horizontal); content.setChildrenCollapsible(False); box.addWidget(content, 1)
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        self.font = plot_font()
        self.fig = Figure(figsize=(8, 5), dpi=100, constrained_layout=True)
        style_matplotlib_figure(self.fig)
        self.canvas = FigureCanvasQTAgg(self.fig); self.canvas.setMinimumSize(420, 260)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.canvas.setCursor(Qt.CursorShape.CrossCursor)
        self.concentration_popup = ConcentrationPopup(self.canvas)
        self.concentration_query = ConcentrationQuery(None)
        from .map_hover import MapHover
        self.map_hover = MapHover(self.canvas, self.concentration_popup)
        mapbox = QWidget(); ml = QVBoxLayout(mapbox); ml.setContentsMargins(0, 0, 0, 0)
        ml.addWidget(self.canvas, 1)
        self.type_legend=type_legend();ml.addWidget(self.type_legend)
        map_tools = QHBoxLayout(); map_tools.setSpacing(8)
        from .result_image import SavePictureButton
        self.save_picture=SavePictureButton(self,'综合态势',lambda:self.fig,lambda:self.context is not None,self.type_legend)
        map_tools.addWidget(self.save_picture)
        self.fit_button = QPushButton('适应窗口')
        self.fit_button.clicked.connect(self.fit_map)
        map_tools.addWidget(self.fit_button)
        self.clear_readings=QPushButton('清除标注');self.clear_readings.clicked.connect(self.map_hover.clear)
        map_tools.addWidget(self.clear_readings)
        self.map_hover.binding=lambda:(id(self.static_result),self.opacity_layer.currentData(),id(self.vce_layer.field))
        self.cursor = QLabel('悬停读数｜单击保留｜滚轮缩放｜中键平移'); self.cursor.setProperty('visualRole', 'secondary')
        map_tools.addWidget(self.cursor, 1); ml.addLayout(map_tools)
        content.addWidget(mapbox)
        panel = QWidget(); pl = QVBoxLayout(panel); pl.setContentsMargins(4, 0, 4, 0)
        panel_title = QLabel('图层控制'); panel_title.setObjectName('PanelTitle'); pl.addWidget(panel_title)
        source_group = QGroupBox('扩散结果'); source_layout = QVBoxLayout(source_group)
        self.sources = QComboBox(); source_layout.addWidget(self.sources)
        self.result_notice = QLabel('当前项目尚无可显示的扩散结果。')
        self.result_notice.setWordWrap(True); self.result_notice.setProperty('visualRole', 'secondary')
        source_layout.addWidget(self.result_notice)
        result_actions = QHBoxLayout()
        self.switch_result_map = QPushButton('切换到结果地图')
        self.switch_result_map.clicked.connect(self.switch_to_result_map)
        self.recompute = QPushButton('前往扩散计算')
        self.recompute.clicked.connect(lambda: self.host.navigate(3))
        result_actions.addWidget(self.switch_result_map); result_actions.addWidget(self.recompute)
        source_layout.addLayout(result_actions); pl.addWidget(source_group)
        from .overview_vce import OverviewVce
        self.vce_layer = OverviewVce(self, pl)
        group_name = None
        for group, key, title, visible in LAYERS:
            if group != group_name:
                groupbox = QGroupBox(group); layout = QVBoxLayout(groupbox); layout.setSpacing(3); pl.addWidget(groupbox); group_name = group
            check = QCheckBox(title); check.setChecked(visible)
            status = QLabel('暂无结果'); status.setProperty('visualRole', 'secondary')
            item = QHBoxLayout(); item.setSpacing(4); item.addWidget(check)
            if key == 'contours':
                self.contour_minus = QPushButton('−'); self.contour_minus.setObjectName('M6ContourMinus')
                self.contour_minus.setFixedSize(24, 24); self.contour_minus.setToolTip('减少等值线条数')
                self.contour_count_value = QLabel(str(DEFAULT_CONTOUR_COUNT))
                self.contour_count_value.setObjectName('M6ContourCount')
                self.contour_count_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.contour_count_value.setFixedWidth(18)
                self.contour_plus = QPushButton('+'); self.contour_plus.setObjectName('M6ContourPlus')
                self.contour_plus.setFixedSize(24, 24); self.contour_plus.setToolTip('增加等值线条数')
                self.contour_minus.clicked.connect(lambda: self.adjust_contour_count(-1))
                self.contour_plus.clicked.connect(lambda: self.adjust_contour_count(1))
                item.addWidget(self.contour_minus); item.addWidget(self.contour_count_value); item.addWidget(self.contour_plus)
            item.addStretch(1); item.addWidget(status); layout.addLayout(item)
            check.toggled.connect(lambda value, k=key: self.set_visibility(k, value))
            self.layer_controls[key] = check; self.layer_status[key] = status
        self.opacity_group = QGroupBox('当前图层设置'); ol = QVBoxLayout(self.opacity_group)
        ol.addWidget(QLabel('当前图层'))
        self.opacity_layer = QComboBox()
        self.opacity_layer.addItem('请选择可调图层', None)
        for _, key, title, _ in LAYERS:
            if key in TRANSPARENCY_LAYERS:self.opacity_layer.addItem(title, key)
        ol.addWidget(self.opacity_layer)
        self.opacity_controls = QWidget(); opacity_box = QVBoxLayout(self.opacity_controls); opacity_box.setContentsMargins(0, 0, 0, 0)
        opacity_box.addWidget(QLabel('透明度'))
        self.opacity = QSlider(Qt.Orientation.Horizontal); self.opacity.setRange(0, 100)
        self.opacity_label = QLabel('0%（不透明）'); opacity_box.addWidget(self.opacity)
        opacity_box.addWidget(self.opacity_label); opacity_box.addWidget(QLabel('0% 不透明　—　100% 全透明'))
        self.palette_label = QLabel('云图配色'); self.palette = QComboBox()
        for palette_id, title in PALETTES:self.palette.addItem(title, palette_id)
        opacity_box.addWidget(self.palette_label); opacity_box.addWidget(self.palette)
        self.smooth = QCheckBox('平滑显示'); self.smooth.setChecked(True)
        self.smooth_note = QLabel('双线性显示，不改变计算结果。')
        self.smooth_note.setWordWrap(True); self.smooth_note.setProperty('visualRole', 'secondary')
        opacity_box.addWidget(self.smooth); opacity_box.addWidget(self.smooth_note)
        ol.addWidget(self.opacity_controls); pl.addStretch()
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(panel); scroll.setMinimumWidth(225)
        # Keep the fixed layer-settings group aligned with the groups inside
        # the scroll viewport.  Reserving the scrollbar width avoids the lower
        # group becoming wider whenever the layer list needs to scroll.
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        right = QWidget(); right.setMinimumWidth(250); right.setMaximumWidth(310); right_layout = QVBoxLayout(right); right_layout.setContentsMargins(0, 0, 0, 0)
        settings_shell = QWidget(); settings_layout = QHBoxLayout(settings_shell)
        panel_margins = pl.contentsMargins(); frame_width = scroll.frameWidth()
        settings_layout.setContentsMargins(
            panel_margins.left() + frame_width,
            0,
            panel_margins.right() + frame_width + scroll.verticalScrollBar().sizeHint().width(),
            0,
        )
        settings_layout.addWidget(self.opacity_group)
        self._layer_scroll = scroll
        self._layer_panel_layout = pl
        self._layer_settings_layout = settings_layout
        right_layout.addWidget(scroll, 1); right_layout.addWidget(settings_shell); content.addWidget(right)
        content.setStretchFactor(0, 3); content.setStretchFactor(1, 1); content.setSizes([900, 270])
        self.main_splitter = content
        self.save_status = QLabel(''); self.save_status.hide()
        self.regions.currentIndexChanged.connect(self.load_region)
        self.sources.currentIndexChanged.connect(self.select_source)
        self.opacity_layer.currentIndexChanged.connect(self.load_opacity)
        self.opacity.valueChanged.connect(self.set_transparency)
        self.palette.currentIndexChanged.connect(self.set_palette)
        self.smooth.toggled.connect(self.set_smoothing)
        self.canvas.mpl_connect('scroll_event', self.zoom_map)
        self.canvas.mpl_connect('resize_event', lambda event:self._gas_label_timer.start())
        self.canvas.mpl_connect('button_press_event', self.map_press)
        self.canvas.mpl_connect('motion_notify_event', self.map_move)
        self.canvas.mpl_connect('button_release_event', self.map_release)
        QTimer.singleShot(0, self, self._align_layer_settings)
        self.reset()

    def _align_layer_settings(self):
        """Match the fixed settings group to the scroll viewport's group width."""
        margins = self._layer_panel_layout.contentsMargins()
        frame_width = self._layer_scroll.frameWidth()
        scrollbar_width = self._layer_scroll.verticalScrollBar().width()
        self._layer_settings_layout.setContentsMargins(
            margins.left() + frame_width,
            0,
            margins.right() + frame_width + scrollbar_width,
            0,
        )

    def reset(self):
        self.clear_concentration_query()
        self.vce_layer.clear()
        if hasattr(self, '_contour_redraw_timer') and self._contour_redraw_timer.isActive():
            self._apply_contour_count_change(redraw=False)
        self.loading = True
        self.context = None; self.source = None; self.wind = None; self.source_task = None; self.static_result = None
        self.result_message = ''; self.result_state = '尚未计算'; self.result_meta = None
        self._catalog_notice = None
        self.region_lookup = {}; self._preferred_task = None
        self.smooth_cache.clear()
        self.result_provider = None; self.preferences = None; self.region_key = ''; self.palette_key = ''
        self.regions.clear(); self.sources.clear(); self.summary.setText('暂无基础空间资料。')
        self.load_status.setText('暂无资料')
        self.result_notice.setText('当前项目尚无可显示的扩散结果。')
        self.switch_result_map.hide(); self.recompute.show()
        self._view_limits = None; self._pan_state = None; self._active_contour_layer = None
        self.save_status.clear(); self.cursor.setText('悬停读数｜单击保留｜滚轮缩放｜中键平移')
        self.weather_used.setText('计算采用气象：请选择计算结果')
        self.loading = False
        self.update_controls(); self.redraw()

    def reload(self, preferred_task=None):
        remembered_task = preferred_task or self.source_task
        old = self.preferences
        self.reset()
        if not self.host.session.path or not self.host.session.saved:
            return
        candidate = ViewPreferences(self.host.session)
        self.preferences = old if old and old.path == candidate.path and old.owner == candidate.owner else candidate
        self.save_status.setText(self.preferences.warning)
        self.reader = M1SpatialReader(self.host.session)
        self.result_provider = TrialM3StaticResultProvider(self.host.trial_runs())
        self._preferred_task = remembered_task
        self.load_status.setText('读取中…')
        self.loading = True
        try:
            region_rows = self.reader.list_regions()
            for ref, name, state in region_rows:
                self.regions.addItem(f'{name} · 第{ref.version}版', ref)
                try:
                    context = self.reader.load(ref)
                    self.region_lookup[(context.region_id, context.version)] = (
                        self.regions.count()-1, name, ref
                    )
                except (OSError, ValueError, KeyError, TypeError):
                    logging.getLogger(__name__).exception('M6 region identity read failed')
            target_index = None
            if remembered_task:
                try:
                    request, _ = self.host.trial_runs().read(remembered_task)
                    binding = self.result_provider._region_identity(request)
                    row = self.region_lookup.get(binding)
                    target_index = row[0] if row else None
                except (OSError, ValueError, KeyError, TypeError):
                    logging.getLogger(__name__).exception('M6 preferred result identity read failed')
            for i in range(self.regions.count()):
                ref = self.regions.itemData(i)
                if target_index is not None and i == target_index:
                    self.regions.setCurrentIndex(i)
                    break
                if target_index is None and self.preferences.selected == f'{ref.record_id}:{ref.version}':
                    self.regions.setCurrentIndex(i)
        except Exception:
            logging.getLogger(__name__).exception('M6 spatial catalog read failed')
            self.summary.setText('基础空间资料无法读取，请检查模块1资料是否完整。')
            self.load_status.setText('加载失败')
        finally:
            self.loading = False
        if self.regions.count():
            self.load_region()
        elif self.load_status.text() != '加载失败':
            self.load_status.setText('暂无资料')

    def load_region(self, *_):
        self.clear_concentration_query()
        self.vce_layer.clear()
        if self.loading:
            return
        desired_task = self._preferred_task or self.source_task
        self._preferred_task = None
        self.context = None; self.source = None; self.wind = None; self.source_task = None; self.static_result = None
        self.result_meta = None; self.result_message = ''; self.result_state = '尚未计算'
        # Diagnostics are scoped to this fresh project/region catalog, never
        # carried across a new region or a new validated result selection.
        self._catalog_notice = None
        self.load_status.setText('加载中…')
        self.sources.blockSignals(True); self.sources.clear(); self.sources.addItem('请选择扩散结果', None)
        ref = self.regions.currentData()
        self.region_key = f'{ref.record_id}:{ref.version}' if ref else ''
        try:
            if ref:
                c = self.reader.load(ref)
                self.raster = c.read_raster()
                self.context = c
                # Layer visibility remains keyed by the historical catalog
                # selection.  Palette is keyed by the canonical aggregate
                # identity so static and dynamic views share it reliably.
                self.palette_key = f'{c.region_id}:{c.version}'
                if (self.preferences and self.region_key in self.preferences.palettes and
                        self.palette_key not in self.preferences.palettes):
                    self.preferences.palettes[self.palette_key] = dict(self.preferences.palettes[self.region_key])
                if (self.preferences and self.region_key in self.preferences.smoothings and
                        self.palette_key not in self.preferences.smoothings):
                    self.preferences.smoothings[self.palette_key] = dict(self.preferences.smoothings[self.region_key])
                self.summary.setText(f'范围：{c.frame.xmax-c.frame.xmin:g}×{c.frame.ymax-c.frame.ymin:g} m　｜　井站：{len(c.wells)}　｜　人口区域：{len(c.populations)}　｜　敏感目标：{len(c.targets)}')
                self.load_status.setText('已加载')
                try:
                    first_matching = None
                    other_count = 0
                    from .latest_results import current_static_rows,resolve_selection
                    daily=current_static_rows(self.host.trial_runs(), self.host.scenarios.api, (c.region_id, c.version))
                    for task, request, status in daily:
                        if request.get('kind') != 'm3' or request.get('model') not in ('gaussian_briggs_v1.1', 'degadis_diagnostic_v0.1.2'):
                            continue
                        if request.get('model') == 'degadis_diagnostic_v0.1.2' and request.get('inputs', {}).get('diagnostic_only') is True:
                            continue
                        name = request.get('metadata', {}).get('name') or '已登记扩散任务'
                        try:
                            binding = self.result_provider._region_identity(request)
                        except (ValueError, KeyError, TypeError) as exc:
                            meta = dict(task=task, status='unavailable', issue=f'结果区域登记无效：{exc}',
                                        binding=None, region_index=None, point=None, wind=None)
                            self.sources.addItem(f'【无法匹配】{name}', None)
                            self.sources.setItemData(self.sources.count()-1, task, Qt.ItemDataRole.UserRole+2)
                            self.sources.setItemData(self.sources.count()-1, meta, Qt.ItemDataRole.UserRole+3)
                            self._offer_catalog_notice(NoticeKind.ERROR, '读取失败', meta['issue'])
                            continue
                        target = self.region_lookup.get(binding)
                        same_region = binding == (c.region_id, c.version)
                        if not same_region:
                            other_count += 1
                            target_name = target[1] if target else '项目中已删除或不可用的区域'
                            issue = (f'结果绑定“{target_name}·第{binding[1]}版”，'
                                     f'当前地图为“{c.name}·第{c.version}版”，不能叠加。')
                            meta = dict(task=task, status=status.get('status'), issue=issue, binding=binding,
                                        region_index=target[0] if target else None, point=None, wind=None)
                            self.sources.addItem(f'【其他地图】{name}', None)
                        else:
                            point = None; wind = None; issue = ''
                            try:
                                point = source_point(request, c)
                                wind = source_wind(request, c)
                            except ValueError as exc:
                                issue = f'结果坐标与当前地图不一致：{exc}'
                            state = status.get('status')
                            state_text = {'succeeded': '计算完成', 'queued': '等待计算', 'running': '正在计算',
                                          'failed': '计算失败', 'interrupted': '上次未完成',
                                          'unavailable': '结果不可用'}.get(state, '状态异常')
                            if state != 'succeeded' and not issue:
                                issue = f'{state_text}：{status.get("message") or "未提供说明"}'
                            if issue:
                                kind = NoticeKind.MISMATCH if point is None and state == 'succeeded' else (
                                    NoticeKind.MISSING if state in ('queued', 'running', 'interrupted') else NoticeKind.ERROR)
                                self._offer_catalog_notice(kind, '坐标不匹配' if kind == NoticeKind.MISMATCH else
                                                           ('计算未完成' if kind == NoticeKind.MISSING else '读取失败'), issue)
                            meta = dict(task=task, status=state, issue=issue, binding=binding,
                                        region_index=self.region_lookup.get(binding, (None,))[0], point=point, wind=wind)
                            self.sources.addItem(f'{name} · {state_text}', point)
                            if first_matching is None:
                                first_matching = self.sources.count()-1
                        index = self.sources.count()-1
                        self.sources.setItemData(index, meta.get('wind'), Qt.ItemDataRole.UserRole+1)
                        self.sources.setItemData(index, task, Qt.ItemDataRole.UserRole+2)
                        self.sources.setItemData(index, meta, Qt.ItemDataRole.UserRole+3)
                    saved_task = self.preferences.selected_task(self.region_key)
                    wanted = resolve_selection(self.host.trial_runs(),desired_task or saved_task,daily)
                    selected_index = None
                    if wanted:
                        for index in range(1, self.sources.count()):
                            meta = self.sources.itemData(index, Qt.ItemDataRole.UserRole+3) or {}
                            if meta.get('task') == wanted and meta.get('binding') == (c.region_id, c.version):
                                selected_index = index; break
                    if selected_index is None:
                        selected_index = first_matching
                    if selected_index is not None:
                        self.sources.setCurrentIndex(selected_index)
                        self._catalog_notice = None
                    elif other_count:
                        self.result_state = '区域不匹配'
                        self.result_message = (
                            f'当前地图“{c.name}·第{c.version}版”没有匹配的已完成稳态扩散结果。'
                            '可在上方选择带“其他地图”标记的结果后切换到其绑定地图，'
                            '或前往扩散计算，对当前区域已准备的场景重新计算。'
                        )
                        self._offer_catalog_notice(NoticeKind.MISMATCH, self.result_state, self.result_message)
                    else:
                        self.result_state = '尚未计算'
                        self.result_message = '当前项目尚无可显示的扩散结果，请前往扩散计算。'
                except (OSError, ValueError):
                    self.result_state = '读取失败'
                    self.result_message = '扩散任务列表无法完整读取；原结果未改变。'
                    self._offer_catalog_notice(NoticeKind.ERROR, self.result_state, self.result_message)
                self.preferences.selected = self.region_key
            else:
                self.load_status.setText('暂无资料')
        except Exception:
            logging.getLogger(__name__).exception('M6 spatial region read failed')
            self.context = None; self.source = None; self.wind = None
            self.summary.setText('该区域资料或坐标无法核验，暂不显示；请检查模块1资料。')
            self.load_status.setText('加载失败')
            self._offer_catalog_notice(NoticeKind.ERROR, '读取失败', self.summary.text())
        finally:
            self.sources.blockSignals(False)
        self.select_source(redraw=False, persist_selection=False)
        self.vce_layer.reload()
        self.update_controls(); self.redraw(reset_view=True)

    def _offer_catalog_notice(self, kind, state, message):
        notice = ResultNotice(kind, state, message)
        if self._catalog_notice is None or notice.kind > self._catalog_notice.kind:
            self._catalog_notice = notice

    def select_source(self, *_, redraw=True, persist_selection=True):
        if self.loading:
            return
        self.clear_concentration_query()
        if persist_selection:
            self.opacity_layer.setCurrentIndex(self.opacity_layer.findData('gas'))
        self.source = self.sources.currentData()
        self.wind = self.sources.currentData(Qt.ItemDataRole.UserRole+1)
        self.source_task = self.sources.currentData(Qt.ItemDataRole.UserRole+2)
        self.result_meta = self.sources.currentData(Qt.ItemDataRole.UserRole+3)
        self.static_result = None
        self.smooth_cache.clear()
        self.switch_result_map.hide()
        self.weather_used.setText('计算采用气象：请选择计算结果')
        if self.result_meta and self.result_meta.get('binding') != (self.context.region_id, self.context.version):
            self.source = None; self.wind = None
            self.result_state = '区域不匹配'
            self.result_message = self.result_meta.get('issue') or '结果与当前地图不匹配。'
            self._offer_catalog_notice(NoticeKind.MISMATCH, self.result_state, self.result_message)
            self.switch_result_map.setVisible(self.result_meta.get('region_index') is not None)
            self.update_controls()
            if redraw:self.redraw()
            return
        if self.result_meta and self.result_meta.get('issue'):
            issue = self.result_meta['issue']
            coordinate_issue = any(token in issue for token in ('坐标', '原点', '方向', '单位'))
            unfinished = self.result_meta.get('status') in ('queued', 'running', 'interrupted')
            self.result_state = '坐标不匹配' if coordinate_issue else ('计算未完成' if unfinished else '读取失败')
            self.result_message = issue
            kind = NoticeKind.MISMATCH if coordinate_issue else (NoticeKind.MISSING if unfinished else NoticeKind.ERROR)
            self._offer_catalog_notice(kind, self.result_state, self.result_message)
            self.update_controls()
            if redraw:self.redraw()
            return
        if self.source_task and self.result_provider and self.context:
            try:
                self.static_result = self.result_provider.read_task(self.source_task, self.context)
                self.prepare_concentration_query()
                request, _state = self.host.trial_runs().read(self.source_task)
                from .m6_spatial import historical_weather_text
                self.weather_used.setText(historical_weather_text(request.get('inputs')))
                self.result_state = '可显示'
                self._catalog_notice = None
                self.result_message = (f'已加载“{self.static_result.task_name}”；区域版本与局部坐标均与当前地图一致。')
                if persist_selection:
                    self.preferences.set_selected_task(self.region_key, self.source_task)
                    self.preferences.save()
            except (OSError, ValueError, KeyError, TypeError) as exc:
                logging.getLogger(__name__).exception('M6 static M3 result read failed')
                reason = str(exc)
                coordinate_issue = any(token in reason for token in ('坐标', '原点', '方向', '单位'))
                self.result_state = '坐标不匹配' if coordinate_issue else '读取失败'
                self.result_message = f'{reason}原结果未改变，且不会强行叠加。'
                kind = NoticeKind.MISMATCH if coordinate_issue else NoticeKind.ERROR
                self._offer_catalog_notice(kind, self.result_state, self.result_message)
        elif not self.source_task:
            guide = ResultNotice(NoticeKind.GUIDANCE, '请选择结果',
                                 '请选择一个与当前地图匹配的扩散结果。' if self.sources.count() > 1
                                 else '当前项目尚无可显示的稳态扩散结果，请选择或完成稳态计算。')
            notice = self._catalog_notice or guide
            self.result_state, self.result_message = notice.state, notice.message
        self.update_controls()
        if redraw:self.redraw()

    def switch_to_result_map(self):
        meta = self.result_meta or {}
        index = meta.get('region_index')
        task = meta.get('task')
        if index is None or not task:
            return
        ref = self.regions.itemData(index)
        if ref and self.preferences:
            key = f'{ref.record_id}:{ref.version}'
            self.preferences.set_selected_task(key, task)
            self.preferences.save()
        self._preferred_task = task
        if self.regions.currentIndex() == index:
            self.load_region()
        else:
            self.regions.setCurrentIndex(index)

    def values(self):
        return self.preferences.layers(self.region_key) if self.preferences else default_layers()

    def available(self):
        c = self.context
        result=self.static_result
        result_layers=result.layers if result else {}
        return dict(base_map=c is not None, boundary=c is not None, wells=bool(c and c.wells),
                    source=self.source is not None, wind=self.wind is not None,
                    population=bool(c and c.populations), targets=bool(c and c.targets),
                    h2s='h2s' in result_layers, gas='gas' in result_layers, gas_mass='gas_mass' in result_layers,
                    contours=bool(result_layers), contour_labels=bool(result_layers), dynamic=False,
                    thermal=False, overpressure=self.vce_layer.field is not None, risk=False)

    def update_controls(self):
        values = self.values(); available = self.available()
        for key, check in self.layer_controls.items():
            check.blockSignals(True); check.setChecked(values[key]['visible']); check.blockSignals(False)
            check.setEnabled(available.get(key, False))
            if available.get(key, False):
                status_text = '可显示'
            elif key in ('h2s', 'gas', 'gas_mass', 'contours', 'contour_labels'):
                status_text = self.result_state
            else:
                status_text = '暂无结果'
            self.layer_status[key].setText(status_text)
            if key in RESULT_LAYERS:
                if key in ('h2s', 'gas', 'gas_mass', 'contours', 'contour_labels'):
                    self.layer_status[key].setToolTip('选择已有模块3稳态任务后可显示。')
                else:
                    self.layer_status[key].setToolTip('本轮未接入此类结果。')
        self.load_opacity()
        # Labels are a child display of contours.  Disabling contours never
        # changes the stored label preference; it only makes the checkbox
        # temporarily unavailable until the lines are shown again.
        labels_enabled = bool(available.get('contour_labels', False) and
                              self.layer_controls['contours'].isChecked())
        self.layer_controls['contour_labels'].setEnabled(labels_enabled)
        self.update_contour_controls()
        self.result_notice.setText(self.result_message or '当前项目尚无可显示的扩散结果。')

    def load_opacity(self, *_):
        self.map_hover.sync()
        self.map_hover.stop()
        key = self.opacity_layer.currentData()
        self.opacity_controls.setVisible(key in TRANSPARENCY_LAYERS)
        palette_visible = key in ('h2s', 'gas', 'gas_mass')
        self.palette_label.setVisible(palette_visible); self.palette.setVisible(palette_visible)
        self.smooth.setVisible(palette_visible); self.smooth_note.setVisible(palette_visible)
        if key not in TRANSPARENCY_LAYERS:return
        value = self.values()[key]['transparency']
        self.opacity.blockSignals(True); self.opacity.setValue(value); self.opacity.blockSignals(False)
        self.opacity_label.setText(f'{value}%'+('（不透明）' if value == 0 else '（全透明）' if value == 100 else ''))
        if palette_visible:
            palette_id = self.preferences.palette(self.palette_key, key) if self.preferences else 'multicolor'
            index = self.palette.findData(palette_id)
            self.palette.blockSignals(True); self.palette.setCurrentIndex(max(0, index)); self.palette.blockSignals(False)
            smooth = self.preferences.smoothing(self.palette_key, key) if self.preferences else True
            self.smooth.blockSignals(True); self.smooth.setChecked(smooth); self.smooth.blockSignals(False)
            self.update_smoothing_notice('')
        if key in CONTOUR_LAYER_IDS and self.available().get(key, False):
            self._active_contour_layer = key
        if hasattr(self, 'contour_count_value'):
            self.update_contour_controls()

    def current_contour_layer(self):
        available = self.available()
        selected = self.opacity_layer.currentData()
        if selected in CONTOUR_LAYER_IDS and available.get(selected, False):
            return selected
        if self._active_contour_layer in CONTOUR_LAYER_IDS and available.get(self._active_contour_layer, False):
            return self._active_contour_layer
        values = self.values()
        for key in CONTOUR_LAYER_IDS:
            if available.get(key, False) and values.get(key, {}).get('visible'):
                return key
        return next((key for key in CONTOUR_LAYER_IDS if available.get(key, False)), None)

    def contour_count_for(self, layer_id):
        if layer_id not in CONTOUR_LAYER_IDS:
            return DEFAULT_CONTOUR_COUNT
        if self.preferences and self.palette_key:
            return self.preferences.contour_count(self.palette_key, layer_id)
        from .m6_view_state import default_contour_count
        return self._session_contour_counts.get((self.palette_key, layer_id), default_contour_count(layer_id))

    def update_contour_controls(self):
        layer_id = self.current_contour_layer()
        count = self.contour_count_for(layer_id)
        enabled = bool(layer_id and self.layer_controls['contours'].isChecked() and
                       self.available().get('contours', False))
        if 'contour_labels' in self.layer_controls:
            self.layer_controls['contour_labels'].setEnabled(
                bool(enabled and self.available().get('contour_labels', False)))
        self.contour_count_value.setText(str(count))
        layer_title = next((title for _group, key, title, _default in LAYERS if key == layer_id), '当前云图')
        self.contour_count_value.setToolTip(f'{layer_title}：{count}条辅助等值线')
        self.contour_minus.setEnabled(enabled and count > MIN_CONTOUR_COUNT)
        self.contour_plus.setEnabled(enabled and count < MAX_CONTOUR_COUNT)

    def adjust_contour_count(self, delta):
        layer_id = self.current_contour_layer()
        if not layer_id or not self.layer_controls['contours'].isChecked():
            return
        old_count = self.contour_count_for(layer_id)
        count = max(MIN_CONTOUR_COUNT, min(MAX_CONTOUR_COUNT, old_count + int(delta)))
        if count == old_count:
            self.update_contour_controls(); return
        if self.preferences and self.palette_key:
            self.preferences.set_contour_count(self.palette_key, layer_id, count)
        else:
            self._session_contour_counts[(self.palette_key, layer_id)] = count
        self._active_contour_layer = layer_id
        self.update_contour_controls()
        self._contour_redraw_timer.start()

    def _apply_contour_count_change(self, redraw=True):
        self._contour_redraw_timer.stop()
        self.persist()
        if redraw:
            self.redraw()

    def persist(self):
        message=self.preferences.save() if self.preferences else '请先保存项目并选择区域。'
        self.save_status.setText(message);self.cursor.setText(message)

    def set_visibility(self, key, value):
        self.values()[key]['visible'] = value
        if key in CONTOUR_LAYER_IDS and value:
            self._active_contour_layer = key
        if key == 'contours' and not value:
            self._contour_redraw_timer.stop()
        self.update_contour_controls(); self.persist(); self.redraw()

    def set_transparency(self, value):
        key=self.opacity_layer.currentData()
        if key not in TRANSPARENCY_LAYERS:return
        self.values()[key]['transparency'] = value
        self.load_opacity(); self.persist(); self.redraw()

    def set_palette(self, *_):
        key = self.opacity_layer.currentData()
        if key not in ('h2s', 'gas', 'gas_mass'):return
        if self.preferences:self.preferences.set_palette(self.palette_key, key, self.palette.currentData())
        self.persist(); self.redraw()

    def set_smoothing(self, enabled):
        key = self.opacity_layer.currentData()
        if key not in ('h2s', 'gas', 'gas_mass'):return
        if self.preferences:self.preferences.set_smoothing(self.palette_key, key, bool(enabled))
        self.persist(); self.redraw()

    def update_smoothing_notice(self, issue=''):
        key = self.opacity_layer.currentData()
        if key not in ('h2s', 'gas', 'gas_mass'):return
        if issue and self.smooth.isChecked():
            self.smooth_note.setText(f'当前网格无法平滑，已保留原始显示：{issue}。')
        elif self.smooth.isChecked():
            self.smooth_note.setText('双线性显示，不改变计算精度。')
        else:
            self.smooth_note.setText('正在显示原始网格色块。')
        if key == 'gas' and self.static_result and 'gas' in self.static_result.layers:
            from .gas_contours import display_data, gas_notice, gas_conversion_warning
            layer = self.static_result.layers['gas']
            data, unit, volume = display_data(layer)
            if volume:
                self.smooth_note.setText(self.smooth_note.text()+'\n'+gas_notice(data,self.contour_count_for('gas'),layer.lfl_vol_percent))
                self.smooth_note.setToolTip(layer.volume_basis)
                warning = gas_conversion_warning(layer, self.static_result.task_id if self.static_result else '')
                if warning:
                    self.smooth_note.setText(self.smooth_note.text()+'\n'+warning)
            else:
                self.smooth_note.setText(self.smooth_note.text()+'\n未确认体积浓度换算条件，保留原单位。')
                self.smooth_note.setToolTip('')
        else:
            self.smooth_note.setToolTip('')

    def show_details(self):
        if self.context is None:
            QMessageBox.information(self, '空间资料详情', '当前没有可查看的空间资料。');return
        c=self.context;provenance='开发演示资料，非工程数据' if c.quality=='development_synthetic' else '资料来源沿用模块1'
        text=(f'区域：{c.name}\n范围：{c.frame.xmax-c.frame.xmin:g} × {c.frame.ymax-c.frame.ymin:g} m\n'
              f'坐标：原图左下角为原点，X向东、Y向北，单位m\n显示：保持模块1原始底图比例，坐标标签使用局部米制坐标\n资料：{provenance}\n'
              '底图为模块1已登记区域图片；不推算经纬度或在线卫星影像。')
        text += '\n\n' + self.concentration_query.details()
        text += '\n\n' + self.vce_layer.query.details()
        if self.vce_layer.snapshot is not None:
            snap=self.vce_layer.snapshot
            text+=f'\n当前VCE来源：{self.vce_layer.sources.currentText()}；原爆炸中心（{snap.source_x_m:g}, {snap.source_y_m:g}）m。'
        QMessageBox.information(self, '空间资料详情', text)

    def _target_at(self,x,y):
        if self.context is None:return None
        frame=self.context.frame
        candidates=[(w.well_name,w.x_m,w.y_m,'井站',*frame.local_to_display(w.x_m,w.y_m)) for w in self.context.wells]
        if self.source is not None:candidates.append(('泄漏点',self.source[0],self.source[1],'泄漏点',*frame.local_to_display(*self.source)))
        for kind,records in (('人口区域',self.context.populations),('敏感目标',self.context.targets)):
            for record in records:
                points=record.geometry.points
                lx=sum(p.x_m for p in points)/len(points);ly=sum(p.y_m for p in points)/len(points)
                candidates.append((record.name,lx,ly,kind,*frame.local_to_display(lx,ly)))
        if not candidates:return None
        nearest=min(candidates,key=lambda p:(p[4]-x)**2+(p[5]-y)**2)
        tolerance=.035*max(self.ax.get_xlim()[1]-self.ax.get_xlim()[0],self.ax.get_ylim()[1]-self.ax.get_ylim()[0])
        return nearest if ((nearest[4]-x)**2+(nearest[5]-y)**2)**.5<=tolerance else None

    def query(self, event):
        if self.context and event.inaxes is self.ax and event.xdata is not None and event.ydata is not None:
            target=self._target_at(event.xdata,event.ydata)
            if target:self.cursor.setText(f'{target[3]}：{target[0]}｜X={target[1]:.2f} m，Y={target[2]:.2f} m')
            else:
                x_m,y_m=self.context.frame.display_to_local(event.xdata,event.ydata)
                self.cursor.setText(f'局部坐标 X={x_m:.2f} m，Y={y_m:.2f} m')

    def zoom_map(self,event):
        self.concentration_popup.hide()
        if self.context is None or event.inaxes is not self.ax or event.xdata is None or event.ydata is None:return
        xlim=self.ax.get_xlim();ylim=self.ax.get_ylim();factor=.82 if event.step>0 else 1/.82
        fullx=self.context.frame.pixel_width;fully=self.context.frame.pixel_height
        width=(xlim[1]-xlim[0])*factor;height=(ylim[1]-ylim[0])*factor
        if width<fullx*.01 or height<fully*.01 or width>fullx*8 or height>fully*8:return
        rx=(event.xdata-xlim[0])/(xlim[1]-xlim[0]);ry=(event.ydata-ylim[0])/(ylim[1]-ylim[0])
        self.ax.set_xlim(event.xdata-rx*width,event.xdata+(1-rx)*width)
        self.ax.set_ylim(event.ydata-ry*height,event.ydata+(1-ry)*height)
        self._store_view();self.canvas.draw_idle();self._gas_label_timer.start()

    def map_press(self,event):
        if event.inaxes is not self.ax or event.xdata is None or event.ydata is None:return
        if event.button==2:
            self.concentration_popup.hide()
            self._pan_state=(event.xdata,event.ydata,self.ax.get_xlim(),self.ax.get_ylim())
            self.canvas.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif event.button==1:self.query(event)

    def clear_concentration_query(self):
        self.concentration_popup.hide()
        self.concentration_query = ConcentrationQuery(None)

    def prepare_concentration_query(self):
        self.concentration_popup.hide()
        self.concentration_query = ConcentrationQuery(self.static_result)

    def eventFilter(self, watched, event):
        if watched is self.canvas and event.type() in (QEvent.Type.Leave, QEvent.Type.Hide):
            self.concentration_popup.hide()
        return super().eventFilter(watched, event)

    def hideEvent(self, event):
        self.clear_concentration_query()
        from .vce_hover import VceQuery
        self.vce_layer.query=VceQuery()
        super().hideEvent(event)

    def showEvent(self, event):
        self.prepare_concentration_query()
        self.vce_layer.prepare_query()
        super().showEvent(event)

    def update_concentration_hover(self, event):
        if self.concentration_query.result is not self.static_result:
            self.prepare_concentration_query()
        def text_at(u,v):
            x,y=self.context.frame.display_to_local(u,v)
            if self.opacity_layer.currentData()=='overpressure':
                return self.vce_layer.query.text(x,y)
            return '扩散浓度\n'+self.concentration_query.text(x,y)
        self.map_hover.update(event,getattr(self,'ax',None),text_at,
                              active=self._pan_state is None and self.context is not None)

    def map_move(self,event):
        self.update_concentration_hover(event)
        if self._pan_state is None or event.inaxes is not self.ax or event.xdata is None or event.ydata is None:return
        x,y,xlim,ylim=self._pan_state;dx=event.xdata-x;dy=event.ydata-y
        self.ax.set_xlim(xlim[0]-dx,xlim[1]-dx);self.ax.set_ylim(ylim[0]-dy,ylim[1]-dy)
        self.canvas.draw_idle()

    def map_release(self,event):
        if self._pan_state is not None:
            self._pan_state=None;self.canvas.setCursor(Qt.CursorShape.CrossCursor);self._store_view()
            self._gas_label_timer.start()

    def _refresh_gas_labels(self):
        from .m6_map_canvas import refresh_gas_labels
        refresh_gas_labels(self)

    def _store_view(self):
        if hasattr(self,'ax') and self.context:self._view_limits=(self.ax.get_xlim(),self.ax.get_ylim())

    def fit_map(self):
        """Restore the full registered map extent without altering layer data."""
        self._pan_state = None
        self.canvas.setCursor(Qt.CursorShape.CrossCursor)
        self._view_limits=None
        self.redraw(reset_view=True)

    def redraw(self,reset_view=False):
        self.concentration_popup.hide()
        from .m6_map_canvas import draw_overview
        draw_overview(self,reset_view=reset_view)

    def on_visual_theme_changed(self, _theme):
        self.redraw(reset_view=False)


class ResultsFramework(QWidget):
    """Five user-facing pages sharing the existing result browser/exporter."""
    TITLES = ('综合态势', '气体扩散', '火灾爆炸', '风险评价', '数据输出')
    def __init__(self, host, browser):
        super().__init__()
        self.browser = browser
        self.host = host
        self.jet_page = None
        self.fireball_page = None
        self.vce_page = None
        self.risk_results_page = None
        self.fire_tabs = None
        box = QVBoxLayout(self);box.setContentsMargins(8,6,8,6);box.setSpacing(4)
        if features.RESULT_IMAGE_EXPORT:
            image_button=QPushButton('导出当前结果图片');image_button.clicked.connect(lambda:self.host.safe(self.export_current_image));box.addWidget(image_button)
        self.tabs = QTabWidget(); box.addWidget(self.tabs)
        self.overview = OverviewPage(host); self.tabs.addTab(self.overview, self.TITLES[0])
        self.pages = {}
        for i, title in enumerate(self.TITLES[1:], 1):
            page = QWidget(); QVBoxLayout(page); self.pages[i] = page
            if i == 2:
                # The fire canvas fits the viewport; its controls scroll locally.
                # An outer scroll area would enlarge/crop the canvas on small windows.
                self.tabs.addTab(page,title)
            else:
                if i == 3:
                    # At the smallest supported window, preserve readable map
                    # and F-N axes and let the user scroll the risk page.
                    page.setMinimumSize(685, 495)
                scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(page)
                self.tabs.addTab(scroll, title)
        self.gas_tabs = QTabWidget()
        from .m6_steady_monitor import SteadyMonitorPage
        self.steady_page = SteadyMonitorPage(host, self.overview)
        from .m6_dynamic import DynamicDispersionPage
        self.dynamic_page = DynamicDispersionPage(host, self.overview)
        self.gas_tabs.addTab(self.steady_page, '稳态监测点浓度')
        self.gas_tabs.addTab(self.dynamic_page, '动态扩散过程')
        self.pages[1].layout().addWidget(self.gas_tabs)
        self.pages[4].layout().addWidget(browser)
        self.tabs.currentChanged.connect(self.select_page)
        self.gas_tabs.currentChanged.connect(self.select_gas_mode)
        self._dirty_pages={'overview','steady','dynamic','jet','fireball','vce','risk','browser'}
        self._preferred_task=None;self._preferred_dynamic_task=None

    def export_current_image(self):
        features.require_enabled('RESULT_IMAGE_EXPORT')
        from pathlib import Path
        from PySide6.QtWidgets import QInputDialog,QFileDialog
        from .result_image import image_filename,export_figure
        index=self.tabs.currentIndex()
        if index==3:
            if self.risk_results_page:self.risk_results_page.export_image()
            return
        if index==4:raise ValueError('请先选择地图或曲线结果页。')
        page=self.overview if index==0 else (self.steady_page if self.gas_tabs.currentIndex()==0 else self.dynamic_page) if index==1 else (self.jet_page,self.fireball_page,self.vce_page)[self.fire_tabs.currentIndex()]
        if not page or not getattr(page,'fig',None) or not self.host.session.document:raise ValueError('当前没有可导出的结果图。')
        project=self.host.session.document.name
        kind=self.TITLES[index]+(' '+self.fire_tabs.tabText(self.fire_tabs.currentIndex()) if index==2 else '')
        selector=next((getattr(page,key) for key in ('results','sources','records') if hasattr(page,key)),None)
        scene=selector.currentText() if selector is not None else '当前结果'
        dpi,ok=QInputDialog.getItem(self,'图片分辨率','dpi',['150','300','600'],1,False)
        if not ok:return
        path,selected_format=QFileDialog.getSaveFileName(self,'导出当前结果图',image_filename(project,scene,kind),'PNG图片 (*.png);;JPG图片 (*.jpg)')
        if not path:return
        path=Path(path).with_suffix('.jpg' if 'JPG' in selected_format else '.png')
        context=getattr(page,'context',None)
        attribution=(context.map_source or f'M1区域 {context.name} / {context.map_path.name}（供应方见原始底图标识）') if context and context.map_path else ''
        export_figure(page.fig,path,dpi=int(dpi),project=project,scene=scene,result_type=kind,map_source=attribution)

    def _load_overview(self):
        if 'overview' not in self._dirty_pages:return
        self.overview.reload(preferred_task=self._preferred_task)
        self._dirty_pages.discard('overview')

    def _load_gas_page(self,index):
        if index==0:
            self.dynamic_page.deactivate()
            if 'steady' in self._dirty_pages:
                self.steady_page.reload(preferred_task=self._preferred_task)
                self._dirty_pages.discard('steady')
        elif 'dynamic' in self._dirty_pages:
            self.dynamic_page.reload(preferred_task=self._preferred_dynamic_task)
            self._dirty_pages.discard('dynamic')

    def select_page(self, index):
        if index != 1:self.dynamic_page.deactivate()
        if index == 0:
            self._load_overview()
        elif index == 1:
            self.browser.hide()
            self._load_gas_page(self.gas_tabs.currentIndex())
        elif index == 2:
            if self.jet_page is None:
                from .m6_jet_fire import JetFirePage
                self.fire_tabs = QTabWidget()
                self.jet_page = JetFirePage(self.host)
                self.fire_tabs.addTab(self.jet_page, '喷射火地面场')
                self.fireball_holder = QWidget(); QVBoxLayout(self.fireball_holder)
                self.fire_tabs.addTab(self.fireball_holder, '火球地面场')
                self.vce_holder = QWidget(); QVBoxLayout(self.vce_holder)
                self.fire_tabs.addTab(self.vce_holder, 'VCE超压地面场')
                self.pages[2].layout().addWidget(self.fire_tabs)
                self.fire_tabs.currentChanged.connect(self.select_fire_mode)
            self.select_fire_mode(self.fire_tabs.currentIndex())
        elif index==3:
            self.browser.hide()
            if self.risk_results_page is None:
                from .m6_risk import RiskResultsPage
                self.risk_results_page=RiskResultsPage(self.host)
                self.pages[3].layout().addWidget(self.risk_results_page)
            if 'risk' in self._dirty_pages:
                self.risk_results_page.reload()
                self._dirty_pages.discard('risk')
        elif index:
            target = self.pages[index].layout()
            target.addWidget(self.browser)
            self.browser.category = {1: ('m3',), 2: ('m4', 'link'), 3: ('m5',), 4: None}[index]
            if 'browser' in self._dirty_pages:
                self.browser.reload()
                self._dirty_pages.discard('browser')
            self.browser.show()

    def select_fire_mode(self, index):
        if self.tabs.currentIndex()!=2:return
        if index==0:
            self.browser.hide()
            if 'jet' in self._dirty_pages:
                self.jet_page.reload()
                self._dirty_pages.discard('jet')
        elif index==1:
            self.browser.hide()
            if self.fireball_page is None:
                from .m6_fireball import FireballPage
                self.fireball_page=FireballPage(self.host)
                self.fireball_holder.layout().setContentsMargins(0,0,0,0)
                self.fireball_holder.layout().addWidget(self.fireball_page)
            if 'fireball' in self._dirty_pages:
                self.fireball_page.reload()
                self._dirty_pages.discard('fireball')
        elif index==2:
            self.browser.hide()
            if self.vce_page is None:
                from .m6_vce import VcePage
                self.vce_page=VcePage(self.host)
                self.vce_holder.layout().setContentsMargins(0,0,0,0)
                self.vce_holder.layout().addWidget(self.vce_page)
            if 'vce' in self._dirty_pages:
                self.vce_page.reload()
                self._dirty_pages.discard('vce')

    def select_gas_mode(self, index):
        if self.tabs.currentIndex()==1:self._load_gas_page(index)

    def reload(self, preferred_task=None, preferred_dynamic_task=None):
        self._preferred_task=preferred_task or self._preferred_task
        self._preferred_dynamic_task=preferred_dynamic_task or self._preferred_dynamic_task
        self._dirty_pages.update(('overview','steady','dynamic','jet','fireball','vce','risk','browser'))
        self.select_page(self.tabs.currentIndex())

    def reset(self):
        self.dynamic_page.reset(); self.steady_page.reset(); self.overview.reset(); self.browser.reset()
        if self.jet_page is not None:self.jet_page.reset()
        if self.fireball_page is not None:self.fireball_page.reset()
        if self.vce_page is not None:self.vce_page.reset()
        if self.risk_results_page is not None:self.risk_results_page.reset()
        self._preferred_task=None;self._preferred_dynamic_task=None
        self._dirty_pages={'overview','steady','dynamic','jet','fireball','vce','risk','browser'}
        self.tabs.blockSignals(True);self.tabs.setCurrentIndex(0);self.tabs.blockSignals(False)
