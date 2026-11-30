"""Explicit V1.4 M5 -> M6 adapter. Reads checked results only."""
from common import feature_flags as features
import csv,json,math
from collections import OrderedDict
from bisect import bisect_left
from pathlib import Path
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QComboBox,QPushButton,QTabWidget,QTableWidget,QTableWidgetItem,QFileDialog,QSplitter,QCheckBox,QSlider,QScrollArea,QLineEdit,QSizePolicy,QLayout,QPlainTextEdit
from PySide6.QtCore import Qt,QTimer
from matplotlib.figure import Figure
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.font_manager import FontProperties
from .risk_map import RiskMap
from .m6_gis_data import M1SpatialReader
from .population_sync import plan_basis,population_basis,target_basis
from .visual_theme import style_matplotlib_figure
from .fn_plot_style import setup_fn_axes, draw_fn_background, fn_line_style, finish_fn_plot
from modules.module5_risk.v14 import RiskRequestV14,RiskResultV14
from .latest_results import resolve_selection,state_text

def display(value):return '未知' if value is None else f'{value:.6g}'

def display_expected_fatalities(row):
    if row is not None and getattr(row, 'expected_fatalities_underflow', False):
        return '正数（低于浮点表示精度）'
    return display(row.expected_fatalities if row else None)

def result_status_lines(output,population_issues=()):
    """Describe independent result dimensions without upgrading qualifications."""
    result=output.result
    total=len(result.individual_risk);valid=sum(p.risk_a_inv is not None for p in result.individual_risk)
    populations=[p.population_in_scope for p in result.scenario_fatalities]
    complete=(result.societal_quality_status=='SCREENING_ONLY' and not population_issues
              and populations and all(value is not None for value in populations))
    unique={round(float(value),12) for value in populations if value is not None}
    population=next(iter(unique)) if len(unique)==1 else None
    population_text=(f'当前{population:g}人已完整计入' if complete and population is not None
                     else '不同事故叶人口范围不同，请查看明细' if complete
                     else '待完善：'+('；'.join(population_issues) if population_issues else '请核对人口计入明细'))
    social_text='已完成' if result.societal_quality_status=='SCREENING_ONLY' else '未完成（详见人口或后果缺项）'
    qualification='仅供筛查，未进行正式标准判定' if result.judgement_status=='NOT_JUDGED' else str(result.judgement_status)
    return (f'人口计入：{population_text}',f'社会风险计算：{social_text}',
            f'个人风险覆盖：{valid:,}个有效位置、{total-valid:,}个未知位置',f'评价资格：{qualification}')

def target_rows(request,result,values=None):
    _,ids=request.independent_grid.definition(request.targets)
    values={p.point.point_id:p.risk_a_inv for p in result.result.individual_risk} if values is None else values
    criteria=request.base.criteria;rows=[]
    for t in request.targets:
        ir=values.get(ids[t.target_id]);threshold=None
        if criteria and criteria.approval_status=='approved' and t.basis.strip():
            threshold=next((v.value_a_inv for v in criteria.ir_thresholds if (v.target_category,v.facility_status)==(t.category,t.facility_status)),None)
        status='后果未知，未判定' if ir is None else '类别/设施状态/依据待补' if threshold is None else ('筛查：未超过基准' if ir<=threshold else '筛查：超过基准')
        rows.append([t.name,t.category or '待确认',{'new':'新建','existing':'在役'}.get(t.facility_status,'待确认'),t.x_m,t.y_m,t.height_m,display(ir),display(threshold),status])
    return rows

