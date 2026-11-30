"""Internal-trial editor presentation; engineering inputs, explicit budgets."""
import math
from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (QWidget,QFormLayout,QLineEdit,QVBoxLayout,QPushButton,
    QTableWidget,QTableWidgetItem,QLabel,QComboBox,QGroupBox,QScrollArea,QHeaderView)
from .scenario_engineering_page import DEGADIS_SOURCE_HELP, FRIENDLY_LABELS, EngineeringScenarioPage
from .model_advice_panel import ModelAdviceMixin
from .composition_selection import CompositionSelectionMixin
from .scenario_page import ScenarioFieldError
from .trial_workspace import TrialScenarioWorkspace,model_coordinates
from .scenario_workspace import TRANSIENT,DEGADIS,dumps,loads

BUDGET_LABELS={
 'max_grid_points':'最多网格点','max_output_times':'最多输出时刻','max_evaluation_heights':'最多评价高度',
 'max_output_frames':'最多输出帧','max_components':'最多组分','max_concentration_units':'最多浓度单位',
 'max_fixed_receptors':'最多监测点','max_numeric_matrices_per_frame':'每帧最多数值矩阵',
 'max_state_masks_per_frame':'每帧最多状态层','max_full_retention_matrix_count':'最多保留矩阵',
 'max_long_table_records':'最多长表记录','max_streaming_working_set_bytes':'流式内存上限（字节）',
 'max_full_retention_bytes':'完整保存内存上限（字节）','max_receptor_records':'最多监测点记录',
 'max_estimated_output_bytes':'预计输出上限（字节）','max_selected_output_files':'最多输出文件'}

# Accepted V0.1 resource budget used by the existing transient implementation.
# These are UI test defaults, not engineering physics assumptions.
DEFAULT_RESOURCE_BUDGET = {
 'max_grid_points':10000,'max_output_times':100,'max_evaluation_heights':10,
 'max_output_frames':1000,'max_components':20,'max_concentration_units':3,
 'max_fixed_receptors':100,'max_numeric_matrices_per_frame':100,
 'max_state_masks_per_frame':20,'max_full_retention_matrix_count':100000,
 'max_long_table_records':1000000,'max_streaming_working_set_bytes':268435456,
 'max_full_retention_bytes':2147483648,'max_receptor_records':100000,
 'max_estimated_output_bytes':1073741824,'max_selected_output_files':1000,
}
DEFAULT_RUN_LIMITS = {'max_frames':100, 'max_concentration_values':1000000}
DEFAULT_DYNAMIC_TIMES = {
 'release_start_time_s':0.0, 'release_end_time_s':20.0,
 'calculation_end_time_s':40.0, 'output_interval_s':10.0,
}

