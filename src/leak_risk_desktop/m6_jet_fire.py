"""Lazy M6 vertical jet field page; display settings never enter native inputs."""
from __future__ import annotations
from .map_layout import map_axes, metric, map_colorbar, colorbar_axis

from common import feature_flags as features
import logging
import numpy as np
from PySide6.QtCore import Qt, QThread, Signal, QTimer
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QGridLayout,QFormLayout,QLabel,QComboBox,
    QPushButton,QCheckBox,QSlider,QSpinBox,QDoubleSpinBox,QLineEdit,QSplitter,QScrollArea,QGroupBox,QProgressBar,QSizePolicy)
from .jet_field import JetFieldStore, FieldSettings
from .m6_gis_data import M1SpatialReader
from .visual_theme import style_matplotlib_figure


class FieldWorker(QThread):
    progress = Signal(object)
    completed = Signal(object, str, str)

    def __init__(self, store, task, context, settings, parent):
        super().__init__(parent)
        self.store,self.task,self.context,self.settings=store,task,context,settings

    def run(self):
        try:
            field=self.store.generate(self.task,self.context,self.settings,self.progress.emit,self.isInterruptionRequested)
            if self.isInterruptionRequested():raise InterruptedError('用户取消了空间场生成。')
            self.completed.emit(field,'succeeded','')
        except InterruptedError as exc:self.completed.emit(None,'cancelled',str(exc))
        except Exception as exc:
            logging.getLogger(__name__).exception('Consequence field evaluation failed')
            self.completed.emit(None,'failed',str(exc))