class RiskResultsPage(QWidget):
    def __init__(self,host):
        super().__init__();self.host=host;self.request=None;self.result=None;self.context=None
        self._steady_display_cache={}
        self._checked_document_cache=OrderedDict()
        self._map_refresh_timer=QTimer(self);self._map_refresh_timer.setSingleShot(True)
        self._map_refresh_timer.setInterval(35);self._map_refresh_timer.timeout.connect(self._flush_map_refresh)
        box=QVBoxLayout(self);box.setContentsMargins(0,0,0,0);bar=QHBoxLayout();bar.addWidget(QLabel('风险结果'))
        self.records=QComboBox();bar.addWidget(self.records,1)
        for title,fn in [('刷新',self.reload),('导出当前图片',self.export_image),('导出数值与图件',self.export)]:
            if title=='导出当前图片' and not features.RESULT_IMAGE_EXPORT:continue
            b=QPushButton(title);b.clicked.connect(lambda checked=False,f=fn:self.action(f));bar.addWidget(b)
        box.addLayout(bar)
        self.summary=QLabel('请选择独立风险网格结果；旧版图表保留在“数据输出”。');self.summary.setWordWrap(True);box.addWidget(self.summary)
        self.status_summary=QLabel('');self.status_summary.setWordWrap(True);self.status_summary.setObjectName('RiskResultStatus');box.addWidget(self.status_summary)
        self.tabs=QTabWidget();box.addWidget(self.tabs,1)
        ir=QWidget();il=QVBoxLayout(ir);il.setContentsMargins(0,0,0,0);il.setSpacing(4);self.tabs.addTab(ir,'个人风险')
        split=QSplitter(Qt.Orientation.Horizontal);il.addWidget(split,1);self.ir_splitter=split
        controls=QWidget();cl=QVBoxLayout(controls);cl.setContentsMargins(4,4,4,4)
        controls.setMinimumWidth(155);cl.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.contribution=QComboBox();self.contribution.setMinimumContentsLength(10);self.contribution.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        cl.addWidget(QLabel('显示场景'));cl.addWidget(self.contribution)
        # This page owns one shared bottom operation bar.  RiskMap's reusable
        # internal row remains the default for the grid editor, but would make
        # the result page spend two rows on the same map operations.
        self.map=RiskMap(show_tool_row=False);self.map.unified_layout=True;self.map.show_grid=False
        self.layers={}
        for title,attr in [('GIS底图','show_basemap'),('风险网格','show_grid'),('个人风险云图','show_cloud'),('等值线与数值','show_contours'),('人口对象','show_population'),('敏感点/防护目标','show_targets')]:
            if not features.M5_GIS_INTEGRATION and attr in ('show_basemap','show_grid'):continue
            check=QCheckBox(title);check.setChecked(True);check.toggled.connect(lambda v,a=attr:self.layer_changed(a,v));self.layers[attr]=check;cl.addWidget(check)
        if 'show_grid' in self.layers:
            self.layers['show_grid'].blockSignals(True);self.layers['show_grid'].setChecked(False);self.layers['show_grid'].blockSignals(False)
        self.smoothing=QCheckBox('平滑显示');self.smoothing.setChecked(True)
        self.smoothing.setToolTip('云图和等值线使用同一显示插值场；计算值仍来自原始风险网格。')
        self.smoothing.toggled.connect(self.smoothing_changed);cl.addWidget(self.smoothing)
        levels_row=QHBoxLayout();levels_row.addWidget(QLabel('等值级数'))
        self.contour_count=QComboBox();self.contour_count.addItems(['3','5','7','10','自定义']);self.contour_count.setCurrentText('5')
        levels_row.addWidget(self.contour_count);cl.addLayout(levels_row)
        self.custom_levels=QLineEdit();self.custom_levels.setPlaceholderText('例如 1e-8, 1e-7, 1e-6')
        self.custom_levels.setToolTip('自定义风险阈值（次/年），逗号分隔；只绘制实际存在的交线。')
        self.custom_levels.setVisible(False);cl.addWidget(self.custom_levels)
        self.contour_note=QLabel('');self.contour_note.setWordWrap(True);self.contour_note.setVisible(False);cl.addWidget(self.contour_note)
        self.contour_count.currentTextChanged.connect(self.contours_changed)
        self.custom_levels.editingFinished.connect(self.contours_changed)
        self.estimates=QCheckBox('查看估计区域');self.estimates.setToolTip('紫色显示缺失位置及外侧半格的显示估计；原始零值不改为正值。')
        self.estimates.toggled.connect(self.estimates_changed);cl.addWidget(self.estimates)
        cl.addWidget(QLabel('云图不透明度'));self.opacity=QSlider(Qt.Orientation.Horizontal);self.opacity.setRange(0,100);self.opacity.setValue(68);cl.addWidget(self.opacity);self.opacity.valueChanged.connect(self.opacity_changed);cl.addStretch()
        # Keep every layer label readable at the default desktop window height.
        # The scroll viewport yields space to the map instead of compressing checks.
        controls_scroll=controls;self.ir_controls=controls
        split.addWidget(self.map)
        details=QWidget();dl=QVBoxLayout(details);dl.setContentsMargins(4,4,4,4)
        self.ir_details=QLabel();self.ir_details.setWordWrap(True);dl.addWidget(self.ir_details)
        self.target_summary=QLabel();self.target_summary.setWordWrap(True);dl.addWidget(self.target_summary);dl.addStretch()
        pane=QWidget();pane_layout=QVBoxLayout(pane);pane_layout.addWidget(controls);pane_layout.addWidget(details)
        scroll=details;self.ir_summary_scroll=details
        self.ir_sidebar=QScrollArea();self.ir_sidebar.setWidgetResizable(True);self.ir_sidebar.setWidget(pane)
        from .map_layout import sidebar
        sidebar(self.ir_sidebar);split.addWidget(self.ir_sidebar)
        split.setSizes([1150,280]);split.setStretchFactor(0,1);split.setStretchFactor(1,0)
        bars=QHBoxLayout();bars.setContentsMargins(0,2,0,0);bars.setSpacing(8)
        from .result_image import SavePictureButton
        self.save_ir=SavePictureButton(self,'个人风险',lambda:self.map.fig,lambda:self.context is not None,self.map.type_legend)
        bars.addWidget(self.save_ir);bars.addWidget(self.map.fit_button)
        bars.addWidget(self.map.operation_hint)
        self.point_note=QLabel('');self.point_note.setWordWrap(False);self.point_note.setMinimumWidth(0)
        self.point_note.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        bars.addWidget(self.point_note,1)
        self.ir_panel_toggles={}
        for title,widget in [('场景/图层',controls_scroll),('风险摘要',scroll)]:
            b=QCheckBox(title);b.setChecked(True);b.toggled.connect(lambda visible,w=widget:self.toggle_ir_panel(w,visible));bars.addWidget(b);self.ir_panel_toggles[title]=b
        il.addLayout(bars);self.map.cell_selected.connect(self.show_cell)
        social=QWidget();sl=QVBoxLayout(social);sl.setContentsMargins(6,4,6,4);sl.setSpacing(2);self.tabs.addTab(social,'社会风险')
        socialsplit=QSplitter(Qt.Orientation.Horizontal);sl.addWidget(socialsplit,1)
        self.social_note=QPlainTextEdit();self.social_note.setReadOnly(True)
        self.social_note.setAccessibleName('社会风险说明')
        socialsplit.addWidget(self.social_note)
        plot=QWidget();fl=QVBoxLayout(plot);fl.setContentsMargins(0,0,0,0);fl.setSpacing(0)
        self.fig=Figure(layout='constrained');self.canvas=FigureCanvasQTAgg(self.fig)
        self.fn_title=QLabel('');self.fn_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.save_fn=SavePictureButton(self,'社会风险F-N曲线',self.fn_picture,lambda:self.result is not None)
        self.save_fn.setText('保存本图');self.save_fn.setSizePolicy(QSizePolicy.Policy.Fixed,QSizePolicy.Policy.Fixed)
        self.save_fn.setStyleSheet('QPushButton#SaveCurrentPicture { min-height: 0px; padding: 2px 8px; }')
        fn_header=QHBoxLayout();fn_header.setContentsMargins(0,0,0,0);fn_header.setSpacing(6)
        fn_header.addWidget(self.fn_title,1);fn_header.addWidget(self.save_fn);fl.addLayout(fn_header)
        fl.addWidget(self.canvas,1);socialsplit.addWidget(plot);socialsplit.setSizes([210,1200]);socialsplit.setStretchFactor(1,1)
        tables=QTabWidget();tables.setMaximumHeight(150);sl.addWidget(tables)
        self.leaves=QTableWidget();tables.addTab(self.leaves,'参与场景明细')
        targets=QWidget();tl=QVBoxLayout(targets);self.targets_table=QTableWidget();tl.addWidget(self.targets_table);self.tabs.addTab(targets,'防护目标对比')
        self.raw_table=QTableWidget();tables.addTab(self.raw_table,'累计频率及风险分区')
        self.records.currentIndexChanged.connect(self.select);self.contribution.currentIndexChanged.connect(self.draw_ir)
        self.records.activated.connect(lambda:self.persist_display())
        self.font=FontProperties(family='Microsoft YaHei');self.draw_fn()
        self.canvas.mpl_connect('motion_notify_event',self.fn_hover if features.FN_HOVER else self.legacy_fn_hover)
        self.canvas.mpl_connect('figure_leave_event',lambda event:self.canvas.setToolTip(''))
        from .saved_risk_overlay_results import SavedRiskOverlayResults
        self.saved_overlay=SavedRiskOverlayResults(host,
            criteria_provider=self.overlay_criteria)
        self.tabs.addTab(self.saved_overlay,'场景风险叠加')
        self._single_result_controls=[bar.itemAt(i).widget() for i in range(bar.count())]
        self._single_result_controls += [self.summary,self.status_summary]
        self.tabs.currentChanged.connect(self.activate_saved_overlay)

    def activate_saved_overlay(self,index):
        overlay=self.tabs.widget(index) is self.saved_overlay
        for control in self._single_result_controls:
            control.setVisible(not overlay)
        if overlay:
            self.saved_overlay.activate()
        elif getattr(self, '_single_reload_pending', False):
            self.reload()

    def layer_changed(self,attr,value):
        setattr(self.map,attr,value);self._schedule_map_refresh()
    def toggle_ir_panel(self,widget,visible):
        widget.setVisible(visible)
        # Let the centre map consume the released splitter space immediately.
        # Preserve the user's geographic view; only the canvas/layout changes.
        QTimer.singleShot(0,self._resize_ir_splitter)
    def _resize_ir_splitter(self):
        available=max(1,self.ir_splitter.width())
        left=180 if self.ir_controls.isVisible() else 0
        right=220 if self.ir_summary_scroll.isVisible() else 0
        self.ir_sidebar.setVisible(bool(left or right));self.ir_splitter.setSizes([max(320,available-280),280 if left or right else 0])
        self.map._layout_map();self.map.canvas.draw_idle()
    def opacity_changed(self,value):
        self.map.opacity=value/100;self._schedule_map_refresh()
    def smoothing_changed(self,value):
        self.map.smooth_risk=bool(value);self._schedule_map_refresh()
    def estimates_changed(self,value):
        self.map.show_estimates=value;self._schedule_map_refresh()
    def contours_changed(self,*args):
        custom=self.contour_count.currentText()=='自定义';self.custom_levels.setVisible(custom)
        if getattr(self,'_restoring_display',False):return
        from .risk_display import parse_risk_levels
        try:
            levels=parse_risk_levels(self.custom_levels.text()) if custom else ()
        except ValueError as exc:
            self.contour_note.setText(str(exc));self.contour_note.setVisible(True);return
        self.contour_note.clear();self.contour_note.setVisible(False)
        self.map.custom_contours=levels
        if not custom:self.map.contour_count=int(self.contour_count.currentText())
        self._schedule_map_refresh()

    def _schedule_map_refresh(self):
        """Collapse slider/toggle bursts into one UI-thread Matplotlib draw."""
        self._map_refresh_timer.start()

    def _flush_map_refresh(self):
        if (self.result is not None or self.map.context is not None) and self.map.isVisible():self.map.draw()
        self.persist_display()
    def persist_display(self):
        if not features.NEW_LAYER_PERSISTENCE and not self.request:return
        if getattr(self,'_restoring_display',False) or not self.host.session.path or not hasattr(self.host,'risk_page'):return
        editor=self.host.risk_page
        if editor.data is None:
            from .risk_workspace import load_editor
            editor.data=load_editor(self.host.session)
        editor.data['result_display']=dict(layers={k:v.isChecked() for k,v in self.layers.items()},opacity=self.opacity.value(),smoothing=self.smoothing.isChecked(),selected_task=self.records.currentData(),
            contour_count=self.contour_count.currentText(),custom_levels=self.custom_levels.text(),show_estimates=self.estimates.isChecked())
        editor.mark_dirty()
    def legacy_fn_hover(self,event):
        self.canvas.setToolTip('')
        if not self.result or event.xdata is None or event.ydata is None or event.xdata < 1:
            return
        # A branch contributes through its severity endpoint. Between saved
        # thresholds, the right-hand threshold gives the displayed frequency.
        points = self.result.result.fn_curve
        index = bisect_left(points, event.xdata, key=lambda point: point.n_threshold)
        if index < len(points):
            row = points[index]
            self.canvas.setToolTip(f'N={math.ceil(event.xdata)} 人；F(N)={row.exceedance_frequency_a_inv:.8g} 次/年')

    def fn_hover(self,event):
        if not features.FN_HOVER:return None
        self.canvas.setToolTip('')
        if not self.result or event.xdata is None or event.ydata is None:return
        points=self.result.result.fn_curve
        if not points or not min(p.n_threshold for p in points)<=event.xdata<=max(p.n_threshold for p in points):return
        row=min(points,key=lambda p:abs(math.log(p.n_threshold)-math.log(event.xdata)))
        self.canvas.setToolTip(f'N={row.n_threshold:g} 人；F(N)={row.exceedance_frequency_a_inv:.8g} 次/年（最近曲线采样点）')
    def action(self,fn):
        try:fn()
        except Exception as e:self.summary.setText(str(e));self.host.session.notify(6,'risk_display_error',str(e))
    def reset(self):
        self.saved_overlay.reset()
        self.records.blockSignals(True);self.records.clear();self.records.blockSignals(False);self.clear()
        self._checked_document_cache.clear();self._steady_display_cache.clear()
    def clear(self):
        self.request=None;self.result=None;self.context=None;self.population_issues=[];self.coverage={'scenarios':[],'points':[]};self.contribution.clear();self.map.set_data(None,None)
        for t in (self.leaves,self.targets_table,self.raw_table):t.setRowCount(0)
        self.summary.setText('请选择独立风险网格结果；旧版结果保留在“数据输出”。');self.social_note.clear();self.point_note.clear();self.draw_fn()
        self.status_summary.clear()
        self.ir_details.clear();self.target_summary.clear()
    def risk_result_choices(self):
        """Same latest-task selection for ordinary results and overlay backdrop."""
        if not self.host.session.path:return [],None
        from .risk_workspace import load_editor
        from .saved_risk_overlay import overlay_catalogue
        saved=(self.host.risk_page.data or load_editor(self.host.session)).get('result_display',{}).get('selected_task')
        runs=self.host.trial_runs()
        rows=[row for row in overlay_catalogue(runs) if row[1].get('model')=='risk_v14']
        selected=resolve_selection(runs,self.records.currentData() or saved,rows)
        preferred=getattr(self.host,'_m5_preferred_task',None)
        ids={t for t,_,_ in rows}
        if preferred in ids:selected=preferred
        if selected not in ids:selected=rows[0][0] if rows else None
        return rows,selected

    def overlay_criteria(self):
        """Read the ordinary page's saved criteria even on direct M5 -> M6 entry.

        Do not load/plot a large single-result numerical field just to obtain its
        criteria. Missing/failed current results never fall back to old tasks.
        """
        self.saved_overlay.criteria_note=''
        if self.request is not None and not getattr(self,'_single_reload_pending',False):
            return self.request.base.criteria
        try:
            _,task=self.risk_result_choices()
            if task is None:return None
            runs=self.host.trial_runs();request,state=runs.read(task)
            if state.get('status') not in ('succeeded','partial'):
                self.saved_overlay.criteria_note='普通社会风险页当前任务不可用：'+state_text(state)
                return None
            base=request['inputs']['base']
            if base['project_id']!=runs.owner:
                raise ValueError('判据来源结果与当前项目不一致。')
            from modules.module5_risk.phase2_contracts import CriteriaV13
            from .risk_result_label import risk_result_label
            self.saved_overlay.criteria_note='对照判据所属结果：'+risk_result_label(request,state)
            return CriteriaV13.model_validate(base['criteria']) if base.get('criteria') is not None else None
        except (ValueError,OSError,KeyError,TypeError) as exc:
            self.saved_overlay.criteria_note='普通社会风险页保存判据未能读取：'+str(exc)
            return None

    def reload(self):
        if self.tabs.currentWidget() is self.saved_overlay:
            self._single_reload_pending = True
            self.saved_overlay.reload()
            return
        self._single_reload_pending = False
        rows,old=self.risk_result_choices()
        self.records.blockSignals(True);self.records.clear()
        for task,r,s in rows:
            from .risk_result_label import risk_result_label
            self.records.addItem(risk_result_label(r,s),task)
            self.records.setItemData(self.records.count()-1,state_text(s),Qt.ItemDataRole.ToolTipRole)
        preferred=getattr(self.host,'_m5_preferred_task',None)
        if preferred and self.records.findData(preferred)>=0:
            old=preferred;self.host._m5_preferred_task=None
        i=self.records.findData(old);self.records.setCurrentIndex(max(0,i));self.records.blockSignals(False);self.action(self.select)
    def select(self):
        task=self.records.currentData();self.clear()
        if not task:return
        runs=self.host.trial_runs();r,s=runs.read(task)
        if s['status'] not in ('succeeded','partial'):
            self.summary.setText(state_text(s)+'；不会用旧成功结果替代。');return
        result_path=runs.root/task/'result.json'
        cache_key=(runs.owner,task,runs._file_stamp(result_path),runs._file_stamp(runs.root/task/'request.json'))
        checked=self._checked_document_cache.get(cache_key)
        if checked is None:
            q=RiskRequestV14.model_validate(r['inputs'])
            output=RiskResultV14.model_validate_json(result_path.read_text(encoding='utf-8'))
            checked=(q,output);self._checked_document_cache[cache_key]=checked
            self._checked_document_cache.move_to_end(cache_key)
            while len(self._checked_document_cache)>2:self._checked_document_cache.popitem(last=False)
        else:
            self._checked_document_cache.move_to_end(cache_key);q,output=checked
        if output.input_sha256!=q.sha256() or output.grid!=q.independent_grid or output.result.project_id!=runs.owner:raise ValueError('风险结果与项目/输入/独立网格不匹配，未叠加。')
        self.request=q;self.result=output;self.wind_rose_metadata=r.get('metadata',{}) if r.get('metadata',{}).get('wind_rose_contract') else {};reader=M1SpatialReader(self.host.session)
        from modules.module5_risk.coverage_diagnostics import coverage_report
        self.coverage=coverage_report(q)
        if q.population_policy:
            from modules.module5_risk.social_population import population_account
            self.population_issues=population_account(q.independent_grid,q.population_plan,q.population_atoms,q.targets)[2]['issues']
        elif q.population_plan is not None:
            from modules.module5_risk.object_population import evaluate_plan
            self.population_issues=evaluate_plan(q.independent_grid,q.population_plan)[1]['issues']
        elif not q.base.population:self.population_issues=['尚未提供完整人口数据']
        from .risk_workspace import load_editor
        prefs=(self.host.risk_page.data or load_editor(self.host.session)).get('result_display',{})
        self._restoring_display=True
        for key,check in self.layers.items():check.setChecked(prefs.get('layers',{}).get(key,key!='show_grid'))
        self.smoothing.setChecked(prefs.get('smoothing',True))
        self.map.smooth_risk=self.smoothing.isChecked()
        self.contour_count.setCurrentText(str(prefs.get('contour_count','5')))
        self.custom_levels.setText(prefs.get('custom_levels',''))
        self.estimates.setChecked(prefs.get('show_estimates',False));self.map.show_estimates=self.estimates.isChecked()
        self.opacity.setValue(prefs.get('opacity',68));self._restoring_display=False
        # Apply restored preferences without dirtying the project.
        from .risk_display import parse_risk_levels
        try:self.map.custom_contours=parse_risk_levels(self.custom_levels.text()) if self.contour_count.currentText()=='自定义' else ()
        except ValueError:self.map.custom_contours=();self.contour_count.blockSignals(True);self.contour_count.setCurrentText('5');self.contour_count.blockSignals(False)
        if self.contour_count.currentText()!='自定义':self.map.contour_count=int(self.contour_count.currentText())
        self.custom_levels.setVisible(self.contour_count.currentText()=='自定义');self.contour_note.clear();self.contour_note.hide()
        for ref,name,state in reader.list_regions():
            context=reader.load(ref)
            if (context.region_id,context.version)==(output.grid.region_id,output.grid.region_version):self.context=context;break
        if self.context is None:self.summary.setText('结果区域版本底图缺失；仅显示原始风险坐标，不叠加其他区域地图。')
        self.status_summary.setText(' ｜ '.join(result_status_lines(output,self.population_issues)))
        if self.wind_rose_metadata:
            self.status_summary.setText(self.status_summary.text()+f' ｜ 风玫瑰气象组合 {self.wind_rose_metadata["active_weather_count"]} 条')
        if q.height_alignment:
            self.status_summary.setText(self.status_summary.text()+f' ｜ 实际评价高度：{q.independent_grid.height_m:g} m；扩散浓度已对齐')
            self.status_summary.setToolTip(json.dumps(q.height_alignment,ensure_ascii=False,indent=2))
        self.contribution.blockSignals(True);self.contribution.addItem('所选场景合计',None)
        for scenario in q.base.scenarios:self.contribution.addItem(q.selection_basis.get(scenario.scenario_id,{}).get('name',scenario.scenario_id),scenario.scenario_id)
        self.contribution.blockSignals(False);self.draw_ir();self.draw_fn()
        self.fill(self.targets_table,['目标名称','类别','设施状态','X（m）','Y（m）','高度（m）','目标位置IR（次/年）','基准（次/年）','筛查对比'],target_rows(q,output))
        rows=target_rows(q,output)
        self.target_summary.setText('防护目标（详见对比页）\n'+'\n'.join(f'{v[0]}：{v[6]} 次/年\n{v[1]} · {v[2]}\n基准 {v[7]} 次/年 · {v[8]}' for v in rows) if rows else '尚无防护目标分类资料；不能推断适用限值。')
        leaves=output.result.scenario_fatalities
        unknown={c.scenario_id for c in output.result.contributions if c.individual_risk_a_inv is None}
        fatalities={v.scenario_id:v for v in leaves}
        details=[]
        for scene in q.base.scenarios:
            sid=scene.scenario_id
            record=q.selection_basis.get(sid,{})
            v=fatalities.get(sid)
            status='个人风险部分覆盖' if sid in unknown else '个人风险完整'
            status+='；社会风险待完善' if v is None or v.expected_fatalities is None else '；社会风险完成'
            details.append([record.get('name',sid),record.get('task',scene.result_dataset_id),
                display(scene.annual_frequency),display_expected_fatalities(v),
                display(v.fn_integer_fatalities if v else None),status])
        self.fill(self.leaves,['场景名称','后果来源','联合频率（次/年）','期望死亡人数 Ni','用于F–N的人数','完成状态'],details)
        comparison=output.result.screening_comparison;regions={p.n:p.region for p in comparison.points} if comparison else {}
        labels={'acceptable':'可接受（筛查）','unacceptable':'不可接受（筛查）','tolerable_subject_to_controls':'ALARP（筛查）'}
        self.fill(self.raw_table,['N（人）','累计频率（次/年）','风险分区'],[[v.n_threshold,display(v.exceedance_frequency_a_inv),labels.get(regions.get(v.n_threshold),'未判定/判据域外')] for v in output.result.fn_curve])
        from PySide6.QtGui import QColor
        colors={'acceptable':'#0f766e','unacceptable':'#dc2626','tolerable_subject_to_controls':'#a16207'}
        for i,v in enumerate(output.result.fn_curve):
            if regions.get(v.n_threshold) in colors:self.raw_table.item(i,2).setForeground(QColor(colors[regions[v.n_threshold]]))
    def fill(self,table,headers,rows):
        from PySide6.QtCore import Qt
        table.setColumnCount(len(headers));table.setHorizontalHeaderLabels(headers);table.setRowCount(len(rows))
        for i,row in enumerate(rows):
            for j,v in enumerate(row):
                w=QTableWidgetItem(str(v));w.setFlags(w.flags() & ~Qt.ItemFlag.ItemIsEditable);table.setItem(i,j,w)
        table.resizeColumnsToContents();table.horizontalHeader().setStretchLastSection(True)
    def draw_ir(self):
        if not self.result:return
        sid=self.contribution.currentData();r=self.result.result
        self.values={p.point.point_id:p.risk_a_inv for p in r.individual_risk} if sid is None else {c.risk_point_id:c.individual_risk_a_inv for c in r.contributions if c.scenario_id==sid}
        if features.MAP_HOVER:
            self.map.hover_rows={};self.map.hover_height=self.result.grid.height_m
            rows=self.map.hover_rows
            for c in r.contributions:
                if sid is not None and c.scenario_id!=sid:continue
                line=f'场景：{c.scenario_id}'
                if c.death_probability is not None:line+=f'；死亡概率：{c.death_probability:.8g}'
                rows.setdefault(c.risk_point_id,[]).append(line)
            kinds={d.result_dataset_id:d.consequence_type for d in self.request.base.datasets}
            for point in self.coverage['points']:
                if sid is not None and point['scenario_id']!=sid:continue
                value=point.get('value')
                if value is None:continue
                label={'toxic_dispersion':'H₂S浓度','vce':'超压','jet_fire':'热辐射','fireball':'热辐射'}.get(kinds.get(point['dataset_id']))
                if label:rows.setdefault(point['point_id'],[]).append(f'{label}：{value:.8g} {point["unit"]}；来源：{point["source_task"]}')
        field=None;display_reason='';cache_key=None
        if self.map.smooth_risk:
            try:
                runs=self.host.trial_runs()
                selected=(sid,) if sid is not None else tuple(s.scenario_id for s in self.request.base.scenarios)
                cache_key=(runs.owner,self.request.sha256(),selected,
                           max(1,self.map.canvas.width()),max(1,self.map.canvas.height()))
                field=self._steady_display_cache.get(cache_key)
                if field is None:
                    from services.steady_risk_display import dense_steady_h2s_risk_field
                    sources={task:runs.request(task)['inputs'] for task in self.request.source_tasks}
                    field,display_reason=dense_steady_h2s_risk_field(
                        self.request,sources,selected,(self.map.canvas.width(),self.map.canvas.height()))
                    if field is not None:
                        self._steady_display_cache[cache_key]=field
                        while len(self._steady_display_cache)>4:
                            self._steady_display_cache.pop(next(iter(self._steady_display_cache)))
            except (KeyError,OSError,ValueError) as exc:
                display_reason=f'加密显示未采用：{exc}'
        self.map.set_display_field(field,cache_key if field is not None else None,display_reason)
        self.map.result_title=self.selection_title() if sid is None else '场景贡献｜'+self.contribution.currentText()
        self.map.set_data(self.context,self.result.grid,self.values,self.result.targets)
        points={p.point.point_id:p.point for p in r.individual_risk};valid=[(v,points[k]) for k,v in self.values.items() if v is not None and k.startswith('cell:')]
        peak=max(valid,key=lambda x:x[0]) if valid else None
        maxtext=f'有效单元最大IR {peak[0]:.6g} 次/年，位置（{peak[1].global_x_m:g}, {peak[1].global_y_m:g}）m' if peak else '没有有效单元风险值'
        social=r.screening_comparison
        missing_effect=any(p.risk_a_inv is None for p in r.individual_risk)
        incomplete=('人口资料待完善' if self.population_issues else '人口/目标资料待核对') if not missing_effect else ('后果未知；人口亦待完善' if self.population_issues else '存在未知后果')
        if r.societal_quality_status=='SCREENING_ONLY':incomplete='场景死亡人数已汇总，尚未进行标准判定'
        socialtext={'acceptable':'判据域内未超过下边界','unacceptable':'判据域内超过上边界','tolerable_subject_to_controls':'判据域内存在ALARP区间'}.get(social.worst_in_domain,'需核对') if social else '社会风险未比较：'+incomplete
        self.summary.setText(f'个人风险：{maxtext}。社会风险：{socialtext}。所选{len(self.request.base.scenarios)}个事故叶，不代表完整场景集；仅筛查，非正式合规结论。'+(' 底图版本缺失。' if not self.context else ''))
        from .risk_sources import source_notice
        changed=source_notice(self.host.trial_runs(),self.request.source_tasks)
        from .latest_results import risk_input_notice
        changed='；'.join(filter(None,(changed,risk_input_notice(self.request,self.host.risk_page,wind_rose=bool(getattr(self,"wind_rose_metadata",{}))))))
        editor=self.host.risk_page
        if editor.key==f'{self.result.grid.region_id}:{self.result.grid.region_version}':
            if editor.config and editor.config!=self.result.grid:changed+=' 风险网格已更新，历史结果需重新计算。'
            elif plan_basis(editor.population_plan)!=plan_basis(self.request.population_plan):changed+=' 人口分配已更新，社会风险需重新计算；当前显示历史输入结果。'
        if changed:self.summary.setText('历史风险结果：'+changed+'\n'+self.summary.text())
        if self.request.population_plan is not None and self.context:
            from modules.module5_risk.object_population import snapshot_objects
            if tuple(map(population_basis,snapshot_objects(self.context)))!=tuple(map(population_basis,self.request.population_plan.objects)):
                changed+=' 基础人口资料已更新，社会风险需重新分配并计算。';self.summary.setText(changed+'\n'+self.summary.text())
        if self.request.population_policy and self.context:
            from .risk_target_population import sync_targets
            if list(map(target_basis,sync_targets(self.context,self.request.targets)))!=list(map(target_basis,self.request.targets)):
                changed+=' 敏感目标人口或坐标已更新，社会风险需重新计算；历史值不改写。'
                self.summary.setText(changed+'\n'+self.summary.text())
        n=len(self.values);known=sum(v is not None for v in self.values.values())
        coverage_text=f'总评价位置{n} · 有效{known} · 未知{n-known}'
        unknown_ids={pid for pid,value in self.values.items() if value is None}
        if unknown_ids:
            from collections import Counter
            causes=Counter(
                row['reason_cn'] for row in self.coverage['points']
                if row['point_id'] in unknown_ids and row['reason']!='valid'
                and (sid is None or row['scenario_id']==sid)
            )
            if causes:
                coverage_text+='\n未知原因（按事故叶贡献计）：'+'；'.join(
                    f'{reason} {count}处' for reason,count in causes.items())
        field=self.map.display_field
        trace=field.trace if field is not None and field.trace else None
        if trace and trace.get('method')=='m3_snapshot_dense_h2s_ir_v1':
            display_note=(f'平滑显示：保存的稳态H₂S快照在 {trace["sample_width"]}×{trace["sample_height"]:,}'
                          f'（{trace["sample_count"]:,}点）显示网格直接求值，评价高度 {trace["evaluation_height_m"]:g} m；'
                          f'生成 {trace["elapsed_s"]:.3f} s。仅用于图件，正式统计仍基于原始风险网格。')
        else:
            display_note=('平滑显示：通用显示插值/外推，不参与计算或判定；有效零值不着色。估计范围可单独查看。'
                          +(f' {self.map.display_reason}' if self.map.display_reason else ''))
        self.ir_details.setText(maxtext+'\n'+coverage_text+'\n'+('当前显示：所选场景合计' if sid is None else '单场景：'+sid)+
                                '\n仅筛查，非正式合规结论。'+display_note+
                                '\n色标最低显示量级仅用于显示，不是安全界限（详见地图悬停说明）。')
        self.ir_details.setToolTip('\n'.join(v['message'] for v in self.coverage['scenarios'] if sid is None or v['scenario_id']==sid))
        rows=target_rows(self.request,self.result,self.values)
        self.fill(self.targets_table,['目标名称','类别','设施状态','X（m）','Y（m）','高度（m）','目标位置IR（次/年）','基准（次/年）','筛查对比'],rows)
        self.target_summary.setText('当前显示场景的防护目标\n'+'\n'.join(f'{v[0]}：{v[6]} 次/年\n{v[1]} · {v[2]}\n基准 {v[7]} 次/年 · {v[8]}' for v in rows) if rows else '尚无防护目标分类资料；不能推断适用限值。')
        self.summary.setToolTip(self.summary.text())
        self.summary.setText((changed+' · ' if changed else '')+self.selection_title()+f' · {socialtext} · 仅筛查')
    def show_cell(self,pid):
        if not self.result:return
        v=self.values.get(pid);unknown=[c for c in self.result.result.contributions if c.risk_point_id==pid and c.individual_risk_a_inv is None]
        details=[p for p in self.coverage['points'] if p['point_id']==pid and p['reason']!='valid']
        text=f'{pid}：{display(v)} 次/年。'+('；'.join(f'{p["scenario_id"]}：{p["reason_cn"]}；来源{p["source_task"]}' for p in details))
        self.point_note.setText(text);self.point_note.setToolTip(text)
    def selection_title(self):
        return f'所选场景汇总｜共{len(self.request.base.scenarios)}个场景'

    def fn_picture(self):
        """Keep the chart title in exports; the on-screen title shares the save row."""
        from copy import deepcopy
        figure=deepcopy(self.fig)
        if self.request and figure.axes:
            figure.axes[0].set_title(self.selection_title(),fontproperties=self.font)
        return figure

    def draw_fn(self,figure=None,light=False):
        fig=figure or self.fig;fig.clear();ax=fig.add_subplot();font=getattr(self,'font',FontProperties(family='Microsoft YaHei'))
        setup_fn_axes(ax,font)
        xmax=1000
        if figure is None:
            self.fn_title.setText(self.selection_title() if self.request else '')
            self.canvas.setToolTip('')
        if self.request:
            if figure is not None:ax.set_title(self.selection_title(),fontproperties=font)
            criteria=self.request.base.criteria
            draw_fn_background(ax,criteria,[p.exceedance_frequency_a_inv for p in self.result.result.fn_curve if p.exceedance_frequency_a_inv>0])
            fn=self.result.result.fn_curve
            if fn:
                # F=0 remains zero in files/tables. Log drawing masks only those ordinates.
                import numpy as np
                x=[p.n_threshold for p in fn];y=np.ma.masked_less_equal([p.exceedance_frequency_a_inv for p in fn],0)
                if y.count():
                    many=len(self.result.result.scenario_fatalities)>1
                    positive=[p for p in fn if p.exceedance_frequency_a_inv>0]
                    xmax=max(xmax, positive[-1].n_threshold*1.1)
                    line_style=fn_line_style(many);colour=line_style['color']
                    if len(positive)>1:
                        ax.step([p.n_threshold for p in positive],[p.exceedance_frequency_a_inv for p in positive],where='pre',**line_style,label='所选场景叠加' if many else '单场景')
                    points=[p for p in positive if p.n_threshold==1 or p.n_threshold in {v.fn_integer_fatalities for v in self.result.result.scenario_fatalities}]
                    ax.plot([p.n_threshold for p in points],[p.exceedance_frequency_a_inv for p in points],'o',color=colour,markersize=6,label=('所选场景叠加' if many else '单场景') if len(positive)==1 else None)
                    if len(positive)==1:
                        point=positive[0]
                        ax.annotate(f'N={point.n_threshold}\nF={point.exceedance_frequency_a_inv:.6g} 次/年',(point.n_threshold,point.exceedance_frequency_a_inv),
                            xytext=(12,10),textcoords='offset points',color=colour,fontproperties=font,
                            bbox=dict(boxstyle='round,pad=.25',facecolor='white',edgecolor=colour,alpha=.92),
                            arrowprops=dict(arrowstyle='-',color=colour,alpha=.8))
                    if many:
                        branch_label='单场景（见明细）'
                        for leaf in self.result.result.scenario_fatalities:
                            if leaf.fn_integer_fatalities and leaf.annual_frequency>0:
                                xx=[n for n in x if n<=leaf.fn_integer_fatalities]
                                ax.step(xx,[leaf.annual_frequency]*len(xx),where='pre',color='#2563eb',linestyle='--',alpha=.65,label=branch_label)
                                branch_label='_nolegend_'
                else:ax.text(.5,.5,'实际累计频率均为零；不在对数轴伪造尾部',ha='center',transform=ax.transAxes,fontproperties=font)
            text='\n'.join(result_status_lines(self.result,self.population_issues))+'\n'
            for leaf in self.result.result.scenario_fatalities:
                text+=f'事故叶 {leaf.scenario_id}：计入人口 {display(leaf.population_in_scope)} 人；期望死亡人数 {display_expected_fatalities(leaf)} 人；工程取整 {display(leaf.fn_integer_fatalities)} 人；联合频率 {display(leaf.annual_frequency)} 次/年。\n'
            text+=('整事故先求期望死亡人数、再向上取整一次；F=0保留在表中，不改成正数。仅在批准N=1～1000域内比较。' if fn else '社会风险未形成，不显示可接受结论。')
            if not fn:
                missing=sum(p.risk_a_inv is None for p in self.result.result.individual_risk)
                text+=f' 后果覆盖：未知{missing}处。'
                if self.population_issues:text+=' 风险网格与人口：'+'；'.join(self.population_issues)+'。'
            if not self.request.population_policy and any(t.population_inclusion!='included_no_repeat' for t in self.request.targets):text+=' 历史版本未计入独立目标人口，请用新版核对后重算模块5。'
            if self.request.population_policy:
                from modules.module5_risk.social_population import population_account
                audit=population_account(self.request.independent_grid,self.request.population_plan,self.request.population_atoms,self.request.targets)[2]
                text+=f'\n区域已应用人口 {audit["area_counted"]:g}人；独立点人口 {audit["point_counted"]:g}人。'
                for row in audit['targets']:
                    text+=f'\n{row["name"]}：'+(row['reason'] or f'独立增加 {row["counted"]:g}人'+('（已包含于指定人口对象，不重复）' if row['mode']=='included_no_repeat' else ''))
                occupied=[i.message for i in self.result.result.issues if i.code=='population_effect_missing']
                if occupied:text+='\n有人口位置后果缺失：'+'；'.join(occupied[:8])+('（其余见导出明细）' if len(occupied)>8 else '')
            if self.result.result.screening_comparison and self.result.result.screening_comparison.out_of_domain_scenario_ids:text+=' 存在判据域外事故，不作域外判定。'
            comparison=self.result.result.screening_comparison
            if comparison:
                label={'acceptable':'判据域内可接受（筛查）','unacceptable':'判据域内不可接受（筛查）','tolerable_subject_to_controls':'判据域内ALARP（筛查）'}[comparison.worst_in_domain]
                text=label+'\n'+text
            self.social_note.setPlainText(text)
        finish_fn_plot(fig,ax,font,light=light,xmax=xmax)
        if figure is None:self.canvas.draw_idle()
    def export_image(self):
        features.require_enabled('RESULT_IMAGE_EXPORT')
        if not self.result:raise ValueError('请先选择风险结果。')
        from PySide6.QtWidgets import QInputDialog
        from .result_image import image_filename
        if self.tabs.currentIndex() not in (0,1):raise ValueError('请先切换到个人风险地图或社会风险F–N曲线。')
        dpi,ok=QInputDialog.getItem(self,'图片分辨率','dpi',['150','300','600'],1,False)
        if not ok:return
        kind='个人风险' if self.tabs.currentIndex()==0 else '社会风险FN'
        project=self.host.session.document.name
        scene=self.records.currentText()+' / '+(self.contribution.currentText() if kind=='个人风险' else '所选事件汇总')
        path,selected_format=QFileDialog.getSaveFileName(self,'导出当前结果图',image_filename(project,scene,kind),'PNG图片 (*.png);;JPG图片 (*.jpg)')
        if path:self.export_image_to(Path(path).with_suffix('.jpg' if 'JPG' in selected_format else '.png'),int(dpi),kind,project,scene)

    def export_image_to(self,path,dpi=300,kind='个人风险',project=None,scene=None):
        features.require_enabled('RESULT_IMAGE_EXPORT')
        from .result_image import export_figure
        project=project or self.host.session.document.name
        scene=scene or self.records.currentText()+' / '+self.contribution.currentText()
        source=''
        if kind=='个人风险' and self.map.show_basemap and self.context and self.context.map_path:
            source=getattr(self.context,'map_source','') or f'M1区域 {self.context.name} / {self.context.map_path.name}（原记录未注明供应方）'
        result=export_figure(self.map.fig if kind=='个人风险' else self.fn_picture(),path,dpi=dpi,project=project,scene=scene,result_type=kind,map_source=source)
        self.summary.setText('图片已导出：'+str(result))
        return result

    def export(self):
        if not self.result:raise ValueError('请先选择风险结果。')
        folder=QFileDialog.getExistingDirectory(self,'选择导出目录')
        if not folder:return
        self.export_to(Path(folder))
    def export_to(self,folder):
        folder=Path(folder);folder.mkdir(parents=True,exist_ok=True);task=self.records.currentData() or self.result.result.calculation_run_id
        # Detached figures: exporting never changes the current theme/view.
        from copy import deepcopy
        fig=deepcopy(self.map.fig);style_matplotlib_figure(fig,'light');fig.savefig(folder/(task+'_个人风险.png'),dpi=160,facecolor='white')
        fn=Figure(figsize=(8,5),layout='constrained');self.draw_fn(fn,True);fn.savefig(folder/(task+'_社会风险.png'),dpi=160,facecolor='white')
        with (folder/(task+'_风险数值.json')).open('w',encoding='utf-8') as f:json.dump(dict(request=self.request.model_dump(mode='json'),result=self.result.model_dump(mode='json')),f,ensure_ascii=False,indent=2,allow_nan=False)
        if self.request.population_policy:
            from modules.module5_risk.social_population import population_account
            audit=population_account(self.request.independent_grid,self.request.population_plan,self.request.population_atoms,self.request.targets)[2]
            (folder/(task+'_人口计入核对.json')).write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf-8')
        field=self.map.display_field
        metadata=dict(smoothing=self.map.smooth_risk,method=self.map.display_method,
                      contour_levels=self.map.drawn_levels,colour_limits=getattr(self.map,'colour_limits',None),
                      meaning='仅显示加密求值或插值；统计和数值文件基于原始风险网格',
                      extent='严格限定评价矩形与底图覆盖交集；不向页面背景外绘制',
                      trace=field.trace if field is not None else None)
        (folder/(task+'_显示说明.json')).write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf-8')
        if field is not None:
            import numpy as np
            np.savez_compressed(folder/(task+'_仅显示场与掩膜.npz'),x=field.x,y=field.y,
                values=field.values.filled(np.nan),unknown_mask=np.ma.getmaskarray(field.values),
                estimated=field.estimated,original_valid=field.original_valid,original_zero=field.original_zero)
        with (folder/(task+'_事故叶.csv')).open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.writer(f);w.writerow(['事故叶','频率_次每年','连续期望死亡人数','整场景向上取整人数','期望死亡人数数值状态'])
            for v in self.result.result.scenario_fatalities:
                state = ('正数（低于浮点表示精度）' if getattr(v, 'expected_fatalities_underflow', False)
                         else '未知' if v.expected_fatalities is None else '可表示')
                w.writerow([v.scenario_id,v.annual_frequency,v.expected_fatalities,v.fn_integer_fatalities,state])
        from modules.module5_risk.coverage_diagnostics import coverage_report
        report=coverage_report(self.request)
        (folder/(task+'_后果覆盖说明.json')).write_text(json.dumps(report['scenarios'],ensure_ascii=False,indent=2),encoding='utf-8')
        if report['points']:
            fields=list(dict.fromkeys(k for row in report['points'] for k in row))
            with (folder/(task+'_后果覆盖明细.csv')).open('w',encoding='utf-8-sig',newline='') as f:
                writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader();writer.writerows(report['points'])
        with (folder/(task+'_累计频率.csv')).open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.writer(f);writer.writerow(['死亡人数阈值N','累计频率_次每年','风险分区_仅筛查'])
            comparison=self.result.result.screening_comparison;regions={p.n:p.region for p in comparison.points} if comparison else {}
            labels={'acceptable':'可接受','unacceptable':'不可接受','tolerable_subject_to_controls':'ALARP'}
            for p in self.result.result.fn_curve:writer.writerow([p.n_threshold,p.exceedance_frequency_a_inv,labels.get(regions.get(p.n_threshold),'未判定/判据域外')])
        self.summary.setText('风险图件及原始数值已导出；图件为浅色打印背景，JSON包含来源、单位、未知值及全部累计频率。')
    def on_visual_theme_changed(self,theme):style_matplotlib_figure(self.fig,theme);self.canvas.draw_idle()