class TrialScenarioPage(CompositionSelectionMixin,ModelAdviceMixin,EngineeringScenarioPage):
    def _prepare_pending_source_records(self):
        record=self._pending_source_records.get('m1_region_selection') if self._pending_source_records else None
        if record:
            region=self._regions.get(self.region_combo.currentData())
            if region:
                record['map_bounds_m']=[region.x_min_m,region.x_max_m,region.y_min_m,region.y_max_m]
                station=next(s for s in region.stations if s.station_id==record['station_id'])
                record['station_xy_m']=[station.x_m,station.y_m]
    def identity_text(self):
        text=super().identity_text()
        if self.doc and self.doc.publication is None and self.doc.scenario.upstream_records:
            text=text.replace('基础资料尚未带入','已采用项目资料（仅供内测）')
        return text
    def _refresh_assignment(self):
        super()._refresh_assignment()
        if self.doc is None or self.doc.publication is not None or self.doc.scenario.calculation_mode==DEGADIS:return
        record=self._source_record('m1_region_selection')
        if not record:return
        try:
            region=self.source_catalog.region(record['record_id'],int(record['version']))
            station=next(item for item in region.stations if item.station_id==record['station_id'])
            self.assignment_label.setText(f'所属区域：{region.name}　｜　所属井站：{station.name}')
        except (OSError,ValueError,KeyError,StopIteration):
            self.assignment_label.setText('所属区域：已登记资料暂时无法读取　｜　请重新带入基础资料')
    def _set_parameter(self,key,value):
        if key=='coordinate_system':value=model_coordinates(value)
        return super()._set_parameter(key,value)
    def __init__(self,host):
        super().__init__(host)
        self.api=TrialScenarioWorkspace(host.session)
        self.run_button.setText('前往扩散计算');self.run_button.clicked.connect(lambda:self.safe(self.go_to_calculation))
        self.render()

    def go_to_calculation(self):
        if self.doc is None or self.dirty:
            raise ValueError('请先保存场景并准备计算输入。')
        self._collect_saved_input()
        scenario = self.doc.scenario
        candidates = []
        for ref,item,error in self.api.items():
            if error or item is None or item.kind != 'snapshot':
                continue
            current = item.document.scenario
            if (current.scenario_id == scenario.scenario_id and
                    current.scenario_version == scenario.scenario_version and
                    current.calculation_mode == scenario.calculation_mode):
                candidates.append(ref)
        if not candidates:
            check=self.api.validate(self.doc)
            if not check.can_snapshot:
                self.show_report(check)
                index=next((i for i in range(self.tabs.count()) if self.tabs.tabText(i)=='检查结果'),self.tabs.count()-1)
                self.tabs.setCurrentIndex(index)
                self.status.setText('暂时不能前往计算；请按下方清单修改或逐项确认，已填内容不会丢失。')
                return
            ref=self.api.persist(self.doc,snapshot=True)
            self.saved_docs[scenario.scenario_id]=self.doc
            self.reload_history()
            candidates.append(ref)
        self.host.open_calculation_for(candidates[-1])

    def _collect_saved_input(self):
        if self.doc is None or self.dirty:
            self._set_form_state()
            raise ValueError('请先保存当前场景修改，再检查或准备计算输入；已填内容已保留。')
        saved = self.saved_docs.get(self.doc.scenario.scenario_id)
        self.collect()
        if self.doc.scenario.calculation_mode == DEGADIS:
            values = self.doc.scenario.model_parameters.values
            missing = [f"请填写{FRIENDLY_LABELS[key]}" for key in DEGADIS_SOURCE_HELP
                       if values.get(key) is None]
            if missing:
                raise ValueError("；".join(missing))
        if saved is None or self.doc != saved:
            self.mark()
            raise ValueError('当前表单采用值与已保存场景不一致，请先保存场景，再重新检查；已填内容已保留。')

    def validate(self):
        self._collect_saved_input()
        self.show_report(self.api.validate(self.doc))
        self.identity.setText(self.identity_text())
        self.tabs.setCurrentIndex(next(i for i in range(self.tabs.count()) if self.tabs.tabText(i)=='检查结果'))
        self._set_form_state()

    def snapshot(self):
        self._collect_saved_input()
        super().snapshot()

    def _set_form_state(self):
        super()._set_form_state()
        if self.run_button:self.run_button.setEnabled(self.doc is not None and not self.dirty)
        writable = self.doc is not None and not self.host.session.readonly and self.view_state in ('new','edit')
        for edit in getattr(self,'series_edits',{}).values():edit.setEnabled(writable)
        for edit in getattr(self,'dynamic_time_edits',{}).values():edit.setEnabled(writable)
        if hasattr(self,'monitor_table'):self.monitor_table.setEnabled(writable)
        if hasattr(self,'receptor_table'):self.receptor_table.setEnabled(writable)
        for edit in getattr(self,'budget_edits',{}).values():edit.setEnabled(writable)
        if hasattr(self,'output_mode'):
            self.output_mode.setEnabled(writable)
            self.custom_times.setEnabled(writable and self.output_mode.currentData()=='custom')
            self.use_interval_button.setEnabled(writable)
            self.dynamic_time_edits['output_interval_s'].setEnabled(writable and self.output_mode.currentData()=='interval')

    def render(self):
        # Retire references before base render deletes the previous tab widgets.
        self.series_edits={};self.dynamic_time_edits={};self.budget_edits={}
        for attr in ('output_mode','custom_times','monitor_table','use_interval_button','estimate_label'):
            if hasattr(self,attr):delattr(self,attr)
        internal = self.__dict__.pop('_dynamic_internal', None)
        if internal is not None:
            internal.deleteLater()
        super().render()
        if not getattr(self,'_engineering_ready',False):return
        if not isinstance(getattr(self,'api',None),TrialScenarioWorkspace):return
        self.base_label.setText('气质、区域固定气象与局部坐标自动继承；本次采用值随计算保存，后续基础资料修改不覆盖历史结果。')
        if self.doc is None:return
        if self.doc.scenario.calculation_mode==TRANSIENT:
            values=loads(self.doc.scenario_json)['model_parameters']['values']
            for key,value in DEFAULT_DYNAMIC_TIMES.items():
                editor=self.editors.get(key,(None,))[0]
                if isinstance(editor,QLineEdit) and not editor.text().strip():
                    editor.blockSignals(True);editor.setText(f'{value:g}');editor.blockSignals(False)
            self._dynamic_internal=QWidget(self);self._dynamic_internal.hide()
            for key in (*DEFAULT_DYNAMIC_TIMES,'explicit_output_times_s','fixed_receptors','eval_heights_m','source_geometry'):
                editor=self.editors.get(key,(None,))[0]
                if editor is not None:
                    form=self._form_for(editor)
                    if form is not None:
                        row=form.takeRow(editor)
                        if row.labelItem and row.labelItem.widget():row.labelItem.widget().deleteLater()
                    editor.setParent(self._dynamic_internal);editor.hide()
            page=QWidget();page_layout=QVBoxLayout(page)
            time_group=QGroupBox('动态模拟时间');time_form=QFormLayout(time_group);self.dynamic_time_edits={}
            definitions=(
                ('calculation_end_time_s','模拟总时长（s）','计算到什么时候。示例：60 s。'),
                ('release_start_time_s','泄漏开始时间（s）','源项开始释放的时间，默认0 s；模型会保留开始前的零浓度帧。'),
                ('release_end_time_s','泄漏结束时间（s）','源项停止释放的时间，必须晚于开始时间。'),
                ('output_interval_s','结果保存间隔（s）','云图和监测点曲线共同的保存频率，不是内部积分时间步。'),
            )
            for key,title,tip in definitions:
                raw_value=values.get(key)
                edit=QLineEdit(str(DEFAULT_DYNAMIC_TIMES[key] if raw_value is None else raw_value));edit.setToolTip(tip)
                edit.textEdited.connect(self.mark);edit.textEdited.connect(self._update_frame_estimate)
                self.dynamic_time_edits[key]=edit;time_form.addRow(title,edit)
            time_note=QLabel('必须满足：0 ≤ 泄漏开始时间 < 泄漏结束时间 ≤ 模拟总时长；结果保存间隔 > 0。')
            time_note.setWordWrap(True);time_form.addRow(time_note);page_layout.addWidget(time_group)
            self.output_mode_note=QLabel();self.output_mode_note.setWordWrap(True)
            time_form.addRow(self.output_mode_note)
            self.use_interval_button=QPushButton('改用固定保存间隔')
            self.use_interval_button.clicked.connect(lambda:self.output_mode.setCurrentIndex(0))
            time_form.addRow(self.use_interval_button)

            output_group=QGroupBox('共用空间输出');output_form=QFormLayout(output_group);self.series_edits={}
            height_edit=QLineEdit(', '.join(map(str,values.get('eval_heights_m') or [0.0])))
            height_edit.setToolTip('沿用稳态场景的空间输出高度；单位m，基准为局部模型Z=0平面。')
            height_edit.textEdited.connect(self.mark);height_edit.textEdited.connect(self._update_frame_estimate)
            self.series_edits['eval_heights_m']=height_edit;output_form.addRow('云图保存高度（m）',height_edit)
            self.estimate_label=QLabel('预计输出：待计算');self.estimate_label.setWordWrap(True);output_form.addRow(self.estimate_label)
            page_layout.addWidget(output_group)

            monitor_group=QGroupBox('本次计算监测点');monitor_layout=QVBoxLayout(monitor_group)
            monitor_note=QLabel('坐标和高度只读，来自基础数据管理；勾选本次采用点。已有场景保留保存时的点位，基础资料修改不覆盖历史输入。高度Z相对于局部模型Z=0平面，单位m。')
            monitor_note.setWordWrap(True);monitor_layout.addWidget(monitor_note)
            self.monitor_table=QTableWidget(0,5);self.monitor_table.setHorizontalHeaderLabels(['选择','名称','X（m）','Y（m）','Z（m）'])
            self.monitor_table.setMinimumHeight(125);self.monitor_table.setMaximumHeight(220)
            self.monitor_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            self.monitor_table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)
            monitor_layout.addWidget(self.monitor_table)
            manage=QPushButton('前往管理监测点');manage.clicked.connect(self._go_to_monitors);monitor_layout.addWidget(manage)
            page_layout.addWidget(monitor_group);self._refresh_monitor_choices()
            self.monitor_table.itemChanged.connect(self.mark)
            self.region_combo.currentIndexChanged.connect(self._refresh_monitor_choices)

            self.advanced_group=QGroupBox('高级设置（自定义保存时刻与资源保护）');self.advanced_group.setCheckable(True);self.advanced_group.setChecked(False)
            advanced_layout=QVBoxLayout(self.advanced_group)
            note=QLabel('普通用户无需修改。程序会自动采用已由当前模型验收的资源保护值；超限时请增大结果保存间隔，或适当缩小范围、调粗网格。')
            note.setWordWrap(True);advanced_layout.addWidget(note)
            self.advanced_content=QWidget();budget_form=QFormLayout(self.advanced_content);advanced_layout.addWidget(self.advanced_content)
            self.advanced_content.setVisible(False);self.advanced_group.toggled.connect(self.advanced_content.setVisible)
            self.output_mode=QComboBox();self.output_mode.addItem('固定间隔（普通使用）','interval');self.output_mode.addItem('自定义保存时刻','custom')
            explicit=values.get('explicit_output_times_s')
            self.output_mode.setCurrentIndex(1 if explicit is not None else 0)
            budget_form.addRow('结果保存方式',self.output_mode)
            self.custom_times=QLineEdit(', '.join(str(t) for t in explicit) if explicit is not None else '')
            self.custom_times.setPlaceholderText('例如：0, 10, 25, 60（s）')
            self.custom_times.setToolTip('输入严格递增的非负时刻，以逗号或空格分隔；不超过模拟总时长。仅保存这些时刻，固定间隔不再生成时刻。')
            budget_form.addRow('自定义保存时刻（s）',self.custom_times)
            self.custom_times.textEdited.connect(self.mark);self.custom_times.textEdited.connect(self._update_frame_estimate)
            self.output_mode.currentIndexChanged.connect(self._output_mode_changed)
            budget_form.addRow('保护状态',QLabel('已启用，不可关闭'))
            existing=self.doc.execution_configuration or {}
            budget_form.addRow('本次最多保存帧',QLabel(str(existing.get('max_frames',DEFAULT_RUN_LIMITS['max_frames']))))
            budget_form.addRow('本次最多浓度数值',QLabel(f"{existing.get('max_concentration_values',DEFAULT_RUN_LIMITS['max_concentration_values']):,}"))
            budget_form.addRow('完整资源检查',QLabel('计算启动前按网格、时刻、高度、组分、监测点和内存预算自动执行'))
            self.budget_edits={}
            page_layout.addWidget(self.advanced_group);page_layout.addStretch()
            scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setWidget(page)
            self.tabs.addTab(scroll,'动态模拟与监测点');self.execution.hide()
            self._output_mode_changed(mark=False);self._set_form_state()
        elif self.doc.scenario.calculation_mode==DEGADIS:
            if not self.doc.scenario.model_parameters.values.get('diagnostic_only'):
                self.execution.hide()
                return
            page=QWidget();f=QFormLayout(page);self.diagnostic_edits={};config=self.doc.execution_configuration or {}
            for k,title in [('executable_directory','官方程序所在文件夹'),('er1_path','官方ER1数据文件'),('er2_path','官方ER2数据文件'),('timeout_seconds','最长运行秒数')]:
                e=QLineEdit(str(config.get(k,'')));f.addRow(title,e);e.textEdited.connect(self.mark);self.diagnostic_edits[k]=e
            f.addRow(QLabel('程序及 ER 控制文件留空时使用随软件提供的版本。原始输入随本次任务单独保存。'))
            self.tabs.addTab(page,'重气扩散运行设置');self.execution.hide()

    def collect(self):
        if self.doc and self.doc.scenario.calculation_mode==TRANSIENT and hasattr(self,'series_edits'):
            current=loads(self.doc.scenario_json)['model_parameters']['values']
            if 'source_geometry' not in current:self._set_parameter('source_geometry','point')
            issues=[];times={}
            names={
                'calculation_end_time_s':'模拟总时长','release_start_time_s':'泄漏开始时间',
                'release_end_time_s':'泄漏结束时间','output_interval_s':'结果保存间隔',
            }
            for key,edit in self.dynamic_time_edits.items():
                text=edit.text().strip()
                if not text:
                    issues.append((key,names[key],f'未填写。请填写{names[key]}，单位s。'));continue
                try:value=float(text)
                except ValueError:
                    issues.append((key,names[key],'数值不合法。请填写有限数值，单位s。'));continue
                if not math.isfinite(value):
                    issues.append((key,names[key],'数值不合法。请填写有限数值，单位s。'));continue
                times[key]=value
            if len(times)==4:
                if times['release_start_time_s'] < 0:
                    issues.append(('release_start_time_s','泄漏开始时间','必须大于或等于0 s。'))
                if times['release_end_time_s'] <= times['release_start_time_s']:
                    issues.append(('release_end_time_s','泄漏结束时间','必须大于泄漏开始时间。'))
                if times['calculation_end_time_s'] < times['release_end_time_s']:
                    issues.append(('calculation_end_time_s','模拟总时长','必须大于或等于泄漏结束时间。'))
                if times['output_interval_s'] <= 0:
                    issues.append(('output_interval_s','结果保存间隔','必须大于0 s。'))
            height_values=[]
            height_text=self.series_edits['eval_heights_m'].text().replace('，',',')
            for part in (item.strip() for item in height_text.split(',')):
                if not part:continue
                try:value=float(part)
                except ValueError:
                    issues.append(('eval_heights_m','云图保存高度','数值不合法。请用逗号分隔有效高度，单位m。'));break
                if not math.isfinite(value):
                    issues.append(('eval_heights_m','云图保存高度','数值不合法。请填写有限数值，单位m。'));break
                height_values.append(value)
            if not height_values and not any(item[0]=='eval_heights_m' for item in issues):
                issues.append(('eval_heights_m','云图保存高度','未填写。请至少填写一个高度，单位m。'))
            if issues:
                self._clear_issue_actions()
                lines=['当前输入存在以下问题：']
                for field,title,message in issues:
                    lines.append(f'• {title}：{message}\n  修改位置：场景设置—动态模拟与监测点')
                    self._add_issue_action(field,title,message)
                self.report.setPlainText('\n'.join(lines))
                index=next((i for i in range(self.tabs.count()) if self.tabs.tabText(i)=='检查结果'),-1)
                if index>=0:self.tabs.setCurrentIndex(index)
                raise ScenarioFieldError(issues[0][0],f'共发现{len(issues)}项问题，已一次列在“检查结果”中。')
            for key,value in times.items():self._set_parameter(key,value)
            try:
                explicit=self._custom_output_times() if self.output_mode.currentData()=='custom' else None
            except ScenarioFieldError as exc:
                self._clear_issue_actions();self._add_issue_action(exc.field,'自定义保存时刻',exc.message)
                self._focus_issue(exc.field)
                raise
            self._set_parameter('explicit_output_times_s',explicit)
            self._set_parameter('eval_heights_m',height_values)
            rec=[]
            for row in range(self.monitor_table.rowCount()):
                item=self.monitor_table.item(row,0)
                if item is not None and item.checkState()==Qt.CheckState.Checked:rec.append(item.data(Qt.ItemDataRole.UserRole))
            self._set_parameter('fixed_receptors',rec)
            existing=self.doc.execution_configuration or {};budget=dict(DEFAULT_RESOURCE_BUDGET);budget.update(existing.get('resource_budget',{}))
            budget.update(budget_schema_version='gaussian_transient_plume_resource_budget_v0.1',byte_unit_basis='binary_iec')
            config=dict(existing)
            config.update(resource_budget=budget,max_frames=int(existing.get('max_frames',DEFAULT_RUN_LIMITS['max_frames'])),max_concentration_values=int(existing.get('max_concentration_values',DEFAULT_RUN_LIMITS['max_concentration_values'])))
            with QSignalBlocker(self.execution):
                self.execution.setPlainText(dumps(config))
        elif self.doc and self.doc.scenario.calculation_mode==DEGADIS and self.doc.scenario.model_parameters.values.get('diagnostic_only') and hasattr(self,'diagnostic_edits'):
            d={k:e.text().strip() for k,e in self.diagnostic_edits.items() if e.text().strip()}
            if 'timeout_seconds' in d:
                d['timeout_seconds']=float(d['timeout_seconds'])
            with QSignalBlocker(self.execution):self.execution.setPlainText(dumps(d or None))
        super().collect()

    def _custom_output_times(self):
        import re
        text=self.custom_times.text().strip()
        try:
            times=[float(part) for part in re.split(r'[,，;；\s]+',text) if part]
        except ValueError:
            raise ScenarioFieldError('explicit_output_times_s','请填写有效秒数，用逗号或空格分隔，例如0, 10, 25, 60。')
        if not times or any(not math.isfinite(t) or t<0 for t in times):
            raise ScenarioFieldError('explicit_output_times_s','请至少填写一个有限、非负保存时刻，单位s。')
        if any(b<=a for a,b in zip(times,times[1:])):
            raise ScenarioFieldError('explicit_output_times_s','保存时刻必须严格递增且不能重复。')
        if times[-1]>float(self.dynamic_time_edits['calculation_end_time_s'].text()):
            raise ScenarioFieldError('explicit_output_times_s','保存时刻不能超过模拟总时长。')
        return times

    def _output_mode_changed(self,*_,mark=True):
        custom=self.output_mode.currentData()=='custom'
        self.output_mode_note.setText('当前采用自定义保存时刻（保留历史设置）；间隔值不参与生成时刻，可展开高级设置查看或修改。' if custom else '当前按结果保存间隔生成时刻，包含0 s及模拟结束时刻；不会混用历史自定义列表。')
        self.use_interval_button.setVisible(custom)
        if mark:self.mark()
        self._set_form_state();self._update_frame_estimate()

    def _go_to_monitors(self):
        # Retain unfinished form widgets, exactly as the existing source-fix links.
        self.host.current_page=1;self.host.stack.setCurrentIndex(1);self.host.m1_data.reload()
        tabs=self.host.m1_data.tabs
        tabs.setCurrentIndex(next(i for i in range(tabs.count()) if tabs.tabText(i)=='监测点'))
        self.host.refresh()

    def _focus_issue(self,field):
        if str(field).split('.')[-1]=='explicit_output_times_s':
            self.tabs.setCurrentIndex(next(i for i in range(self.tabs.count()) if self.tabs.tabText(i)=='动态模拟与监测点'))
            self.advanced_group.setChecked(True);self.custom_times.setFocus();return
        super()._focus_issue(field)

    def _refresh_monitor_choices(self,*_):
        if not hasattr(self,'monitor_table') or self.doc is None:return
        selected={str(item['receptor_id']):dict(item) for item in loads(self.doc.scenario_json)['model_parameters']['values'].get('fixed_receptors',[])}
        region=self._regions.get(self.region_combo.currentData()) if hasattr(self,'_regions') else None
        saved_region=self._source_record('m1_region_selection')
        saved_key=(saved_region.get('record_id'),int(saved_region.get('version',0))) if saved_region else None
        if self.region_combo.currentData()!=saved_key:
            selected={}
        available=() if region is None else self.source_catalog.monitor_points(region)
        rows=[]
        for point in available:
            prior=selected.pop(point.point_id,None)
            rows.append((prior or dict(receptor_id=point.point_id,receptor_name=point.name,global_x_m=point.x_m,global_y_m=point.y_m,evaluation_height_m=point.height_m),prior is not None))
        rows.extend((item,True) for item in selected.values())
        self.monitor_table.blockSignals(True);self.monitor_table.setRowCount(0)
        for value,checked in rows:
            row=self.monitor_table.rowCount();self.monitor_table.insertRow(row)
            selector=QTableWidgetItem('');selector.setFlags((selector.flags()|Qt.ItemFlag.ItemIsUserCheckable)&~Qt.ItemFlag.ItemIsEditable)
            selector.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked);selector.setData(Qt.ItemDataRole.UserRole,value);self.monitor_table.setItem(row,0,selector)
            display=(value.get('receptor_name') or value['receptor_id'],value['global_x_m'],value['global_y_m'],value['evaluation_height_m'])
            for column,text in enumerate(display,1):
                item=QTableWidgetItem(str(text));item.setFlags(item.flags()&~Qt.ItemFlag.ItemIsEditable)
                item.setToolTip('点位标识：'+value['receptor_id']+'\n'+('沿用该场景保存的点位快照；坐标和高度不随基础资料变化。' if checked else '当前区域基础监测点，保存场景时记录采用坐标和高度。'))
                self.monitor_table.setItem(row,column,item)
        self.monitor_table.blockSignals(False)

    def _update_frame_estimate(self,*_):
        if not hasattr(self,'estimate_label') or not hasattr(self,'series_edits') or not hasattr(self,'dynamic_time_edits'):return
        try:
            heights=[float(x.strip()) for x in self.series_edits['eval_heights_m'].text().replace('，',',').split(',') if x.strip()]
            if not heights:raise ValueError('至少填写一个结果保存高度')
            from contracts.gaussian_transient_plume_input import _default_output_axis
            end=float(self.dynamic_time_edits['calculation_end_time_s'].text());interval=float(self.dynamic_time_edits['output_interval_s'].text())
            start=float(self.dynamic_time_edits['release_start_time_s'].text());stop=float(self.dynamic_time_edits['release_end_time_s'].text())
            if not (0<=start<stop<=end):raise ValueError('请检查泄漏启停时间和模拟总时长')
            time_count=len(self._custom_output_times()) if hasattr(self,'output_mode') and self.output_mode.currentData()=='custom' else _default_output_axis(end,interval)[0]
            frames=time_count*len(heights)
            source=loads(self.doc.scenario_json)['model_parameters']['values']
            from common.grid import deterministic_grid_axis
            bounds={key:float(edit.text()) for key,edit in self.range_edits.items()}
            nx=deterministic_grid_axis(bounds['domain_x_min_m'],bounds['domain_x_max_m'],float(self.editors['grid_dx_m'][0].text())).count
            ny=deterministic_grid_axis(bounds['domain_y_min_m'],bounds['domain_y_max_m'],float(self.editors['grid_dy_m'][0].text())).count
            concentration_values=frames*nx*ny*(1+len(source.get('components',[])))*3
            limits=self.doc.execution_configuration or {}
            over=frames>limits.get('max_frames',DEFAULT_RUN_LIMITS['max_frames']) or concentration_values>limits.get('max_concentration_values',DEFAULT_RUN_LIMITS['max_concentration_values'])
            suffix='；预计输出超过当前保护值，请增大保存间隔，或适当缩小范围、调粗网格。' if over else '。'
            self.estimate_label.setText(f'预计输出：{time_count} 个时间点 × {len(heights)} 个高度 = {frames} 帧；约 {concentration_values:,} 个浓度数值{suffix}')
        except (ValueError,KeyError,ArithmeticError,ScenarioFieldError) as exc:
            self.estimate_label.setText('预计输出：无法计算；'+str(exc))
