"""Independent risk editor. Drafts belong to the project, never to M3 inputs."""
from common import feature_flags as features
import csv,json,math
from uuid import uuid4
from pathlib import Path
from PySide6.QtCore import Qt,Slot
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QGridLayout,QLabel,QLineEdit,QComboBox,
    QPushButton,QTabWidget,QTableWidget,QTableWidgetItem,QHeaderView,QCheckBox,QProgressBar,QFileDialog,QMessageBox,QScrollArea,QSplitter)
from .risk_workspace import load_editor,save_editor,build_request,binding
from .m6_gis_data import M1SpatialReader
from .m6_spatial import require_same_local_frame
from .risk_map import RiskMap
from modules.module5_risk.independent_grid import RiskGridConfig,PopulationAtom,RiskTarget,population_on_grid,regrid_population,replace_population_cell
from modules.module5_risk.phase2_service import validate_risk_inputs_v13
from modules.module5_risk.v14 import validate_risk_inputs_v14
from modules.module5_risk.scenario_frequency import evaluate,number,exposure_seconds
from .risk_scenario_editor import ScenarioEditorMixin
from .risk_sources import current_sources
from .risk_grid_editor import GridEditorMixin

KINDS={'toxic_dispersion':'稳态H₂S','jet_fire':'喷射火','fireball':'火球','vce':'VCE'}
CATEGORIES=['','高度敏感防护目标','重要防护目标','一般防护目标一类','一般防护目标二类','一般防护目标三类']