class JetFirePage(QWidget):
    """Uses original M1 raster/local metres; no rotation or guessed source height."""
    store_type = JetFieldStore
    model = 'jet_fire'
    clip_to_basemap = False
    label = '喷射火'
    source_label = '泄漏点 ⊙ 竖直向上'
    plane_text = '0 m（D09平坦地面）\n源高也必须为0 m；不是海拔。'
    intro = '选择已完成的喷射火结果；本页仅支持竖直喷射地面场。'
    values_key = 'values_kw_m2'
    thresholds_key = 'thresholds_kw_m2'
    display_unit = 'kW/m²'
    quantity_title = '热辐射'
    cmap = 'inferno'
    colorbar_label = '热辐射 kW/m²（对数）'
    impact_reference = '泄漏点'
    impact_attributes = {
        'minor':'minor_injury_distance_from_leak_m',
        'severe':'severe_injury_distance_from_leak_m',
        'fatal':'fatality_distance_from_leak_m',
    }

    def __init__(self, host):
        super().__init__(); self.host=host; self.epoch=0; self.worker=None
        self.context=None;self.field=None;self.request=None;self.store=None;self._stamp=None
        self._snapshot=None;self._native_result=None
        self._owner=None
        box=QVBoxLayout(self);box.setContentsMargins(4,4,4,4)
        row=QHBoxLayout();row.addWidget(QLabel('区域'))
        self.regions=QComboBox();row.addWidget(self.regions,1)
        self.results=QComboBox();row.addWidget(self.results,2)
        refresh=QPushButton('刷新');refresh.clicked.connect(lambda:self.reload(force=True));row.addWidget(refresh);box.addLayout(row)
        self.notice=QLabel(self.intro)
        self.notice.setWordWrap(True);box.addWidget(self.notice)
        split=QSplitter();split.setChildrenCollapsible(False);box.addWidget(split,1);self.splitter=split
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.font_manager import FontProperties
        self.font=FontProperties(fname='C:/Windows/Fonts/msyh.ttc')
        self.fig=Figure(figsize=(8,5),dpi=100,constrained_layout=True);self.canvas=FigureCanvasQTAgg(self.fig)
        self.canvas.setMinimumSize(280,240)
        mapbox=QWidget();ml=QVBoxLayout(mapbox);ml.setContentsMargins(0,0,0,0)
        ml.addWidget(self.canvas,1)
        self.position=QLabel('滚轮缩放｜中键平移｜左键查看原始采样值');self.position.setWordWrap(True)
        tools=QHBoxLayout()
        from .result_image import SavePictureButton
        self.save_picture=SavePictureButton(self,self.label+'地面场',lambda:self.fig,lambda:self.context is not None)
        tools.addWidget(self.save_picture);tools.addWidget(self.position,1);ml.addLayout(tools)
        generation_row=QHBoxLayout();generation_row.setContentsMargins(0,0,0,0);generation_row.setSpacing(8)
        self.generation_stage=QLabel('尚未生成');self.generation_stage.setObjectName('FieldGenerationStage')
        self.generation_stage.setMinimumWidth(126);self.generation_stage.setMaximumWidth(230)
        self.generation_progress=QProgressBar();self.generation_progress.setObjectName('CalculationProgress')
        self.generation_progress.setRange(0,100);self.generation_progress.setValue(0);self.generation_progress.setTextVisible(False)
        self.generation_progress.setMinimumWidth(150);self.generation_progress.setMaximumHeight(22)
        self.generation_percent=QLabel('0%');self.generation_percent.setMinimumWidth(42)
        self.generation_percent.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
        self.cancel_generation_button=QPushButton('取消');self.cancel_generation_button.setFixedWidth(58)
        self.cancel_generation_button.setEnabled(False);self.cancel_generation_button.clicked.connect(self.cancel_generation)
        generation_row.addWidget(self.generation_stage);generation_row.addWidget(self.generation_progress,1)
        generation_row.addWidget(self.generation_percent);generation_row.addWidget(self.cancel_generation_button)
        ml.addLayout(generation_row)
        split.addWidget(mapbox)
        panel=QWidget();panel.setMinimumWidth(0);pl=QVBoxLayout(panel)
        self.summary_group=QGroupBox('影响距离摘要');self.summary_grid=QGridLayout(self.summary_group)
        self.summary_grid.setContentsMargins(10,8,10,8);self.summary_grid.setHorizontalSpacing(12);self.summary_grid.setVerticalSpacing(6)
        self.summary_cells=[];self.summary_values={}
        for key,title in (('minor','轻伤最大影响距离'),('severe','重伤最大影响距离'),('fatal','死亡最大影响距离')):
            cell=QWidget();layout=QVBoxLayout(cell);layout.setContentsMargins(0,0,0,0);layout.setSpacing(1)
            heading=QLabel(title);heading.setObjectName('SummaryCaption')
            value=QLabel('—');value.setObjectName('SummaryValue');value.setWordWrap(True)
            layout.addWidget(heading);layout.addWidget(value)
            self.summary_cells.append(cell);self.summary_values[key]=value
        self._layout_summary(1);pl.addWidget(self.summary_group)
        source_text=f'距离基准：{self.impact_reference}；数值来自当前选中计算结果。'
        if self.model=='jet_fire':source_text+=' 本次采样最大值不代表全空间最大值。'
        source=QLabel(source_text)
        source.setWordWrap(True);source.setObjectName('MutedText');self.summary_source=source;pl.addWidget(source)
        self.model_summary_group=None;self.model_summary_grid=None;self.model_summary_cells=[]
        if self.model=='jet_fire':
            self.model_summary_group=QGroupBox('喷射火结果信息');self.model_summary_grid=QGridLayout(self.model_summary_group)
            self.model_summary_grid.setContentsMargins(10,8,10,8);self.model_summary_grid.setHorizontalSpacing(12);self.model_summary_grid.setVerticalSpacing(6)
            for key,title in (('direction','喷射方向'),('flame','火焰长度'),('sample_max','本次有效采样最大值')):
                cell=QWidget();layout=QVBoxLayout(cell);layout.setContentsMargins(0,0,0,0);layout.setSpacing(1)
                heading=QLabel(title);heading.setObjectName('SummaryCaption')
                value=QLabel('—');value.setObjectName('SummaryHighlight' if key=='sample_max' else 'SummaryValue')
                value.setWordWrap(True);layout.addWidget(heading);layout.addWidget(value)
                self.model_summary_cells.append(cell);self.summary_values[key]=value
            self._layout_model_summary(1);pl.addWidget(self.model_summary_group)
        form=QFormLayout();pl.addLayout(form);form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        height=QLabel(self.plane_text);height.setWordWrap(True);form.addRow('评价高度',height)
        self.generate=QPushButton(f'生成{self.quantity_title}场');self.generate.clicked.connect(self.start);pl.addWidget(self.generate)
        self.cloud=QCheckBox(f'{self.quantity_title}云图');self.cloud.setChecked(True);pl.addWidget(self.cloud)
        self.contours=QCheckBox('登记阈值等值线');self.contours.setChecked(True);pl.addWidget(self.contours)
        self.labels=QCheckBox('等值线数值标注');self.labels.setChecked(True);pl.addWidget(self.labels)
        from .jet_display import PALETTES
        palette_row=QHBoxLayout();palette_row.addWidget(QLabel('云图配色'))
        self.palette=QComboBox()
        for key,title in PALETTES:self.palette.addItem(title,key)
        self.palette.setToolTip(f'红色代表高{self.quantity_title}；配色只影响显示，不改变数值或后果范围。')
        palette_row.addWidget(self.palette,1);pl.addLayout(palette_row)
        self.palette.currentIndexChanged.connect(self.palette_changed)
        self.display_floor=QDoubleSpinBox(self);self.display_floor.setRange(0,1_000_000);self.display_floor.setDecimals(4)
        self.display_floor.setSpecialValueText('自动');self.display_floor.setSuffix(f' {self.display_unit}')
        self.display_floor.setToolTip('仅控制有效低值区域的显示透明渐变；自动采用最低登记阈值。不修改原始数值、等值线或阈值判断。')
        self.display_floor.hide()
        pl.addWidget(QLabel('云图透明度'))
        self.opacity=QSlider(Qt.Orientation.Horizontal);self.opacity.setRange(0,100);self.opacity.setValue(45);pl.addWidget(self.opacity)
        fit=QPushButton('适应窗口');fit.clicked.connect(self.fit_map);pl.addWidget(fit)
        base=QPushButton('显示完整底图');base.clicked.connect(self.fit_map);pl.addWidget(base)
        base.setToolTip('完整显示底图；云图、等值线和标注仅显示底图范围内部分，物理范围不变。' if self.clip_to_basemap else '同时容纳完整底图与当前结果范围；统一缩放所有图层，不改变物理范围。')
        self.advanced_toggle=QPushButton('高级显示设置');self.advanced_toggle.setCheckable(True);self.advanced_toggle.setChecked(False)
        pl.addWidget(self.advanced_toggle)
        self.advanced_panel=QWidget();advanced=QFormLayout(self.advanced_panel)
        advanced.setContentsMargins(8,4,8,4);advanced.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.auto=QCheckBox('自动确定结果图范围');self.auto.setChecked(True);advanced.addRow(self.auto)
        self.initial=QLineEdit();self.initial.setPlaceholderText('自动：由现有结果阈值确定');advanced.addRow('结果图半宽（m）',self.initial)
        self.maximum=QDoubleSpinBox();self.maximum.setRange(.1,100000);self.maximum.setValue(self.store_type.default_max_half_width_m);advanced.addRow('最大显示半宽（m）',self.maximum)
        self.nodes=QSpinBox();self.nodes.setRange(11,201);self.nodes.setSingleStep(2);self.nodes.setValue(81);advanced.addRow('每轴采样数',self.nodes)
        self.budget=QLabel('结果图按当前设置采样；不会改变上游扩散计算域或原结果。超出模型范围及未知区域不外推。')
        self.budget.setWordWrap(True);advanced.addRow(self.budget)
        self.advanced_panel.setVisible(False);self.advanced_toggle.toggled.connect(self.advanced_panel.setVisible);pl.addWidget(self.advanced_panel)
        self.detail=QLabel('内测筛查；无效点保持未知，不补零。\n等值线为采样值的显示连线，非新增伤害标准。')
        self.detail.setWordWrap(True)
        # Frozen composition fingerprints are long unbroken strings. Their
        # minimum text width must not widen this vertically scrolling panel:
        # otherwise focusing Generate scrolls the hidden horizontal bar.
        self.detail.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        pl.addWidget(self.detail);pl.addStretch()
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(panel);scroll.setMinimumWidth(250);scroll.setMaximumWidth(310)
        self._controls_scroll=scroll
        split.addWidget(scroll);split.setStretchFactor(0,3);split.setStretchFactor(1,1);split.setSizes([900,270])
        self.regions.currentIndexChanged.connect(self.select_region)
        self.results.currentIndexChanged.connect(lambda:self.select_result(restore=True))
        for c in (self.cloud,self.contours,self.labels):c.toggled.connect(lambda:self.draw())
        self.opacity.valueChanged.connect(lambda:self.draw())
        self.display_floor.valueChanged.connect(lambda:self.draw())
        for c in (self.initial,):c.editingFinished.connect(self.settings_changed)
        for c in (self.maximum,self.nodes):c.valueChanged.connect(self.settings_changed)
        self.auto.toggled.connect(self.settings_changed)
        self.canvas.mpl_connect('scroll_event',self.zoom)
        self.canvas.mpl_connect('button_press_event',self.press)
        self.canvas.mpl_connect('motion_notify_event',self.move)
        self.canvas.mpl_connect('button_release_event',lambda e:setattr(self,'_pan',None))
        self._pan=None;self._loading=False;self.generate.setEnabled(False)

    def set_generation_progress(self,stage,percent=None,detail=None):
        """Determinate display only; unknown stages retain the last true value."""
        value=self.generation_progress.value() if percent is None else max(self.generation_progress.value(),min(100,int(percent)))
        self.generation_stage.setText(stage);self.generation_stage.setToolTip(detail or stage)
        self.generation_percent.setText(f'{value}%');self.generation_progress.setRange(0,100);self.generation_progress.setValue(value)

    def reset_generation_progress(self,stage,value=0,detail=None):
        """Start a new task/selection without inheriting a prior 100 percent."""
        value=max(0,min(100,int(value)));self.generation_stage.setText(stage)
        self.generation_stage.setToolTip(detail or stage);self.generation_percent.setText(f'{value}%')
        self.generation_progress.setRange(0,100);self.generation_progress.setValue(value)

    def on_generation_progress(self,state):
        if not isinstance(state,dict):
            self.set_generation_progress(str(state),None);return
        detail=state.get('stage','正在处理')
        if state.get('completed') is not None and state.get('total'):
            detail+=f'：{state["completed"]:,}/{state["total"]:,}点'
        self.set_generation_progress(state.get('stage','正在处理'),state.get('percent'),detail)

    def cancel_generation(self):
        worker=self.worker
        if worker is None or not worker.isRunning():return
        worker.requestInterruption();self.cancel_generation_button.setEnabled(False)
        self.set_generation_progress('正在取消',None,'正在等待当前采样点结束，不会保存未完整场。')

    def interrupt_generation(self):
        worker=self.worker
        if worker is not None and worker.isRunning():worker.requestInterruption()

    def _layout_summary(self,columns):
        if self.summary_grid is None:return
        while self.summary_grid.count():self.summary_grid.takeAt(0)
        for index,cell in enumerate(self.summary_cells):self.summary_grid.addWidget(cell,index//columns,index%columns)
        for column in range(3):self.summary_grid.setColumnStretch(column,1 if column<columns else 0)

    def _layout_model_summary(self,columns):
        if self.model_summary_grid is None:return
        while self.model_summary_grid.count():self.model_summary_grid.takeAt(0)
        for index,cell in enumerate(self.model_summary_cells):self.model_summary_grid.addWidget(cell,index//columns,index%columns)
        for column in range(3):self.model_summary_grid.setColumnStretch(column,1 if column<columns else 0)

    @staticmethod
    def _shown(value,unit=''):
        if value is None or not np.isfinite(value):return '—'
        return f'{value:.4g} {unit}'.strip()

    def update_summary(self):
        snap=self._snapshot;native=self._native_result
        if snap is None or native is None:
            for value in self.summary_values.values():value.setText('—');value.setToolTip(f'当前没有可追溯的{self.label}结果。')
            return
        for key,(value,status) in self.impact_distances(native).items():
            widget=self.summary_values[key]
            widget.setText(self._shown(value,'m') if value is not None else ('无法确定' if status else '—'))
            widget.setToolTip(status or f'模型原始输出；距离参考位置为{self.impact_reference}。')
        if self.model!='jet_fire':return
        if native.jet_direction=='vertical':direction='竖直向上'
        else:
            azimuth=snap.jet_azimuth_deg_clockwise_from_positive_y
            direction='水平' if azimuth is None else f'水平 · 方位角 {azimuth:g}°'
        self.summary_values['direction'].setText(direction)
        self.summary_values['flame'].setText(self._shown(native.flame_length_m,'m'))
        maximum=None
        if self.field is not None:
            finite=np.asarray(self.field[self.values_key],dtype=float)
            finite=finite[np.isfinite(finite)]
            if finite.size:maximum=float(finite.max())
        self.summary_values['sample_max'].setText(self._shown(maximum,self.display_unit))
        self.summary_values['sample_max'].setToolTip(
            '当前显示范围内有效采样点的最大值；已排除未知、奇点和不适用点。' if maximum is not None else
            '尚未生成当前设置对应的二维采样场。')

    def impact_distances(self,native):
        return {key:(getattr(native,attribute,None),None) for key,attribute in self.impact_attributes.items()}

    def settings(self):
        try: initial=float(self.initial.text()) if self.initial.text().strip() else None
        except ValueError:raise ValueError('请填写有效的初始/手动半宽。') from None
        value=FieldSettings(automatic=self.auto.isChecked(),initial_half_width_m=initial,
            max_half_width_m=self.maximum.value(),nodes_per_axis=self.nodes.value())
        value.validate();return value

    def reset(self):
        self._reset_view=True
        self.interrupt_generation()
        document=self.host.session.document
        owner=None if document is None else document.workspace_id
        if owner!=self._owner:
            self._owner=owner;self._loading=True
            try:
                self.auto.setChecked(True);self.initial.clear()
                self.maximum.setValue(self.store_type.default_max_half_width_m);self.nodes.setValue(81)
                self.cloud.setChecked(True);self.contours.setChecked(True);self.labels.setChecked(True)
                self.opacity.setValue(45);self.display_floor.setValue(0);self.advanced_toggle.setChecked(False)
                if self.palette is not None:self.palette.setCurrentIndex(0)
                self._controls_scroll.verticalScrollBar().setValue(0)
            finally:self._loading=False
        self.epoch+=1;self._stamp=None;self.context=None;self.field=None;self.request=None;self.store=None
        self._snapshot=None;self._native_result=None
        for c in (self.regions,self.results):c.blockSignals(True);c.clear();c.blockSignals(False)
        self.generate.setEnabled(False);self.notice.setText(f'当前项目尚无可显示的{self.label}地面场。')
        self.reset_generation_progress('尚未生成',0);self.cancel_generation_button.setEnabled(False)
        if self.palette is not None:self.palette.setEnabled(False)
        self.budget.setText('结果图按当前设置采样；不会改变上游扩散计算域或原结果。超出模型范围及未知区域不外推。')
        self.detail.setText('内测筛查；无效点保持未知，不补零。')
        self.update_summary()
        self.fig.clear();self.canvas.draw_idle()

    def reload(self, force=False):
        stamp=self.host._module_stamp(6)
        if not force and stamp==self._stamp:return
        old=self.results.currentData()
        previous_owner=self._view_owner if hasattr(self,'_view_owner') else None
        previous_limits=(self.ax.get_xlim(),self.ax.get_ylim()) if hasattr(self,'ax') and self.context else None
        previous_region=self.regions.currentData()
        old_field=self.field
        hover=getattr(self,'map_hover',None)
        readings=list(hover.records) if hover else []
        offsets=dict(hover.manual) if hover else {}
        self.reset();self._stamp=stamp
        if not self.host.session.path:return
        try:
            self.reader=M1SpatialReader(self.host.session);self.store=self.store_type(self.host.trial_runs())
            self.regions.blockSignals(True)
            for ref,name,state in self.reader.list_regions():self.regions.addItem(name,ref)
            region_index=self.regions.findData(previous_region)
            if region_index>=0:self.regions.setCurrentIndex(region_index)
            self.regions.blockSignals(False);self.select_region()
            from .latest_results import resolve_selection
            idx=self.results.findData(resolve_selection(self.store.runs,old))
            if idx>=0:self.results.setCurrentIndex(idx)
            if previous_limits and self.context and previous_owner==(self._owner,self.regions.currentData()):
                self.ax.set_xlim(previous_limits[0]);self.ax.set_ylim(previous_limits[1]);self._reset_view=False
                self.draw()
                if hover and readings and old==self.results.currentData() and old_field is not None and self.field is not None:
                    identical=all(np.array_equal(old_field[k],self.field[k],equal_nan=True) for k in ('x_m','y_m',self.values_key))
                    if identical:
                        hover.sync();hover.records=readings;hover.manual=offsets;hover.attach(self.ax);self.canvas.draw_idle()
        except (OSError,ValueError,KeyError,TypeError) as exc:self.error(exc)

    def error(self, exc):
        self.field=None;self.request=None;self.generate.setEnabled(False);self.notice.setText(str(exc))
        self.reset_generation_progress('无法生成',0,str(exc));self.cancel_generation_button.setEnabled(False)
        self.update_summary();self.draw()

    def select_region(self, *_):
        self.interrupt_generation()
        self.epoch+=1;self.context=None;self.field=None;self.request=None;self._snapshot=None;self._native_result=None
        self.results.blockSignals(True);self.results.clear()
        try:
            ref=self.regions.currentData()
            if ref is not None:
                self.context=self.reader.load(ref);self.raster=self.context.read_raster()
                from .latest_results import daily_rows,state_text
                for task,request,state in daily_rows(self.store.runs):
                    meta=request.get('metadata',{})
                    if self.accept_request(request) and (meta.get('region_id'),meta.get('region_version'))==(self.context.region_id,self.context.version):
                        self.results.addItem(meta.get('name',self.label)+' · '+request['created_at'][:19]+' · '+state_text(state),task)
        except (OSError,ValueError,KeyError,TypeError) as exc:self.error(exc)
        finally:self.results.blockSignals(False)
        self.select_result(restore=True)

    def select_result(self, *_, restore=False):
        self.interrupt_generation()
        self.epoch+=1;self.field=None;self.request=None;self._snapshot=None;self._native_result=None;self.generate.setEnabled(False)
        task=self.results.currentData()
        self.restore_palette()
        if task is None:
            self.reset_generation_progress('等待选择结果',0)
            self.detail.setText('内测筛查；请选择本区域的计算结果。')
            self.notice.setText(f'本区域暂无{self.label}计算结果；先在火灾爆炸后果页完成计算。');self.update_summary();self.draw(reset=True);return
        try:
            self.request,snap,native,_=self.store.verify(task,self.context)
            self._snapshot=snap;self._native_result=native
            if restore:
                s=self.store.selected_settings(task,self.context);self._loading=True
                try:
                    self.auto.setChecked(s.automatic);self.initial.setText('' if s.initial_half_width_m is None else str(s.initial_half_width_m))
                    self.maximum.setValue(s.max_half_width_m);self.nodes.setValue(s.nodes_per_axis)
                finally:self._loading=False
            from common.composition_source import describe_saved
            self.detail.setText(self.describe(snap,native)+describe_saved(self.request))
            self.generate.setEnabled(self.worker is None or not self.worker.isRunning())
            self.field=self.store.load(task,self.context,self.settings())
            if self.field is None:self.reset_generation_progress('尚未生成',0)
            else:self.reset_generation_progress('已读取已有场数据',100)
            self.show_state();self.update_summary();self.draw(reset=True)
        except (OSError,ValueError,KeyError,TypeError) as exc:self.error(exc)

    def describe(self,snap,native):
        return (f'原计算：{self.request["metadata"].get("name", "喷射火")}\n'
                f'模型允许距离：0＜R≤{snap.max_calculation_distance_m:g} m\n'
                f'泄漏点：({snap.source_x_m:g}, {snap.source_y_m:g}, 0) m\n'
                '喷射方向：竖直向上，无水平投影方位。\n内测筛查；源点奇点、域外点保持未知。\n仅按原计算参数生成；修改场景后需另行计算。')

    def accept_request(self, request):
        return (request.get('kind'),request.get('model'))==('m4',self.model)

    def source_point(self):
        """Return the explicit native event location used by this model."""
        inputs=self.request['inputs']
        return inputs['source_x_m'],inputs['source_y_m']

    def settings_changed(self,*_):
        if not self._loading:self.select_result()

    def display_preferences(self):
        # Share the existing project sidecar with the overview; independent
        # instances could overwrite each other's unsaved display choices.
        from .m6_view_state import ViewPreferences
        overview=self.host.results_framework.overview
        prefs=overview.preferences
        doc=self.host.session.document
        owner=doc.workspace_id if doc else None
        if prefs is None or prefs.owner!=owner:
            prefs=ViewPreferences(self.host.session);overview.preferences=prefs
        return prefs

    def palette_key(self):
        if self.context is None or self.results.currentData() is None:return None
        key=f'{self.context.region_id}:{self.context.version}:{self.results.currentData()}'
        # Keep V137 jet keys intact. Reuse the same display-only sidecar map,
        # namespace other consequence models; VCE routes retain exact task IDs.
        return key if self.model=='jet_fire' else f'{self.model}:{key}'

    def restore_palette(self):
        if self.palette is None:return
        key=self.palette_key()
        choice=self.display_preferences().jet_palettes.get(key,'red_blue') if key else 'red_blue'
        self.palette.blockSignals(True);self.palette.setCurrentIndex(self.palette.findData(choice));self.palette.blockSignals(False)
        self.palette.setEnabled(key is not None)

    def palette_changed(self,*_):
        if getattr(self,'_loading',True) or not self.palette_key():return
        prefs=self.display_preferences();prefs.jet_palettes[self.palette_key()]=self.palette.currentData()
        message=prefs.save()
        self.palette.setToolTip(f'红色代表高{self.quantity_title}；'+message)
        if message!='显示设置已保存。':self.host.session.notify(6,'display_preferences',message)
        self.draw()  # Reuse the loaded field and current viewport, never start().

    def show_state(self):
        if self.field is None:self.notice.setText('尚未生成当前设置的地面场；点击生成后调用已有模型逐点求值。');return
        b=self.field['boundary'];n=len(self.field['x_m'])*len(self.field['y_m'])
        limitation='计算域可能截断' if b['status']=='possibly_truncated' else '采样边界未命中阈值（不代表无限空间完整包络）'
        invalid=int(np.count_nonzero(~np.isfinite(self.field[self.values_key])))
        self.notice.setText(f'{self.label} · 0 m地面 · {self.display_unit} · {limitation} · 内测筛查')
        if self.clip_to_basemap:self.notice.setText(self.notice.text()+' · 图外结果仅作显示裁剪')
        if self.request and self.store:
            from .base_data_freshness import task_base_reason
            changed=task_base_reason(self.store.runs,self.results.currentData())
            if changed:self.notice.setText('历史结果｜'+changed+' '+self.notice.text())
        self.budget.setText(f'当前结果图采样 {n:,} 点，其中未知或不适用 {invalid:,} 点。显示范围设置不会改变上游扩散计算域或原结果；未知区域不外推。')

    def start(self):
        if self.worker is not None and self.worker.isRunning():return
        try:
            settings=self.settings();task=self.results.currentData()
            self.store.verify(task,self.context)
            token=(self.epoch,self.host.session.document.workspace_id,task)
            worker=FieldWorker(self.store,task,self.context,settings,self.host)
            self.worker=worker;self.host.trial_workers.append(worker);self.generate.setEnabled(False)
            self.cancel_generation_button.setEnabled(True);self.reset_generation_progress('正在准备生成',1)
            def current():
                doc=self.host.session.document
                return doc is not None and token==(self.epoch,doc.workspace_id,self.results.currentData())
            def finish(field,status,error):
                if current():
                    self.cancel_generation_button.setEnabled(False)
                    if status=='cancelled':
                        self.set_generation_progress('已取消',None,error or '用户取消了生成。')
                        self.notice.setText('已取消空间场生成；未保存未完整数据。')
                    elif status=='failed':
                        self.set_generation_progress('生成失败',None,error)
                        self.notice.setText(error);self.update_summary();self.draw()
                    else:
                        self.set_generation_progress('正在生成等值线与更新图件',92)
                        self.generation_progress.repaint();self.generation_stage.repaint()
                        self.field=field;self.show_state();self.update_summary();self.draw(reset=True);self.canvas.draw()
                        try:self.store.remember_settings(task,self.context,settings)
                        except (OSError,ValueError):
                            logging.getLogger(__name__).exception('Display selection could not be saved')
                            self.notice.setText(self.notice.text()+'；显示设置未保存，重新打开后请再次选择范围。')
                        self.set_generation_progress('生成完成',100)
            worker.progress.connect(lambda state:self.on_generation_progress(state) if current() else None)
            worker.completed.connect(finish)
            # A late worker must never populate another selection, but its end
            # releases the execution slot for a freshly validated selection.
            def released():
                if self.worker is worker:self.worker=None
                # A superseded worker may finish after the user has selected a
                # different result.  It cannot update that result, but it must
                # release the single generation slot for the current selection.
                self.generate.setEnabled(self.request is not None);self.cancel_generation_button.setEnabled(False)
            worker.finished.connect(released)
            worker.start()
        except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:self.error(exc)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0,lambda:self.draw() if self.isVisible() else None)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        # All result maps retain the same right-hand scrollable controls.
        from .map_layout import sidebar
        sidebar(self._controls_scroll)

    def draw(self, reset=False):
        owner=None if self.context is None else (self._owner,self.regions.currentData())
        if owner!=getattr(self,"_view_owner",None):self._reset_view=True;self._view_owner=owner
        if not self.isVisible():return
        reset=getattr(self,'_reset_view',True)
        limits=(self.ax.get_xlim(),self.ax.get_ylim()) if hasattr(self,'ax') and not reset else None
        self._reset_view=False
        self.fig.clear();self.ax=ax=map_axes(self.fig)
        lines=None
        if self.context is None:ax.set_axis_off();self.canvas.draw_idle();return
        frame=self.context.frame
        from matplotlib.path import Path as PlotPath
        from matplotlib.transforms import Bbox
        map_bounds=Bbox.from_extents(frame.xmin,frame.ymin,frame.xmax,frame.ymax)
        map_clip=PlotPath([(frame.xmin,frame.ymin),(frame.xmax,frame.ymin),
                          (frame.xmax,frame.ymax),(frame.xmin,frame.ymax),(frame.xmin,frame.ymin)],
                         [PlotPath.MOVETO,PlotPath.LINETO,PlotPath.LINETO,PlotPath.LINETO,PlotPath.CLOSEPOLY])
        ax.imshow(self.raster,origin='upper',extent=frame.extent,interpolation='lanczos',zorder=0)
        # Local-metre axes, with the same pixel aspect as the original M1 raster.
        metric(ax)
        if self.field is not None:
            f=self.field;values=np.ma.masked_invalid(f[self.values_key]);x,y=np.meshgrid(f['x_m'],f['y_m'])
            # clabel lays out text in display pixels: set the final viewport
            # before placing labels, rather than using the much larger map extent.
            if limits:ax.set_xlim(limits[0]);ax.set_ylim(limits[1])
            else:ax.set_xlim(frame.xmin,frame.xmax);ax.set_ylim(frame.ymin,frame.ymax)
            if self.cloud.isChecked():
                import matplotlib as mpl
                from matplotlib.colors import LogNorm
                good=values.compressed();good=good[np.isfinite(good)&(good>0)]
                if good.size:
                    minimum=max(float(good.min()),1e-12);maximum=max(float(good.max()),minimum*(1+1e-12))
                    norm=LogNorm(vmin=minimum,vmax=maximum)
                    from .jet_display import colour_map,display_colour_map,contour_envelope,JetAlphaMesh
                    base_alpha=1-self.opacity.value()/100
                    threshold=float(min(f[self.thresholds_key])) if f[self.thresholds_key] else minimum
                    choice=self.palette.currentData()
                    mesh=JetAlphaMesh(np.stack((x,y),axis=-1),array=values,shading='gouraud',
                        cmap=display_colour_map(choice,norm,threshold,base_alpha),norm=norm,zorder=2)
                    ax.add_collection(mesh,autolim=False)
                    envelope=contour_envelope(f['x_m'],f['y_m'],values,threshold)
                    if envelope is not None and self.clip_to_basemap:
                        envelope=envelope.clip_to_bbox(map_bounds)
                    if envelope is None or not len(envelope.vertices):mesh.set_visible(False)
                    else:mesh.set_clip_path(envelope,ax.transData)
                    # The original model-specific thresholds/unknown mask define
                    # the envelope; never substitute a radius or another source.
                    legend=mpl.cm.ScalarMappable(norm=norm,cmap=colour_map(choice))
                else:mesh=None
            else:mesh=None
            if mesh is not None:
                bar=map_colorbar(self.fig,legend)
                direction='红高蓝低' if self.palette.currentData()=='red_blue' else '红高浅红低'
                bar.set_label(self.colorbar_label+'；'+direction,fontproperties=self.font)
                bar.minorticks_off()
                ticks=sorted(set([float(good.min()),float(good.max())]+[
                    float(t) for t in f[self.thresholds_key] if good.min()<t<good.max()]))
                bar.set_ticks(ticks);bar.set_ticklabels([f'{t:.4g}' for t in ticks])
                ax.set_anchor('C')
            levels=sorted(t for t in f[self.thresholds_key] if values.min()<t<values.max())
            if self.contours.isChecked() and levels:
                lines=ax.contour(x,y,values,levels=levels,colors='#32d5d2',linewidths=1.4,corner_mask=False,zorder=3)
                if self.clip_to_basemap:lines.set_clip_path(map_clip,ax.transData)
                from matplotlib import patheffects
                lines.set_edgecolor('#ffffff')
                lines.set_path_effects([patheffects.Stroke(linewidth=3,foreground='#17212b'),patheffects.Normal()])
        elif reset:ax.set_xlim(frame.xmin,frame.xmax);ax.set_ylim(frame.ymin,frame.ymax)
        for w in self.context.wells:
            ax.scatter(w.x_m,w.y_m,marker='o',s=18,edgecolor='white',zorder=4)
        if self.request is not None:
            point=self.source_point()
            ax.scatter(*point,marker='*',s=110,color='#25ccec',edgecolor='black',zorder=5)
            annotation=ax.annotate(self.source_label,point,xytext=(10,10),textcoords='offset points',fontproperties=self.font,zorder=6)
            annotation.set_in_layout(False)
        self.draw_additional_layers(ax)
        if limits:ax.set_xlim(limits[0]);ax.set_ylim(limits[1])
        ax.set_xlabel('局部X（m，向东）',fontproperties=self.font);ax.set_ylabel('局部Y（m，向北）',fontproperties=self.font)
        ax.set_title(f'{self.label}地面{self.quantity_title} · 内测筛查',fontproperties=self.font,fontsize=12)
        style_matplotlib_figure(self.fig)
        # Label placement depends on the final colourbar/axis layout in pixels.
        # Do not feed annotation extents back into constrained-layout sizing.
        self.fig.draw_without_rendering()
        if lines is not None and self.labels.isChecked():
            # Automatic placement can omit small closed contours altogether.
            # Pick an actual visible vertex of each contour, never a new value.
            xmin,xmax=sorted(ax.get_xlim());ymin,ymax=sorted(ax.get_ylim())
            if self.clip_to_basemap:
                xmin=max(xmin,frame.xmin);xmax=min(xmax,frame.xmax)
                ymin=max(ymin,frame.ymin);ymax=min(ymax,frame.ymax)
            for index,(level,segments) in enumerate(zip(lines.levels,lines.allsegs)):
                visible=[s[np.isfinite(s).all(axis=1)&(s[:,0]>=xmin)&(s[:,0]<=xmax)&
                           (s[:,1]>=ymin)&(s[:,1]<=ymax)] for s in segments if len(s)>1]
                visible=[s for s in visible if len(s)>1]
                if not visible:continue
                segment=max(visible,key=len);anchor=segment[(index+1)*len(segment)//(len(lines.levels)+1)]
                for text in ax.clabel(lines,levels=[level],manual=[tuple(anchor)],inline=False,fmt=f'%g {self.display_unit}',fontsize=9):
                    text.set_in_layout(False)
                    if self.clip_to_basemap:text.set_clip_on(True);text.set_clip_path(map_clip,ax.transData)
                    text.set_color('white');text.set_path_effects([patheffects.Stroke(linewidth=2.5,foreground='#17212b'),patheffects.Normal()])
        self.canvas.draw_idle()

    def zoom(self,event):
        if event.inaxes is not getattr(self,'ax',None) or event.xdata is None:return
        k=.8 if event.step>0 else 1.25
        for val,lim,setter in ((event.xdata,self.ax.get_xlim(),self.ax.set_xlim),(event.ydata,self.ax.get_ylim(),self.ax.set_ylim)):
            setter(val+(lim[0]-val)*k,val+(lim[1]-val)*k)
        self.canvas.draw_idle()

    def draw_additional_layers(self, ax):
        """Optional result-bound overlays; never adjust native field values."""

    def fit_map(self):
        if self.context is None or not hasattr(self,'ax'):return
        f=self.context.frame
        xmin,xmax,ymin,ymax=f.xmin,f.xmax,f.ymin,f.ymax
        self.ax.set_xlim(xmin,xmax);self.ax.set_ylim(ymin,ymax)
        self._reset_view=False
        self.draw()  # Rebuild labels at the same final transform as all layers.

    def press(self,event):
        if event.inaxes is not getattr(self,'ax',None) or event.xdata is None:return
        if event.button==2:self._pan=(event.x,event.y,self.ax.get_xlim(),self.ax.get_ylim());return
        if self.field is not None:
            f=self.field;j=int(np.argmin(abs(np.array(f['x_m'])-event.xdata)));i=int(np.argmin(abs(np.array(f['y_m'])-event.ydata)))
            val=f[self.values_key][i,j];text=f'{val:.6g} {self.display_unit}' if np.isfinite(val) else '未知/不适用'
            self.position.setText(f'最近原始节点 X={f["x_m"][j]:g} m，Y={f["y_m"][i]:g} m：{text}')

    def move(self,event):
        if features.MAP_HOVER and not self._pan:
            self.canvas.setToolTip('')
            if self.field is not None and event.inaxes is getattr(self,'ax',None) and event.xdata is not None and event.ydata is not None:
                from .plot_hover import nearest_grid
                f=self.field;sample=nearest_grid(f['x_m'],f['y_m'],f[self.values_key],event.xdata,event.ydata)
                text=f'X={event.xdata:.3f} m；Y={event.ydata:.3f} m\n计算高度：0 m\n'
                if sample is None or sample[2] is None:text+='无有效结果'
                else:text+=f'网格：{sample[0]}:{sample[1]}（最近原始节点）\n{self.quantity_title}：{sample[2]:.8g} {self.display_unit}'
                selector=getattr(self,'results',None)
                if selector:text+='\n来源场景：'+selector.currentText()
                self.canvas.setToolTip(text)
        if self._pan and event.inaxes is getattr(self,'ax',None):
            x,y,xlim,ylim=self._pan;box=self.ax.bbox
            dx=(event.x-x)*(xlim[1]-xlim[0])/box.width;dy=(event.y-y)*(ylim[1]-ylim[0])/box.height
            self.ax.set_xlim(xlim[0]-dx,xlim[1]-dx);self.ax.set_ylim(ylim[0]-dy,ylim[1]-dy);self.canvas.draw_idle()

    def on_visual_theme_changed(self,_theme):self.draw()