def item(value,editable=True):
    w=QTableWidgetItem(str(value))
    if not editable:w.setFlags(w.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return w

class RiskEvaluationPage(GridEditorMixin,ScenarioEditorMixin,QWidget):
    def __init__(self,host):
        super().__init__();self.host=host;self.data=None;self.context=None;self.key=None;self.config=None;self.population=[];self.targets=[];self._task=None;self._loading=False
        self._rows=[];self.profile=None;self.dirty=False;self._prepare=None;self._prepare_jobs=[];self.legacy_population_stale=False
        box=QVBoxLayout(self);box.setContentsMargins(12,8,12,8);box.setSpacing(6)
        title=QLabel('个人与社会风险评价');title.setObjectName('PageTitle');box.addWidget(title)
        top=QHBoxLayout();top.addWidget(QLabel('评价区域'));self.region=QComboBox();top.addWidget(self.region,1)
        self.add_button(top,'刷新可用资料',self.reload);self.add_button(top,'保存风险设置',self.save);box.addLayout(top)
        self._single_input_controls=[top.itemAt(i).widget() for i in range(top.count())]
        self.tabs=QTabWidget();box.addWidget(self.tabs,1)
        page=QWidget();sl=QVBoxLayout(page);self.tabs.addTab(page,'1 事故场景与频率')
        self.create_scenario_editor(sl)
        self.height_summary=QLabel('评价高度：0 m（地面）；检查时自动获取对应高度的H₂S浓度。');self.height_summary.setWordWrap(True);sl.addWidget(self.height_summary)
        controls=QHBoxLayout();self.add_button(controls,'查看计算依据',self.calculation_basis);self.add_button(controls,'查看采用资料',self.details)
        if features.WIND_ROSE_RISK:self.wind_rose_button=self.add_button(controls,'导入风玫瑰并计算风险',self.open_wind_rose_risk)
        controls.addStretch();sl.addLayout(controls)
        self.add_button(controls,'已算场景风险叠加',self.open_saved_risk_overlay)
        self.population_page=host.m1_data.population_page
        host.m1_data.tabs.removeTab(host.m1_data.tabs.indexOf(self.population_page))
        self.tabs.addTab(self.population_page,'2 人口与敏感目标')
        self._active_tab=0
        gridpage=QWidget();gl=QVBoxLayout(gridpage);self.tabs.addTab(gridpage,'3 风险网格与人口')
        self.create_grid_editor(gl)
        targetpage=QWidget();tl=QVBoxLayout(targetpage);self.tabs.addTab(targetpage,'4 防护目标')
        targetbar=QHBoxLayout();self.add_button(targetbar,'刷新防护目标',self.inherit_targets);self.add_button(targetbar,'维护人口与敏感目标',lambda:self.tabs.setCurrentIndex(1));targetbar.addStretch();tl.addLayout(targetbar)
        tl.addWidget(QLabel('本页评价已定义目标的风险；新增、编辑和删除请在“2 人口与敏感目标”完成。'))
        self.target_table=QTableWidget(0,9);self.target_table.setHorizontalHeaderLabels(['目标名称','X（m）','Y（m）','高度（m）','目标类别','设施状态','分类及状态依据','人口计入方式 / 人数','已包含人口对象'])
        self.target_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents);self.target_table.horizontalHeader().setStretchLastSection(True);tl.addWidget(self.target_table,1)
        note=QLabel('独立点人口按基础坐标和高度计入一次；已含于人口的目标须明确关联对象，不重复增加。其他高度需匹配上游及适用性依据。');note.setWordWrap(True);tl.addWidget(note)
        if features.M5_GIS_INTEGRATION:
            from .m6_risk import RiskResultsPage
            self.integrated_results=RiskResultsPage(host)
            self.tabs.addTab(self.integrated_results,'4 GIS与风险结果')
            self.tabs.currentChanged.connect(self.refresh_integrated_results)
        from .saved_risk_overlay_dialog import SavedRiskOverlayDialog
        self.saved_overlay=SavedRiskOverlayDialog(host,embedded=True)
        self.tabs.addTab(self.saved_overlay,'5 场景风险叠加')
        self.calculation_controls=QWidget();calculation_layout=QVBoxLayout(self.calculation_controls);calculation_layout.setContentsMargins(0,0,0,0);box.addWidget(self.calculation_controls)
        self.note=QLabel('选择区域与场景，设置独立风险网格后检查。');self.note.setWordWrap(True);self.note.setMaximumHeight(80);calculation_layout.addWidget(self.note)
        footer=QHBoxLayout();self.add_button(footer,'检查风险输入',self.check);self.run_button=self.add_button(footer,'开始风险计算',self.run);self.run_button.setProperty('role','primary')
        self.cancel_button=self.add_button(footer,'取消计算',self.cancel);self.cancel_button.setEnabled(False)
        self.add_button(footer,'查看风险结果',self.show_results);footer.addStretch();calculation_layout.addLayout(footer)
        self.progress=QProgressBar();self.progress.setRange(0,100);self.progress.setValue(0);self.progress.setFormat('尚未开始');calculation_layout.addWidget(self.progress)
        self.region.currentIndexChanged.connect(self.change_region)
        self.sources.itemChanged.connect(self.mark_dirty);self.target_table.itemChanged.connect(self.mark_dirty)
        self.tabs.currentChanged.connect(self.change_tab)
        from PySide6.QtWidgets import QApplication
        QApplication.instance().aboutToQuit.connect(self.shutdown_preparation)

    def open_saved_risk_overlay(self):
        self.tabs.setCurrentWidget(self.saved_overlay)
        self.saved_overlay.activate()

    def shutdown_preparation(self):
        dialog=getattr(self,'_wind_rose_dialog',None)
        if dialog is not None and dialog.worker is not None:
            dialog.worker.requestInterruption();dialog.worker.wait()
        for worker in tuple(self._prepare_jobs):worker.requestInterruption()
        for worker in tuple(self._prepare_jobs):worker.wait()

    def change_tab(self,index):
        if self._loading:return
        if self._active_tab==1 and not self.population_page.guard():
            self.tabs.blockSignals(True);self.tabs.setCurrentIndex(1);self.tabs.blockSignals(False);return
        self._active_tab=index
        overlay=self.tabs.widget(index) is self.saved_overlay
        for control in self._single_input_controls:control.setVisible(not overlay)
        self.calculation_controls.setVisible(not overlay and (index!=1 or bool(self._task or self._prepare)))
        if overlay:
            self.saved_overlay.activate()
            return
        if index==1:
            self.population_page.refresh_context(force=False)
            ref=self.region.currentData()
            i=self.population_page.region_combo.findData(ref)
            if i>=0:self.population_page.region_combo.setCurrentIndex(i)
        elif index in (2,3) and self.context:
            ref=self.population_page.region_combo.currentData()
            i=self.region.findData(ref)
            if i>=0 and i!=self.region.currentIndex():self.region.setCurrentIndex(i)
            else:
                self.context=self.reader.load(self.region.currentData())
                self.read_targets();self.sync_current_targets();self.fill_targets()
                self.refresh_population_objects()
                self.map.set_data(self.context,self.config,targets=self.targets)

    def refresh_integrated_results(self,index):
        # Results need canvas space; retain cancel/progress while a job is active.
        if not features.M5_GIS_INTEGRATION:return None
        if hasattr(self,'calculation_controls'):
            self.calculation_controls.setVisible(index!=3 or bool(self._task or self._prepare))
        if index!=3 or not self.host.session.path:return
        page=self.integrated_results;page.action(page.reload)
        if page.result is None:
            prefs=(self.data or {}).get('result_display',{}).get('layers',{})
            page._restoring_display=True
            for key,check in page.layers.items():
                value=prefs.get(key,key!='show_grid');check.setChecked(value);setattr(page.map,key,value)
            page._restoring_display=False
            page.map.set_data(self.context,self.config)

    def layout_grid_fields(self):
        return GridEditorMixin.layout_grid_fields(self)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'grid_form'):self.layout_grid_fields()
        if hasattr(self,'scenario_groups'):self.layout_scenario_editor()

    def mark_dirty(self,*args):
        if not self._loading:
            self.dirty=True
            framework=getattr(self.host,'results_framework',None)
            if framework is not None:framework._dirty_pages.add('risk')
            self._height_alignment=()
            if hasattr(self,'height_notice'):
                self.update_height_notice()
            if self._prepare:self._prepare.cancel_requested=True;self._prepare.requestInterruption()

    def add_button(self,layout,title,fn):
        w=QPushButton(title);w.clicked.connect(lambda:self.action(fn));layout.addWidget(w);return w
    def action(self,fn):
        try:fn()
        except Exception as e:
            text=str(e)
            if hasattr(e,'errors'):
                labels={'dx':'X网格尺寸','dy':'Y网格尺寸','xmin':'X下界','xmax':'X上界','ymin':'Y下界','ymax':'Y上界','input_time_s':'暴露时间','basis':'依据'}
                text='；'.join(labels.get(str(x['loc'][-1]) if x['loc'] else '', '风险输入')+'：'+x['msg'].replace('Value error, ','') for x in e.errors())
            self.note.setText(text);self.note.setToolTip(text);self.host.session.notify(5,'risk_input_error',text);self.host.refresh()
            if fn==self.generate:
                self.grid_feedback.setText('生成未完成：'+text+'；原网格保留，输入未被清空。')

    def reset(self):
        self.saved_overlay.reset()
        if features.M5_GIS_INTEGRATION:self.integrated_results.reset()
        self.batch_population_note.clear()
        self._height_alignment=()
        self.close_cell_editor()
        if self._prepare:self._prepare.requestInterruption();self._prepare=None
        self._loading=True;self.data=None;self.key=None;self.context=None;self.config=None;self.population=[];self.targets=[];self.profile=None;self._rows=[];self._task=None
        self.population_plan=None;self.population_objects.clear();self._allocation_draft={};self.allocation_drafts={};self.allocation_table.setRowCount(0);self.legacy_population_stale=False
        self.allocation_draft_contexts={};self.manual_population_targets={}
        self.base_sync_history=[]
        self.region.clear();self.sources.setRowCount(0);self.target_table.setRowCount(0);self.dirty=False
        self.update_selection_count();self.show_scenario(-1)
        for e in self.grid_fields.values():e.clear()
        self.map.set_data(None,None);self.progress.setValue(0);self.progress.setFormat('尚未开始');self.cancel_button.setEnabled(False);self.run_button.setEnabled(True);self._loading=False
        self.update_height_notice()

    def reload(self):
        session=self.host.session
        if not session.path or not session.document:return
        restoring=self.data is None or self.data['owner']!=session.document.workspace_id
        if restoring:self.data=load_editor(session)
        self.capture();old=self.region.currentData();self._loading=True;self.region.clear();self.reader=M1SpatialReader(session)
        for ref,name,state in self.reader.list_regions():self.region.addItem(f'{name} · 第{ref.version}版',ref)
        i=self.region.findData(old);self.region.setCurrentIndex(max(0,i));self._loading=False;self.change_region()
        if restoring:
            keys=('scenarios','population','grid','targets')
            key=self.data.get('active_risk_tab','scenarios')
            self.tabs.blockSignals(True)
            self.tabs.setCurrentIndex(keys.index(key) if key in keys else 0)
            self.tabs.blockSignals(False)
            self._active_tab=self.tabs.currentIndex()
            self.change_tab(self._active_tab)

    def capture(self):
        if features.NEW_LAYER_PERSISTENCE:
            pages=[getattr(self,'integrated_results',None),getattr(getattr(self.host,'results_framework',None),'risk_results_page',None)]
            for page in pages:
                if page and page._map_refresh_timer.isActive():
                    page._map_refresh_timer.stop();page.persist_display()
        if self._loading or not self.key or self.data is None:return
        rows=[dict(row) for row in self._rows]
        self.read_targets()
        self.data['regions'][self.key]=dict(grid=self.config.model_dump(mode='json') if self.config else None,
            fields={k:e.text() for k,e in self.grid_fields.items()},rows=rows,population=[p.model_dump(mode='json') for p in self.population],
            targets=[t.model_dump(mode='json') for t in self.targets],toxic_profile=self.profile)
        self.data['regions'][self.key].update(population_plan=self.population_plan.model_dump(mode='json') if self.population_plan is not None else None,
            base_sync_history=getattr(self,'base_sync_history',[]),
            height_alignment=list(getattr(self,'_height_alignment',())),
            grid_display=dict(show_grid=self.grid_check.isChecked(),left=self.left_toggle.isChecked(),right=self.right_toggle.isChecked(),show_population=self.population_check.isChecked(),show_population_counts=self.population_counts_check.isChecked(),selected_population=self.population_objects.currentData()),
            range_source=self.range_source.text(),allocation_drafts=self.allocation_drafts,allocation_draft_contexts=self.allocation_draft_contexts,
            manual_population_targets=self.manual_population_targets,legacy_population_stale=self.legacy_population_stale)
    def export_editor(self):
        if self.data is None:self.data=load_editor(self.host.session)
        self.data['active_risk_tab']=('scenarios','population','grid','targets')[min(self.tabs.currentIndex(),3)]
        self.capture();return self.data
    def save(self):
        if self.config:self.require_current_grid()
        save_editor(self.host.session,self.export_editor());self.dirty=False
        self.note.setText('风险设置已保存；历史计算输入及M3网格未改动。')
        if self.config:self.grid_feedback.setText(f'已保存：X {self.config.dx:g} m × Y {self.config.dy:g} m，{self.config.count:,}格，第{self.config.revision}版。')

    def change_region(self):
        if self._loading:return
        self.capture();ref=self.region.currentData()
        if not ref:return
        if self._prepare:
            self._prepare.requestInterruption();self._prepare=None;self.cancel_button.setEnabled(False);self.run_button.setEnabled(True)
        self._loading=True
        try:
            self.context=self.reader.load(ref);c=self.context
            if self.key!=f'{c.region_id}:{c.version}' and self._task:
                self.cancel();self._task=None;self.progress.setValue(0);self.progress.setFormat('已切换区域');self.run_button.setEnabled(True);self.cancel_button.setEnabled(False)
            self.key=f'{c.region_id}:{c.version}'
            saved=self.data['regions'].get(self.key,{})
            self.legacy_population_stale=saved.get('legacy_population_stale',False)
            self.config=RiskGridConfig.model_validate(saved['grid']) if saved.get('grid') else None
            self._height_alignment=saved.get('height_alignment',())
            self.update_height_notice()
            self.population=[PopulationAtom.model_validate(p) for p in saved.get('population',[])];self.targets=[RiskTarget.model_validate(t) for t in saved.get('targets',[])]
            from modules.module5_risk.builtin_h2s import profile
            self.profile=profile()
            for k,e in self.grid_fields.items():e.setText(saved.get('fields',{}).get(k,''))
            old={r['task']:r for r in saved.get('rows',[])};self._rows=[];runs=self.host.trial_runs()
            for source in current_sources(runs,(c.region_id,c.version)):
                matching=[old[t] for t in source['history_tasks'] if t in old]
                known={r['task'] for r in matching}
                matching.extend(r for r in old.values() if r['task'] not in known and r.get('scene_key')==source['scene_key'])
                row=dict(old.get(source['task']) or (matching[0] if matching else dict(selected=False,frequency='',exposure_s='')))
                # Retain conflicting historic drafts for inspection, never silently
                # combine their probabilities or select multiple copies.
                if len(matching)>1:
                    row['legacy_drafts']=matching
                    keys=('frequency','probability','weather_probability','wind_probability','immediate_probability','delayed_probability','conditional_delayed_probability','exposure_s')
                    if len({tuple(str(v.get(k,'')) for k in keys) for v in matching})>1:
                        row['selected']=False;row['migration_note']='历史风险设置存在差异，已保留原记录；请核对本行参数后重新勾选。'
                for previous in matching:old.pop(previous['task'],None)
                if row.get('kind') and row['kind']!=source['kind']:
                    row=dict(selected=False,frequency='',exposure_s='',legacy_drafts=[row])
                row.update(source);self._rows.append(row)
            self._rows.extend(dict(r,state='来源已缺失') for r in old.values());self.fill_sources();self.fill_targets();self.map.set_data(c,self.config,targets=self.targets)
            current={r['task'] for r in self._rows if r.get('selected') and r.get('kind')=='toxic_dispersion' and r.get('state')=='succeeded'}
            if current!={a.get('source_task') for a in self._height_alignment}:self._height_alignment=()
            self.update_height_notice()
            self.restore_population_plan(saved);self.range_source.setText(saved.get('range_source','项目局部坐标，单位m；原点与基础区域一致。'))
            self.sync_current_targets();self.fill_targets()
            self.note.setText('缺少独立风险网格：请初始化并确认生成。' if not self.config else '已恢复本区域风险设置；历史结果不自动重算。')
        finally:self._loading=False
        self.estimate();self.population_summary()

    def selected_rows(self):
        self.capture();rows=[];issues=[]
        selected=[r for r in self.data['regions'][self.key]['rows'] if r.get('selected')]
        if len(selected)!=1:
            raise ValueError('请单选一个独立后果来源；多个已完成风险结果请到“5 场景风险叠加”选择。')
        for r in selected:
            row=dict(r)
            name=r.get('name',r['task'])
            if row.get('state')!='succeeded':issues.append(f'{name}：{row.get("state") or "缺少有效后果"}')
            try:
                evaluate(row)
                if row['kind']=='toxic_dispersion':row['exposure_s']=exposure_seconds(row.get('exposure_s'))
                elif row['kind']!='vce':row['exposure_s']=number(row.get('exposure_s'),'exposure_s')
            except ValueError as exc:issues.append(f'{name}：{exc}')
            rows.append(row)
        if issues:raise ValueError('\n'.join(issues))
        return rows
    def initialize(self):
        if not self.context:raise ValueError('请先选择区域。')
        f=self.context.frame
        for k,v in dict(xmin=f.xmin,xmax=f.xmax,ymin=f.ymin,ymax=f.ymax).items():self.grid_fields[k].setText(f'{v:g}')
        self.range_method.setCurrentIndex(1);self.estimate()
        self.mark_dirty()
        self.range_source.setText(f'基础区域：{self.context.name} · 第{self.context.version}版\nX {f.xmin:g}～{f.xmax:g} m；Y {f.ymin:g}～{f.ymax:g} m\n局部原点与基础区域一致。')
        self.note.setText('已填入区域范围；请明确填写风险网格尺寸，再生成。不会改变M3。')
    def initialize_m3(self):
        self.capture();rows=[r for r in self.data['regions'][self.key]['rows'] if r['selected'] and r['kind']=='toxic_dispersion']
        if len(rows)!=1:raise ValueError('请单选一个M3稳态来源用于初始化范围。')
        d=self.host.trial_runs().dataset(rows[0]['task']);xs=[p.global_x_m for p in d.grid.points];ys=[p.global_y_m for p in d.grid.points]
        for k,v in dict(xmin=min(xs),xmax=max(xs),ymin=min(ys),ymax=max(ys)).items():self.grid_fields[k].setText(f'{v:g}')
        self.mark_dirty()
        self.note.setText('已复制扩散范围；风险网格尺寸仍由你独立确认。')
        self.range_source.setText('复制所选扩散结果计算域（不是整个基础区域）：'+rows[0].get('name',rows[0]['task']))
    def estimate(self):
        return GridEditorMixin.estimate(self)
    def generate(self):
        if not self.context:raise ValueError('请先选择区域。')
        v=self.grid_numbers();c=self.context
        # Grid generation needs only M1 geometry. Reading a large consequence
        # here blocked the UI; coordinate equivalence is checked during mapping.
        crs=json.dumps(c.crs,ensure_ascii=False,sort_keys=True)
        new=RiskGridConfig(grid_id=self.config.grid_id if self.config else uuid4().hex,revision=self.config.revision+1 if self.config else 1,
            project_id=self.host.session.document.workspace_id,region_id=c.region_id,region_version=c.version,crs_definition=crs,confirmed=True,**v)
        c.frame.local_to_pixel(new.xmin,new.ymin);c.frame.local_to_pixel(new.xmax,new.ymax)
        if self.config and all(getattr(self.config,k)==value for k,value in v.items()):
            self.estimate();self.map.draw();self.note.setText('网格设置未改变，复用当前网格及人口分配。')
            self.grid_feedback.setText(f'当前网格：X {new.dx:g} m × Y {new.dy:g} m，{new.count:,}格；尺寸未改变。');return
        if self.population and self.population_plan is None:self.legacy_population_stale=True
        self.config=new;self.batch_population_note.clear();self.map.set_data(c,new,targets=self.targets);self.show_population_object();self.capture();self.estimate()
        self.mark_dirty()
        self.grid_check.setChecked(True)
        self.grid_feedback.setText(f'已应用：X {new.dx:g} m × Y {new.dy:g} m，{new.count:,}格，第{new.revision}版。请保存风险设置。密集网格线仅作简化显示，计算使用全部单元。')
        self.note.setText(f'独立风险网格已生成：{new.count:,}单元。旧对象分配需重新确认；后果覆盖在检查时逐点核对。')
    def toggle_grid(self,value):self.map.show_grid=value;self.map.draw()
    def select_cell(self,pid):
        self.cell.setText('当前单元：'+pid)
        values,_=population_on_grid(self.config,self.population);n=values[pid];self.people.setText('' if n is None else f'{n:g}');self.people_unit.setCurrentIndex(0)
    def set_population(self):
        if not self.config or not self.map.selected:raise ValueError('请先生成网格并点选一个单元。')
        pid,x0,x1,y0,y1=next(c for c in self.config.cells() if c[0]==self.map.selected);n=float(self.people.text())
        if self.people_unit.currentIndex()==1:n*=(x1-x0)*(y1-y0)/1e6
        a=PopulationAtom(atom_id=f'manual:{self.config.grid_id}:{self.config.revision}:{pid}',region_id=self.config.region_id,region_version=self.config.region_version,
            xmin=x0,xmax=x1,ymin=y0,ymax=y1,people=n,basis=self.people_basis.text().strip(),source_id='user_spatial_population')
        candidates=replace_population_cell(self.config,self.population,a)
        population_on_grid(self.config,candidates);self.population=candidates;self.population_summary();self.capture();self.mark_dirty()
    def population_summary(self):
        return GridEditorMixin.population_summary(self)
    def inherit_population(self):
        if not self.config:raise ValueError('请先生成风险网格。')
        if QMessageBox.question(self,'人口空间映射','将采用基础资料最大同时人数，并按各已记录矩形范围内均匀密度映射。请确认该假设适用于本次筛查；已有重叠资料不会重复导入。')!=QMessageBox.StandardButton.Yes:return
        candidates=list(self.population);unsupported=[]
        for p in self.context.populations:
            if any(a.source_id==p.population_id for a in candidates):continue
            xs=[v.x_m for v in p.geometry.points];ys=[v.y_m for v in p.geometry.points]
            if p.geometry.shape!='rectangle' or not math.isclose(p.geometry.area_m2,(max(xs)-min(xs))*(max(ys)-min(ys))):unsupported.append(p.name);continue
            candidates.append(PopulationAtom(atom_id=p.population_id,region_id=self.config.region_id,region_version=self.config.region_version,xmin=min(xs),xmax=max(xs),ymin=min(ys),ymax=max(ys),people=p.maximum_people,basis='用户确认矩形内均匀分布；'+(p.data_source or '基础资料'),source_id=p.population_id))
        population_on_grid(self.config,candidates);self.population=candidates;self.population_summary();self.capture();self.mark_dirty()
        self.note.setText('已继承有依据的矩形人口资料。'+('这些非矩形范围暂未映射，不能作为已完整人口：'+ '、'.join(unsupported) if unsupported else '未覆盖位置保持未知。'))
    def population_template(self):
        path,_=QFileDialog.getSaveFileName(self,'人口范围表模板','','CSV (*.csv)')
        if path:
            with open(path,'w',encoding='utf-8-sig',newline='') as f:csv.writer(f).writerow(['标识','X下界_m','X上界_m','Y下界_m','Y上界_m','人数','依据'])
    def import_population(self):
        if not self.config:raise ValueError('请先生成风险网格。')
        path,_=QFileDialog.getOpenFileName(self,'导入人口范围表','','CSV (*.csv)')
        if not path:return
        candidates=list(self.population)
        with open(path,encoding='utf-8-sig',newline='') as f:
            for r in csv.DictReader(f):candidates.append(PopulationAtom(atom_id=r['标识'],region_id=self.config.region_id,region_version=self.config.region_version,
                xmin=float(r['X下界_m']),xmax=float(r['X上界_m']),ymin=float(r['Y下界_m']),ymax=float(r['Y上界_m']),people=float(r['人数']),basis=r['依据'],source_id=Path(path).name))
        population_on_grid(self.config,candidates);self.population=candidates;self.population_summary();self.capture();self.mark_dirty()
    def inherit_targets(self):
        if not self.context:raise ValueError('请选择区域。')
        self.read_targets();unmapped=[]
        from .risk_target_population import sync_targets
        self.context=self.reader.load(self.region.currentData())
        self.targets=sync_targets(self.context,self.targets)
        self.fill_targets();self.mark_dirty();self.note.setText('已继承点目标，请核对设施状态和分类依据；未按名称推断。'+('面目标未擅自用中心代替：'+'、'.join(unmapped) if unmapped else ''))
    def fill_targets(self):
        self.target_table.setRowCount(len(self.targets))
        for i,t in enumerate(self.targets):
            for j,v in enumerate((t.name,t.x_m,t.y_m,t.height_m)):self.target_table.setItem(i,j,item(v,False))
            category=QComboBox();category.addItems(CATEGORIES);category.setCurrentText(t.category or '');category.currentIndexChanged.connect(self.mark_dirty);self.target_table.setCellWidget(i,4,category)
            status=QComboBox();status.addItem('待确认',None);status.addItem('新建','new');status.addItem('在役','existing');status.setCurrentIndex(max(0,status.findData(t.facility_status)));status.currentIndexChanged.connect(self.mark_dirty);self.target_table.setCellWidget(i,5,status)
            self.target_table.setItem(i,6,item(t.basis))
            label={'included_no_repeat':'已含于人口，不重复增加','not_included_separate':'独立点人口，按原坐标计入','uncertain_confirm_later':'统计方式尚待确认'}.get(t.population_inclusion,'尚待确认')
            self.target_table.setItem(i,7,item(label+' · '+('人数未填' if t.population_count is None else f'{t.population_count:g}人'),False))
            linked=QComboBox();linked.addItem('请选择已包含对象',None)
            for obj in self.context.populations:linked.addItem(obj.name,obj.population_id)
            linked.setCurrentIndex(max(0,linked.findData(t.included_population_id)));linked.setEnabled(t.population_inclusion=='included_no_repeat');linked.currentIndexChanged.connect(self.mark_dirty);self.target_table.setCellWidget(i,8,linked)
    def read_targets(self):
        if self._loading:return
        for i,t in enumerate(self.targets):
            if i>=self.target_table.rowCount():continue
            self.targets[i]=t.model_copy(update=dict(category=self.target_table.cellWidget(i,4).currentText() or None,facility_status=self.target_table.cellWidget(i,5).currentData(),basis=self.target_table.item(i,6).text(),included_population_id=self.target_table.cellWidget(i,8).currentData()))
    def import_profile(self):
        path,_=QFileDialog.getOpenFileName(self,'选择已有已批准毒性风险配置（只读核验）','','已有风险输入 (*.json)')
        if not path:return
        from modules.module5_risk.phase2_contracts import RiskRequestV13
        data=json.loads(Path(path).read_text(encoding='utf-8'));r=RiskRequestV13.model_validate(data.get('base',data))
        if validate_risk_inputs_v13(r):raise ValueError('所选已有输入未通过原风险校验，不能当作已批准毒性配置。')
        rows=[s for s in r.scenarios if s.consequence_type=='toxic_dispersion' and s.selected_for_risk]
        if len(rows)!=1:raise ValueError('请选择明确包含一个已批准毒性配置的风险输入。')
        s=rows[0];effect=next(e for e in r.effects if e.effect_config_id==s.effect_config_id);exposure=next(e for e in r.exposures if e.exposure_config_id==s.exposure_config_id)
        self.profile=dict(effect=effect.model_dump(mode='json'),exposure=exposure.model_dump(mode='json'),sources=[v.model_dump(mode='json') for v in r.sources]);self.capture();self.mark_dirty();self.show_scenario(self._form_row);self.note.setText('已读取H₂S参数及适用范围；各场景暴露时间单独设置，仍需满足该适用范围。仅筛查，非正式合规结论。')
    def make_request(self):
        args=self.request_arguments()
        q=build_request(*args)
        problems=validate_risk_inputs_v14(q)
        if problems:
            if any(p.code=='spatial_domain_not_supported' for p in problems):raise ValueError('防护目标 → 评价高度：当前批准接口只支持地面0 m。请核对目标高度及上游发布，不将其他高度冒充地面结果。')
            raise ValueError('采用资料未通过校验，请查看消息并补充上游资料。\n'+'；'.join(p.message for p in problems))
        return q
    def request_arguments(self):
        if not any(r.get('selected') for r in self._rows):raise ValueError('请单选一个独立后果来源')
        if self.allocation_drafts:raise ValueError('人口对象存在尚未应用的手动编辑，请点击“应用手动调整”或“取消当前对象编辑”；输入已保留。')
        if self.legacy_population_stale and self.population_plan is None:raise ValueError('旧版人口对应的风险网格已修改，请核对基础人口对象并重新分配；旧记录保留，不自动迁移。')
        if not self.config:raise ValueError('风险网格：尚未生成并确认。')
        if any(v!=getattr(self.config,k) for k,v in self.grid_numbers().items()):raise ValueError('风险网格参数已修改，请点击“生成风险网格”后再检查。')
        self.context=self.reader.load(self.region.currentData())
        self.read_targets();self.sync_current_targets();self.fill_targets()
        self.refresh_population_objects()
        from copy import deepcopy
        return (self.host.trial_runs(),self.config,deepcopy(self.selected_rows()),tuple(self.population) if self.population_plan is None else (),tuple(self.targets),deepcopy(self.profile),self.population_plan)

    def sync_current_targets(self):
        from .risk_target_population import sync_targets
        from .population_sync import target_basis
        from .trial_service import utc
        latest=sync_targets(self.context,self.targets);by_id={t.target_id:t for t in latest}
        changed=[dict(action='target_updated' if t.target_id in by_id else 'target_removed',
                      object_id=t.target_id,name=t.name,previous_target=t.model_dump(mode='json'))
                 for t in self.targets if t.source_id and by_id.get(t.target_id)!=t]
        if changed:
            self.base_sync_history=getattr(self,'base_sync_history',[])+[dict(time=utc(),changes=changed)]
            self.dirty=True
            if [target_basis(t) for t in latest]!=[target_basis(t) for t in self.targets]:
                self.note.setText('敏感目标已更新：目标位置提取及目标评价需要更新；涉及人数或位置时需重新计算社会风险。已有浓度、超压、热辐射和个人风险空间场保留。')
        self.targets=latest
    def grid_numbers(self):
        values={};problems=[]
        for key,edit in self.grid_fields.items():
            try:
                value=float(edit.text())
                if not math.isfinite(value):raise ValueError()
                values[key]=value
            except ValueError:problems.append(self.grid_labels[key].text()+'：请填写有限数值。')
        if problems:raise ValueError('风险网格 → '+'；'.join(problems))
        return values
    def check(self):
        self.prepare(False)

    def prepare(self,calculate):
        if self._prepare or self._task:raise ValueError('已有风险检查或计算运行，请等待或取消。')
        args=self.request_arguments()
        from .risk_preparation import RiskPreparation
        worker=RiskPreparation(args);self._prepare=worker;self._prepare_jobs.append(worker)
        worker.owner=(str(self.host.session.path),self.key);worker.calculate=calculate;worker.cancel_requested=False
        self.progress.setValue(0);self.progress.setFormat('正在准备风险输入');self.cancel_button.setEnabled(True);self.run_button.setEnabled(False)
        # Bound QObject slots establish GUI-thread affinity. A Python closure can
        # run in the preparation thread and strand the next task's signal receiver.
        worker.progress.connect(self.preparation_progress,Qt.ConnectionType.QueuedConnection)
        worker.ready.connect(self.preparation_ready,Qt.ConnectionType.QueuedConnection)
        worker.failed.connect(self.preparation_failed,Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(self.preparation_finished,Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(worker.deleteLater);worker.start()

    def owns_preparation(self,worker):
        return worker is not None and self._prepare is worker and worker.owner==(str(self.host.session.path),self.key)

    def end_preparation(self):
        self._prepare=None;self.cancel_button.setEnabled(False);self.run_button.setEnabled(True)

    @Slot(str,int)
    def preparation_progress(self,text,value):
        if self.owns_preparation(self.sender()):self.progress.setValue(min(value,99));self.progress.setFormat(text+' · %p%')

    @Slot(object,object)
    def preparation_ready(self,q,missing):
        worker=self.sender()
        if not self.owns_preparation(worker):return
        self.end_preparation()
        if worker.cancel_requested or worker.isInterruptionRequested():self.progress.setValue(0);self.progress.setFormat('已取消');return
        self.config=getattr(q,'independent_grid',self.config)
        self._height_alignment=getattr(q,'height_alignment',())
        self.update_height_notice()
        text='检查通过；本次为所选场景筛查。' if not missing else '；'.join(missing)
        if getattr(q,'population_policy',None):
            from modules.module5_risk.social_population import population_account
            audit=population_account(q.independent_grid,q.population_plan,q.population_atoms,q.targets)[2]
            text+=f' 人口核对：区域已应用{audit["area_counted"]:g}人，独立点人口{audit["point_counted"]:g}人。'
            if audit['issues']:text+=' 社会风险具体缺项：'+'；'.join(audit['issues'])
        elif q.population_plan is not None:
            from modules.module5_risk.object_population import evaluate_plan
            _,audit=evaluate_plan(q.independent_grid,q.population_plan)
            if audit['issues']:text+=' 人口未完整，个人风险可独立计算；社会风险待完善。风险网格与人口 → '+'；'.join(audit['issues'])+'。'
        self.note.setText(text if len(text)<=160 else text[:157]+'…（详见消息）');self.note.setToolTip(text);self.host.session.notify(5,'risk_check',text);self.progress.setValue(100);self.progress.setFormat('检查完成')
        if worker.calculate:self.action(lambda:self.submit_request(q))

    @Slot(str)
    def preparation_failed(self,text):
        worker=self.sender()
        if self.owns_preparation(worker):
            self.end_preparation();self.progress.setValue(0);self.progress.setFormat('已取消' if worker.cancel_requested or worker.isInterruptionRequested() else '检查失败');self.note.setText(text);self.host.session.notify(5,'risk_check_failed',text)

    @Slot()
    def preparation_finished(self):
        worker=self.sender()
        if worker in self._prepare_jobs:self._prepare_jobs.remove(worker)
    def calculation_basis(self):
        from modules.module5_risk.builtin_h2s import DETAILS
        from PySide6.QtWidgets import QMessageBox
        alignment=getattr(self,'_height_alignment',())
        detail='\n\n高度及后果来源：\n'+json.dumps(alignment,ensure_ascii=False,indent=2) if alignment else ''
        QMessageBox.information(self,'风险计算依据',DETAILS+detail)

    def update_height_notice(self):
        audits=getattr(self,'_height_alignment',())
        h=self.config.height_m if self.config else 0
        if audits:
            if all('继承自所选' in a.get('height_basis','') for a in audits):
                text=f'评价高度：{h:g} m；继承自所选扩散结果。'
            elif any(a.get('queried_positions',0) for a in audits):
                text=f'评价高度：{h:g} m；已自动获取对应高度的扩散浓度。'
            else:text=f'评价高度：{h:g} m；已复用对应高度的扩散浓度。'
            if any(a.get('unknown_positions',0) for a in audits):text+='部分位置仍缺少有效后果，详见检查信息。'
        else:text=f'评价高度：{h:g} m；检查时自动核对并获取对应高度浓度。'
        self.height_notice.setText(text)
        self.height_summary.setText(text)

    def details(self):
        q=self.make_request();text='\n'.join(f'{s.scenario_id}：联合频率 {s.annual_frequency:g} 次/年' for s in q.base.scenarios)
        text+='\n'+'\n'.join(f'{e.scenario_id}：热暴露输入{e.input_time_s:g}s，有效{e.effective_time_s:g}s' for e in q.thermal_exposures)
        self.host.session.notify(5,'risk_sources',text);self.note.setText('采用资料详情已加入消息。');self.host.refresh()
    def open_wind_rose_risk(self):
        if self._prepare or self._task:raise ValueError('已有风险检查或计算运行，请等待或取消。')
        from .wind_rose_risk_dialog import WindRoseRiskDialog
        dialog=getattr(self,'_wind_rose_dialog',None)
        if dialog is None:
            dialog=WindRoseRiskDialog(self);self._wind_rose_dialog=dialog
        else:dialog.reload_sources()
        dialog.show();dialog.raise_();dialog.activateWindow()

    def wind_rose_vce_template(self,base_task):
        runs=self.host.trial_runs()
        for row in self._rows:
            if row.get('kind')!='vce' or row.get('state')!='succeeded':continue
            try:request=runs.request(row['task'])
            except (OSError,ValueError,KeyError):continue
            if request.get('metadata',{}).get('linked_task_id')==base_task and not request.get('metadata',{}).get('weather_case_id'):
                return row['task']
        return None

    def wind_rose_risk_inputs(self,base_task,kind):
        from .scenario_workspace import DEGADIS
        if kind=='vce' and self.host.trial_runs().request(base_task).get('model')==DEGADIS:
            raise ValueError('重气风玫瑰仅计算H₂S毒性风险，不调用VCE。')
        if kind not in ('toxic_dispersion','vce'):raise ValueError('请选择稳态有毒扩散或VCE。')
        if self.allocation_drafts:raise ValueError('人口对象存在尚未应用的手动编辑，请先应用或取消。')
        if not self.config:raise ValueError('请先生成并确认风险网格。')
        if any(v!=getattr(self.config,k) for k,v in self.grid_numbers().items()):raise ValueError('风险网格参数已修改，请先点击“生成风险网格”。')
        self.context=self.reader.load(self.region.currentData());self.read_targets();self.sync_current_targets();self.fill_targets();self.refresh_population_objects()
        source=next((r for r in self._rows if r['task']==base_task and r.get('kind')=='toxic_dispersion'),None)
        if source is None:raise ValueError('所选泄漏场景不再属于当前区域的有效结果。')
        template=None;row=source
        if kind=='vce':
            template=self.wind_rose_vce_template(base_task)
            if template is None:raise ValueError('请先完成与所选泄漏场景关联的VCE计算，并在事故场景与频率填写该分支参数。')
            row=next(r for r in self._rows if r['task']==template)
        from copy import deepcopy
        check=deepcopy(row);check.update(weather_probability=1.,wind_probability=1.)
        evaluate(check)
        if kind=='toxic_dispersion':check['exposure_s']=exposure_seconds(check.get('exposure_s'))
        elif kind!='vce':check['exposure_s']=number(check.get('exposure_s'),'exposure_s')
        self.save()
        risk_arguments=(self.config,tuple(self.population) if self.population_plan is None else (),tuple(self.targets),deepcopy(self.profile),self.population_plan)
        return dict(row=check,risk_arguments=risk_arguments,vce_template_task=template)
    def run(self):
        self.prepare(True)
    def submit_request(self,q):
        self.save();runs=self.host.trial_runs()
        if features.EVENT_OVERLAY:
            datasets={d.result_dataset_id:d for d in q.base.datasets}
            ledger=[dict(scenario_id=s.scenario_id,result_id=s.result_dataset_id,version=datasets[s.result_dataset_id].model_version,
                         frequency_source_id=s.frequency_source_id,probability_source_id=s.probability_source_id,
                         initial_frequency_a_inv=s.release_frequency_a_inv,annual_frequency_a_inv=s.annual_frequency,
                         included_factors=['initial_accident_frequency','weather','wind_direction','ignition_branch'],
                         frequency_policy=s.probability_definition,mapping_method=q.base.mapping_method,
                         evaluation_height_m=q.independent_grid.height_m) for s in q.base.scenarios]
        metadata=dict(name='风险筛查 · '+self.context.name,region_id=self.context.region_id,region_version=self.context.version)
        if features.EVENT_OVERLAY:metadata.update(event_frequency_ledger=ledger,ledger_version='event_frequency_ledger_v1')
        task=runs.submit('m5','risk_v14',q.model_dump(mode='json'),metadata=metadata)
        self._task=task;self.run_button.setEnabled(False);self.cancel_button.setEnabled(True);self.progress.setValue(0);self.progress.setFormat('正在准备输入');self.host.start_task(runs,task)
    def cancel(self):
        if self._prepare:self._prepare.cancel_requested=True;self._prepare.requestInterruption()
        for w in self.host.trial_workers:
            if w.task==self._task and self.host.owns_worker(w):w.requestInterruption()
        self.note.setText('已请求取消，等待当前工作单元安全结束。')
    def live_progress(self,worker,state):
        if worker.task!=self._task or not self.host.owns_worker(worker):return
        p=state.get('work_progress',{});p=p if isinstance(p,dict) else {}
        value=p.get('percent',self.progress.value())
        self.progress.setValue(min(99,max(0,value)));self.progress.setFormat(state.get('stage','正在汇总风险')+' · %p%')
    def finish_task(self,worker,result):
        if worker.task!=self._task or not self.host.owns_worker(worker):return
        self._task=None;self.run_button.setEnabled(True);self.cancel_button.setEnabled(False)
        state=result[1] if not isinstance(result,Exception) else dict(status='failed',message=str(result))
        ended=state['status'] in ('succeeded','partial');self.progress.setValue(100 if ended else 0)
        terminal=state.get('stage') or {'partial':'计算结束（存在未完成项）','cancelled':'已取消','failed':'计算失败'}.get(state['status'],'未完成')
        self.progress.setFormat(('100% · ' if ended else '')+terminal)
        self.progress.setToolTip(state.get('message','') or terminal)
        self.note.setText(state.get('message','')+('；当前输入已修改，结果对应计算时保存的输入。' if self.dirty else ''))
        if state['status'] in ('succeeded','partial','failed','cancelled'):
            self.host._m5_preferred_task=worker.task
            if features.NEW_LAYER_PERSISTENCE and self.data is not None:
                self.data.setdefault('result_display',{})['selected_task']=worker.task
                if not self.dirty:save_editor(self.host.session,self.data)
    def show_results(self):
        framework=self.host.results_framework
        page=framework.risk_results_page
        if page is not None and page.tabs.currentWidget() is page.saved_overlay:
            page.tabs.setCurrentIndex(0)
        self.host.navigate(6);framework.tabs.setCurrentIndex(3)
