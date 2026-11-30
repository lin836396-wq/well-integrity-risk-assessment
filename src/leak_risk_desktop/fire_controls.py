"""Focused M4 desktop controls; shared Worker/TrialRuns own computation."""
from dataclasses import asdict
import math
from uuid import uuid4
from PySide6.QtCore import Qt,QSettings
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (QComboBox,QLabel,QHBoxLayout,QPushButton,QDialog,QVBoxLayout,
    QListWidget,QListWidgetItem,QAbstractItemView,QTableWidgetItem,QProgressBar,QHeaderView,
    QToolButton,QWidget,QFormLayout,QLineEdit)
from .fire_adapter import (FireSources,FireSceneStore,AdoptedWell,ABSOLUTE_TEMPERATURES,
    temperatures_to_native,temperatures_to_display,well_trace,monitor_snapshot,
    monitor_ground_position_snapshot,point_grid)
from .scenario_sources import RegionSource,StationSource
from .trial_service import loads,raw
from .visual_theme import settings

# This remains the first-use desktop preference only; it is neither a model
# domain limit nor a standard-mandated limit.  The frozen linkage evaluates
# every inherited M3 cell, so users must opt in deliberately to larger jobs.
MAX_DESKTOP_VCE_LINK_CELLS = 10_000
VCE_LINK_CELL_LIMIT_KEY = "execution/vce_link_cell_limit"
GROUND_EVALUATION_HEIGHT_M = 0.0


def ground_monitor_status(height):
    """Return whether a saved monitor can be adopted by the current ground mode."""
    if isinstance(height,bool) or not isinstance(height,(int,float)):
        return False,'监测高度缺失或不是有效数值'
    value=float(height)
    if not math.isfinite(value):
        return False,'监测高度缺失或不是有效数值'
    if value!=GROUND_EVALUATION_HEIGHT_M:
        return False,f'监测高度为 {value:g} m，当前地面模式不支持'
    return True,'可用于当前地面模式'


def parse_vce_link_cell_limit(value) -> int:
    """Parse the desktop execution preference without coercing booleans/floats."""
    if isinstance(value, bool):
        raise ValueError('联动网格单元上限必须为有效正整数。')
    if isinstance(value, int):
        result=value
    elif isinstance(value, str) and value.strip().isdigit():
        result=int(value.strip())
    else:
        raise ValueError('联动网格单元上限必须为有效正整数。')
    if result<=0:
        raise ValueError('联动网格单元上限必须为有效正整数。')
    return result


def read_vce_link_cell_limit():
    """Return the stored raw value so an invalid preference is never hidden."""
    value=settings().value(VCE_LINK_CELL_LIMIT_KEY,None)
    return MAX_DESKTOP_VCE_LINK_CELLS if value is None else value


def write_vce_link_cell_limit(value) -> int:
    parsed=parse_vce_link_cell_limit(value)
    store=settings();store.setValue(VCE_LINK_CELL_LIMIT_KEY,parsed);store.sync()
    if store.status()!=QSettings.Status.NoError:
        raise OSError('联动网格单元上限保存失败，请检查桌面设置目录是否可写。')
    return parsed

class FireControls:
    def _vce_ground_mode(self):
        # Every consequence path currently exposed by FirePage publishes a
        # flat-ground field.  The frozen publisher rejects both an elevated
        # source and an elevated receptor for jet fire, fireball and VCE.
        return self.mode.currentData() in ('jet_fire','fireball','vce','steady_vce')

    def sync_source_height_mode(self):
        """Expose the frozen ground-field assumption without an editable lie."""
        if not hasattr(self,'editors') or 'source_z_m' not in self.editors:return
        mode=self.mode.currentData();editor=self.editors['source_z_m']
        labels={
            'jet_fire':'喷射源高度（m，地面场固定）',
            'fireball':'事故位置高度（m，地面场固定）',
            'vce':'等效中心高度（m，地面场固定）',
            'steady_vce':'等效中心高度（m，地面场固定）',
        }
        editor.setReadOnly(True)
        editor.setToolTip('当前二维地面效应模式固定采用0 m；该值不是海拔、M3有效源高或扩散评价高度。')
        self.field_labels['source_z_m'].setText(labels.get(mode,'源高度（m，地面场固定）'))
        if hasattr(self,'source_height_note'):
            self.source_height_note.setText(
                '火球中心高度由冻结模型按 H=D 计算；事故位置高度固定0 m，不继承扩散源高。'
                if mode=='fireball' else
                '当前源高度固定0 m；不继承M3有效源高，也不使用扩散单评价高度。')
        if not self._loading and not editor.text().strip():
            editor.setText(str(GROUND_EVALUATION_HEIGHT_M))

    def sync_evaluation_height_mode(self):
        """Apply the frozen publisher's ground-receptor restriction."""
        if not hasattr(self,'points') or self.points.columnCount()<5:return
        ground=self._vce_ground_mode()
        self.points.horizontalHeaderItem(4).setText('地面评价高度（m）' if ground else '评价高度（m）')
        if hasattr(self,'evaluation_note'):
            self.evaluation_note.setText(
                '地面效应评价点：手工添加或选入已保存监测点；至少一个有效点。当前仅支持地面0 m评价点，监测高度不会自动改写。'
                if ground else
                '效应评价点：手工添加或选入已保存监测点；当前模型的高度适用范围在检查场景和计算前核对。')
        for row in range(self.points.rowCount()):
            height=self.points.item(row,4);source=self.points.item(row,1)
            if height is None or source is None:continue
            flags=height.flags()
            height.setFlags(flags&~Qt.ItemFlag.ItemIsEditable if ground else flags|Qt.ItemFlag.ItemIsEditable)
            base=source.text().replace('（当前地面模式不支持）','')
            if ground:
                try:value=float(height.text())
                except (TypeError,ValueError):value=None
                supported,reason=ground_monitor_status(value)
                source.setText(base if supported else base+'（当前地面模式不支持）')
                source.setToolTip(reason);height.setToolTip('当前仅支持地面0 m评价点。' if supported else reason+'；请删除或替换该评价点。')
            else:
                source.setText(base);source.setToolTip('');height.setToolTip(height.text())

    def setup_vce_advanced(self,box):
        self.link_advanced_toggle=QToolButton()
        self.link_advanced_toggle.setText('高级选项')
        self.link_advanced_toggle.setCheckable(True)
        self.link_advanced_toggle.setChecked(False)
        self.link_advanced_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.link_advanced_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.link_advanced_panel=QWidget()
        advanced=QFormLayout(self.link_advanced_panel)
        advanced.setContentsMargins(18,4,4,8)
        self.linked_cell_count_display=QLineEdit('未选择稳态结果')
        self.linked_cell_count_display.setReadOnly(True)
        self.linked_cell_limit_edit=QLineEdit(str(read_vce_link_cell_limit()))
        self.linked_cell_limit_edit.setValidator(QIntValidator(1,2_147_483_647,self.linked_cell_limit_edit))
        self.linked_cell_limit_edit.setAccessibleName('联动网格单元上限')
        advanced.addRow('原域XY单元数',self.linked_cell_count_display)
        advanced.addRow('精细积分单元上限',self.linked_cell_limit_edit)
        explanation=QLabel('先对原域全部单元做全高度保守筛选；上限仅约束候选单元精算。不会自动调粗原网格。')
        explanation.setWordWrap(True);advanced.addRow('',explanation)
        self.link_advanced_panel.setVisible(False)
        box.addWidget(self.link_advanced_toggle);box.addWidget(self.link_advanced_panel)
        self.link_advanced_toggle.toggled.connect(self._toggle_link_advanced)
        self.linked_cell_limit_edit.editingFinished.connect(
            lambda:self.host.safe(self.save_vce_link_cell_limit))
        self.steady.currentIndexChanged.connect(self.update_linked_grid_count)

    def _toggle_link_advanced(self,checked):
        self.link_advanced_toggle.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
        self.link_advanced_panel.setVisible(bool(checked) and self.mode.currentData()=='steady_vce')

    def save_vce_link_cell_limit(self):
        value=write_vce_link_cell_limit(self.linked_cell_limit_edit.text())
        self.linked_cell_limit_edit.setText(str(value))
        if hasattr(self,'note'):
            self.note.setText(f'高级设置已保存：联动网格单元上限 {value:,}。此设置不改变原网格。')
        return value

    def vce_link_cell_limit(self) -> int:
        # Persist on task preparation too: clicking Start while the editor still
        # has focus must use and retain exactly the visible value.
        return write_vce_link_cell_limit(self.linked_cell_limit_edit.text())

    @staticmethod
    def linked_grid_cell_count(snapshot) -> int:
        from common.grid import deterministic_grid_axis
        x_count=deterministic_grid_axis(snapshot['domain_x_min_m'],snapshot['domain_x_max_m'],snapshot['grid_dx_m']).count-1
        y_count=deterministic_grid_axis(snapshot['domain_y_min_m'],snapshot['domain_y_max_m'],snapshot['grid_dy_m']).count-1
        return int(x_count*y_count)

    def update_linked_grid_count(self,*_):
        if not hasattr(self,'linked_cell_count_display'):
            return
        task=self.steady.currentData()
        if task is None:
            self.linked_cell_count_display.setText('未选择稳态结果')
            self.linked_cell_count_display.setToolTip('请选择已完成的稳态结果。')
            return
        try:
            request,_=self.host.trial_runs().read(task)
            count=self.linked_grid_cell_count(request['inputs'])
        except (KeyError,TypeError,ValueError,OSError) as error:
            self.linked_cell_count_display.setText('无法读取')
            self.linked_cell_count_display.setToolTip(str(error))
            return
        self.linked_cell_count_display.setText(f'{count:,}')
        self.linked_cell_count_display.setToolTip(f'所选稳态结果包含 {count:,} 个联动网格单元。')

    def setup_linked(self,box,form):
        self.sources=FireSources(self.host.session);self.scene_id=uuid4().hex;self.scene_revision=0
        self._native_extra={};self._loading=False;self._active_task=None;self._active_owner=None
        self.history=QComboBox();self.history.addItem('选择已保存火灾场景或历史计算输入',None)
        self.history_panel=QWidget();history_row=QHBoxLayout(self.history_panel);history_row.setContentsMargins(0,0,0,0);history_row.addWidget(QLabel('已保存输入'));history_row.addWidget(self.history,1)
        self.load_button=QPushButton('打开输入');self.load_button.clicked.connect(lambda:self.host.safe(self.open_history))
        history_row.addWidget(self.load_button);box.insertWidget(3,self.history_panel)
        self.well=QComboBox();self.well.setMaximumWidth(520)
        self.coordinate_note=QLabel('请选择井站；当前二维地面效应模式的源高度固定为0 m。')
        self.coordinate_note.setWordWrap(True);form.addRow('井站名称',self.well);form.addRow('',self.coordinate_note)
        self.source_height_note=QLabel();self.source_height_note.setWordWrap(True);form.addRow('',self.source_height_note)
        self.well.currentIndexChanged.connect(self.select_well);self.region.currentIndexChanged.connect(self.select_region)
        self.points.setColumnCount(5);self.points.setHorizontalHeaderLabels(['评价点名称','数据来源','X（m）','Y（m）','地面评价高度（m）'])
        self.points.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
        self.points.setColumnWidth(1,170)
        for column in (2,3,4):self.points.setColumnWidth(column,125)
        # Let Qt include the actual font, style margins and DPI in the header
        # section size; 125 logical pixels clipped the ground-height caption.
        header=self.points.horizontalHeader()
        for column in (1,2,3,4):header.setSectionResizeMode(column,QHeaderView.ResizeMode.ResizeToContents)
        header.setMinimumSectionSize(max(header.minimumSectionSize(),
            header.fontMetrics().horizontalAdvance('评价点名称')+24))
        self.points.horizontalHeaderItem(4).setToolTip('地面评价高度（m）')
        self.points.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.points.itemChanged.connect(self.point_changed)
        footer=getattr(self,'progress_layout',box)
        self.failure_detail=QLabel('');self.failure_detail.setObjectName('CalculationFailureDetail')
        self.failure_detail.setWordWrap(True);self.failure_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.failure_detail.setVisible(False);footer.addWidget(self.failure_detail)
        self.gas_actions=QWidget();gas_row=QHBoxLayout(self.gas_actions);gas_row.setContentsMargins(0,0,0,0)
        self.gas_diff_button=QPushButton('查看组分差异');self.gas_diff_button.clicked.connect(self.show_gas_difference)
        self.gas_analysis_button=QPushButton('前往气体扩散分析');self.gas_analysis_button.clicked.connect(lambda:self.host.navigate(3))
        gas_row.addWidget(self.gas_diff_button);gas_row.addWidget(self.gas_analysis_button);gas_row.addStretch(1)
        self.gas_actions.hide();footer.addWidget(self.gas_actions);self._gas_comparison=None
        self.stage=QLabel('尚未开始');self.stage.setObjectName('CalculationStage')
        self.stage.setWordWrap(False)
        self.stage.setMinimumHeight(self.stage.fontMetrics().height()+4)
        self.stage.setMaximumHeight(self.stage.fontMetrics().height()+8)
        footer.addWidget(self.stage)
        progress_row=QHBoxLayout();progress_row.setContentsMargins(0,0,0,0);progress_row.setSpacing(8)
        self.progress=QProgressBar();self.progress.setObjectName('CalculationProgress')
        self.progress.setMinimumHeight(24);self.progress.setMaximumHeight(30);progress_row.addWidget(self.progress,1)
        self.cancel_link_button=QPushButton('取消可燃云联动');self.cancel_link_button.setVisible(False)
        self.cancel_link_button.clicked.connect(self.cancel_link);progress_row.addWidget(self.cancel_link_button)
        footer.addLayout(progress_row)
        self._set_progress('尚未开始',0);self._wire_coordinate_edits();self.sync_source_height_mode();self.sync_evaluation_height_mode()
    def _wire_coordinate_edits(self):
        for key in ('source_x_m','source_y_m','source_z_m'):
            if key in self.editors:self.editors[key].textChanged.connect(self.coordinate_changed)
    def select_region(self):
        if self._loading:return
        region=self.region.currentData();self.well.blockSignals(True);self.well.clear();self.well.addItem('请选择井站',None)
        if region is not None:
            for well in self.sources.stations(region):self.well.addItem(well.name,well)
        if self.mode.currentData()=='steady_vce' and self.well.count()==2:self.well.setCurrentIndex(1)
        self.well.blockSignals(False);self.coordinate_note.setText('请选择井站；当前二维地面效应模式的源高度固定为0 m。')
        self.refresh_steady_sources(clear_selection=True)
        # Existing evaluation snapshots are deliberately not resynchronised.

    def refresh_steady_sources(self,clear_selection=False):
        """Refresh by scenario identity, never restore an old task by index."""
        if not self.host.session.path:return
        from .trial_service import STEADY
        if clear_selection:self._steady_explicit_empty=False
        task=None if clear_selection else self.steady.currentData()
        region=self.region.currentData();runs=self.host.trial_runs();sid=None
        if task:
            try:sid=runs.request(task)['inputs']['scenario_id']
            except (OSError,ValueError,KeyError):pass
        from .vce_source import current_sources
        choices=current_sources(self.host.session,runs,region,self.well.currentData())
        self._steady_comparisons={x['task']:x.get('comparison') for x in choices}
        reasons=[x['issue'] for x in choices if x['issue']]
        self.steady.blockSignals(True)
        try:
            self.steady.clear()
            index=-1
            for i,row in enumerate(choices):
                comparison=row.get('comparison')
                suffix='（'+(comparison.label if comparison and comparison.status!='compatible' else row['issue'])+'）' if row['issue'] else ''
                self.steady.addItem(row['name']+'｜稳态高斯 · '+row['scenario_id'][-8:]+suffix,row['task'])
                self.steady.setItemData(i,f"任务 {row['task']}；场景第{row['request']['inputs']['scenario_version']}版；{row['request']['created_at']}",Qt.ItemDataRole.ToolTipRole)
                if row['scenario_id']==sid:index=i
            if index<0 and not sid:index=0 if len(choices)==1 and not getattr(self,'_steady_explicit_empty',False) else -1
            self.steady.setCurrentIndex(index)
        finally:self.steady.blockSignals(False)
        self._steady_source_reason=('存在多条同区域已完成稳态结果，请在“继承的稳态计算结果”中选择具体记录。' if len(choices)>1 else
            '；'.join(dict.fromkeys(reasons)) if reasons else
            '当前项目尚无已完成的同区域稳态计算，请前往气体扩散分析完成计算。' if not choices else '')
        self.steady.setToolTip(self._steady_source_reason or ('唯一匹配结果，已自动选中：'+self.steady.currentText()))
        self.update_linked_grid_count()
        self.update_gas_compatibility_notice()
        self.sync_composition_summary()

    def update_gas_compatibility_notice(self):
        comparison=getattr(self,'_steady_comparisons',{}).get(self.steady.currentData()) if self.mode.currentData()=='steady_vce' else None
        if comparison and comparison.status!='compatible':
            self.show_gas_compatibility(comparison)
        elif getattr(self,'_gas_comparison',None) is not None:
            self._gas_comparison=None;self.gas_actions.hide();self.failure_detail.clear();self.failure_detail.hide()
            self._set_progress('来源核对通过，尚未重新计算',0)

    def show_gas_compatibility(self,comparison):
        self._gas_comparison=comparison
        text=comparison.message
        if comparison.status=='mismatch':
            text=text.split('\n')[0]+'\n'+'；'.join(comparison.differences[:2])
            if len(comparison.differences)>2:text+=f'；共{len(comparison.differences)}项差异，详见下方。'
        self.failure_detail.setText(text);self.failure_detail.show();self.gas_actions.show()
        self.note.setText('');self._set_progress('当前来源不可用于VCE计算',0)
        self.host.clear_current_error(4)

    def show_gas_difference(self):
        comparison=getattr(self,'_gas_comparison',None)
        if comparison is None:return
        from PySide6.QtWidgets import QTextEdit
        dialog=QDialog(self);dialog.setWindowTitle('天然气组分核对');dialog.resize(760,520);box=QVBoxLayout(dialog)
        view=QTextEdit();view.setReadOnly(True)
        lines=[comparison.message,'','来源：'+comparison.provenance,'未自动归一化；组成绝对容差1e-8 mol%；摩尔质量绝对容差1e-12 kg/mol。',
               '组分 | 当前mol% | 历史mol% | 当前/历史 kg/mol']
        a={x['component_id']:x for x in (comparison.current or {}).get('components',[])}
        b={x['component_id']:x for x in (comparison.historical or {}).get('components',[])}
        for code in sorted(a.keys()|b.keys()):
            x=a.get(code,{});y=b.get(code,{})
            lines.append(f"{code} | {x.get('mol_percent',0):.12g} | {y.get('mol_percent',0):.12g} | {x.get('molar_mass_kg_mol','—')} / {y.get('molar_mass_kg_mol','—')}")
        view.setPlainText('\n'.join(lines));box.addWidget(view)
        close=QPushButton('关闭');close.clicked.connect(dialog.accept);box.addWidget(close);dialog.exec()

    def steady_selection_changed(self):
        self.sync_composition_summary()
        if hasattr(self,'gas_actions'):self.update_gas_compatibility_notice()
        if not getattr(self,'_loading',True):
            self._steady_explicit_empty=self.steady.currentData() is None
            if hasattr(self,'center_notice'):
                self.center_notice.setText('稳态来源已变化，请读取/刷新可燃云候选；当前中心不会静默改写。')
    def select_well(self):
        if self._loading:return
        self._composition_snapshot=None;self._composition_unresolved=False
        self.sync_composition_summary()
        if self.mode.currentData()=='jet_fire':
            self._jet_gas_id=None
            self.sync_jet_gas()
        elif self.mode.currentData()=='fireball':
            self._fireball_gas_id=None
            self.sync_material_summary()
        well=self.well.currentData()
        if well is None:return
        if self.mode.currentData() in ('vce','steady_vce'):
            self.coordinate_note.setText('已关联井站；等效爆炸中心由下方单独指定，不自动继承井站位置。')
            self.refresh_steady_sources()
            return
        self.editors['source_x_m'].setText(str(well.x_m))
        self.editors['source_y_m'].setText(str(well.y_m))
        # M1 ground elevation is not a consequence source height.  The current
        # frozen ground-field publisher supports only source_z=0.
        self.editors['source_z_m'].setText(str(GROUND_EVALUATION_HEIGHT_M))
        self.coordinate_changed()
    def sync_jet_gas(self):
        if self.mode.currentData()!='jet_fire':return
        from .jet_fuel import resolve_gas
        try:
            record=resolve_gas(self.host.session,self.region.currentData(),self.well.currentData(),
                               getattr(self,'_jet_gas_id',None))
        except (ValueError,OSError) as error:
            for key in ('ch4_mole_percent','h2s_mole_percent'):
                self.editors[key].clear();self.editors[key].setToolTip(str(error))
            return
        self._jet_gas_id=record.composition_id
        self.sync_material_summary(record)
        for key,code in (('ch4_mole_percent','C1'),('h2s_mole_percent','H2S')):
            self.editors[key].setText(str(record.adopted_mol_percent[code]))
            self.editors[key].setToolTip(f'继承：{record.name} · 第{record.version}版；自动CT依据见检查场景后的消息。')
    def coordinate_changed(self):
        if self._loading or not hasattr(self,'well'):return
        self.center_coordinate_edited()
        if self.mode.currentData() in ('vce','steady_vce'):return
        well=self.well.currentData()
        if well is None:return
        try:adjusted=any(float(self.editors[k].text())!=v for k,v in (('source_x_m',well.x_m),('source_y_m',well.y_m)))
        except ValueError:adjusted=True
        suffix=('火球中心高度由模型按H=D计算。' if self.mode.currentData()=='fireball' else
                '源高度固定0 m，不继承M3有效源高或扩散评价高度。')
        self.coordinate_note.setText(('坐标已调整；' if adjusted else '已继承井站X/Y；')+suffix+' 模块1资料不变。')
    def add_point(self,snapshot=None):
        index=self.points.rowCount()
        if snapshot is None:
            snapshot=dict(point_id='manual-'+uuid4().hex,name=f'临时评价点{index+1}',source='手工添加',
                          original_xyz_m=None,final_xyz_m=[None,None,GROUND_EVALUATION_HEIGHT_M if self._vce_ground_mode() else None])
        existing={self.points.item(i,0).data(Qt.ItemDataRole.UserRole).get('monitor_id') for i in range(index)}
        if snapshot.get('monitor_id') in existing and snapshot.get('monitor_id'):
            self.note.setText(f'“{snapshot["name"]}”已在评价点表中，未重复添加。')
            return False
        final=snapshot.get('final_xyz_m') or []
        if len(final)>=3 and all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(float(v)) for v in final):
            duplicate=None
            for row in range(index):
                current=self.points.item(row,0).data(Qt.ItemDataRole.UserRole).get('final_xyz_m') or []
                current_valid=(len(current)>=3 and all(isinstance(v,(int,float)) and not isinstance(v,bool) and
                               math.isfinite(float(v)) for v in current))
                if current_valid and tuple(float(v) for v in current)==tuple(float(v) for v in final):
                    duplicate=self.points.item(row,0).text();break
            if duplicate:
                self.note.setText(f'该位置已存在评价点“{duplicate}”，未重复添加。')
                return False
        self.points.blockSignals(True);self.points.insertRow(index)
        name=QTableWidgetItem(snapshot['name']);name.setData(Qt.ItemDataRole.UserRole,dict(snapshot));self.points.setItem(index,0,name)
        final_xyz=list(snapshot['final_xyz_m'])
        height=final_xyz[2] if len(final_xyz)>2 else None
        ground=self._vce_ground_mode();supported,reason=ground_monitor_status(height)
        source_text=snapshot['source'] if not ground or supported else snapshot['source']+'（当前地面模式不支持）'
        source=QTableWidgetItem(source_text);source.setFlags(source.flags()&~Qt.ItemFlag.ItemIsEditable)
        source.setToolTip(reason);self.points.setItem(index,1,source)
        for column,value in enumerate(final_xyz,2):
            cell=QTableWidgetItem('' if value is None else str(value));cell.setToolTip(cell.text())
            if column==4 and ground:
                cell.setFlags(cell.flags()&~Qt.ItemFlag.ItemIsEditable)
                cell.setToolTip('当前仅支持地面0 m评价点。' if supported else reason+'；请删除或替换该评价点。')
            self.points.setItem(index,column,cell)
        self.points.blockSignals(False)
        if hasattr(self,'_invalidate_scene_check'):self._invalidate_scene_check()
        return True
    def point_changed(self,item):
        if hasattr(self,'_invalidate_scene_check'):self._invalidate_scene_check()
        if item.column() not in (0,2,3):return
        row=item.row();name=self.points.item(row,0);snap=name.data(Qt.ItemDataRole.UserRole)
        if not snap.get('monitor_id'):return
        current=[]
        for c in (2,3,4):
            try:current.append(float(self.points.item(row,c).text()))
            except ValueError:current.append(None)
        self.points.blockSignals(True)
        if snap.get('ground_position_adoption'):
            adjusted=current[:2]!=snap['original_xyz_m'][:2] or name.text()!=snap['name']
            source_text='监测点平面位置（已调整）' if adjusted else snap['source']
        else:
            source_text='基础数据（已调整）' if current!=snap['original_xyz_m'] or name.text()!=snap['name'] else '基础数据'
        supported,reason=ground_monitor_status(current[2])
        if self._vce_ground_mode() and not supported:source_text+='（当前地面模式不支持）'
        self.points.item(row,1).setText(source_text);self.points.item(row,1).setToolTip(reason)
        self.points.blockSignals(False)
    def delete_points(self):
        for row in sorted({item.row() for item in self.points.selectedItems()},reverse=True):self.points.removeRow(row)
        if hasattr(self,'_invalidate_scene_check'):self._invalidate_scene_check()
    def choose_monitors(self):
        region=self.region.currentData()
        if region is None:raise ValueError('请先选择当前项目区域。')
        records=self.sources.points(region)
        if not records:raise ValueError('当前区域尚无已保存监测点，请到基础数据管理添加。')
        dialog=QDialog(self);dialog.setWindowTitle('从监测点选择');dialog.resize(600,360);box=QVBoxLayout(dialog)
        ground=self._vce_ground_mode()
        instruction=QLabel(('当前计算采用地面0 m评价；使用监测点平面位置创建地面评价点，原监测高度保持不变。' if ground else
            '采用已保存坐标和高度；本次场景可调整，不修改基础资料。'))
        instruction.setWordWrap(True);box.addWidget(instruction)
        feedback=QLabel('');feedback.setWordWrap(True);box.addWidget(feedback)
        listing=QListWidget();listing.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        for record in records:
            supported,reason=ground_monitor_status(record.height_m)
            valid_xy=all(isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(float(value))
                         for value in (record.x_m,record.y_m))
            valid_numeric=isinstance(record.height_m,(int,float)) and not isinstance(record.height_m,bool) and math.isfinite(float(record.height_m))
            height_text=f'{float(record.height_m):g} m' if valid_numeric else '无效'
            suffix=('' if not ground or supported else '　可采用平面位置另建0 m地面评价点')
            if not valid_xy:suffix='　坐标无效，不能采用'
            x_text=f'{float(record.x_m):g}' if isinstance(record.x_m,(int,float)) and not isinstance(record.x_m,bool) and math.isfinite(float(record.x_m)) else '无效'
            y_text=f'{float(record.y_m):g}' if isinstance(record.y_m,(int,float)) and not isinstance(record.y_m,bool) and math.isfinite(float(record.y_m)) else '无效'
            item=QListWidgetItem(f'{record.name}　X {x_text} m　Y {y_text} m　高度 {height_text}{suffix}')
            item.setData(Qt.ItemDataRole.UserRole,record);listing.addItem(item)
            item.setToolTip(('可直接选入0 m地面点。' if supported else reason+'；可显式采用其平面位置。') if valid_xy else '监测点X/Y坐标缺失或非法。')
            if not valid_xy:item.setFlags(item.flags()&~Qt.ItemFlag.ItemIsSelectable&~Qt.ItemFlag.ItemIsEnabled)
        box.addWidget(listing);row=QHBoxLayout()
        def accept_as(mode):
            selected=listing.selectedItems()
            if not selected:feedback.setText('请先选择至少一个坐标有效的监测点。');return
            if mode=='direct' and ground:
                unsupported=[item.data(Qt.ItemDataRole.UserRole).name for item in selected
                             if not ground_monitor_status(item.data(Qt.ItemDataRole.UserRole).height_m)[0]]
                if unsupported:
                    feedback.setText('以下监测点不是0 m，不能直接选入：'+'、'.join(unsupported)+'。可使用“采用平面位置建立地面评价点”。');return
            dialog.setProperty('adoptionMode',mode);dialog.accept()
        ok=QPushButton('加入0 m监测点' if ground else '加入评价点');ok.clicked.connect(lambda:accept_as('direct'))
        projected=QPushButton('采用平面位置建立地面评价点');projected.setVisible(ground);projected.clicked.connect(lambda:accept_as('ground_position'))
        cancel=QPushButton('取消');cancel.clicked.connect(dialog.reject)
        row.addWidget(ok);row.addWidget(projected);row.addWidget(cancel);box.addLayout(row)
        if dialog.exec()==QDialog.DialogCode.Accepted:
            mode=dialog.property('adoptionMode') or 'direct';added=0;duplicates=0
            for item in listing.selectedItems():
                record=item.data(Qt.ItemDataRole.UserRole)
                snapshot=(monitor_ground_position_snapshot(record,region,self.host.session.document.workspace_id)
                          if mode=='ground_position' else monitor_snapshot(record,region,self.host.session.document.workspace_id))
                if self.add_point(snapshot):added+=1
                else:duplicates+=1
            if added:
                action='已按监测点平面位置建立地面评价点' if mode=='ground_position' else '已加入评价点'
                self.note.setText(f'{action} {added} 个；原监测资料未修改。'+(f' 另有 {duplicates} 个重复位置未添加。' if duplicates else ''))
    def point_rows(self):
        result=[]
        for i in range(self.points.rowCount()):
            row=dict(self.points.item(i,0).data(Qt.ItemDataRole.UserRole));row['name']=self.points.item(i,0).text().strip() or f'临时评价点{i+1}'
            row['final_xyz_m']=[self._number(self.points.item(i,c),f'评价点{row["name"]} '+self.points.horizontalHeaderItem(c).text()) for c in (2,3,4)]
            result.append(row)
        return result
    def reload_linked(self):
        if not self.host.session.document:return
        try:
            old_key=self.sources.key;self.sources.ensure();sources_changed=old_key!=self.sources.key
            old=self.region.currentData();identity=(old.aggregate_id,old.version,old.content_sha256) if old else None
            adopted=self.well.currentData()
            self.region.blockSignals(True);self.region.clear()
            for region in self.sources.regions:self.region.addItem(region.name+' · 第'+str(region.version)+'版',region)
            for i in range(self.region.count()):
                r=self.region.itemData(i)
                if (r.aggregate_id,r.version,r.content_sha256)==identity:self.region.setCurrentIndex(i);break
            else:
                if old is not None:
                    self.region.addItem(old.name+'（当前采用资料）',old);self.region.setCurrentIndex(self.region.count()-1)
            self.region.blockSignals(False)
            if self.well.count()==0 or identity is None:self.select_region()
            elif sources_changed:
                # Refresh choices, never silently replace the adopted input
                # snapshot or edited coordinates when M1 changes.
                self.select_region()
                if adopted is not None:
                    self.well.blockSignals(True)
                    self.well.addItem(adopted.name+'（当前采用快照）',adopted)
                    self.well.setCurrentIndex(self.well.count()-1)
                    self.well.blockSignals(False)
                    self.coordinate_note.setText('基础资料已更新；当前输入保留原采用快照，重新选择井站才更新坐标。')
            self.refresh_history(self.host.trial_runs())
            self.refresh_steady_sources()
        except (ValueError,OSError) as error:self.steady.blockSignals(False);self.note.setText(str(error))
    def refresh_history(self,runs=None):
        self.history.clear();self.history.addItem('选择已保存火灾场景或历史计算输入',None)
        for ref,item in FireSceneStore(self.host.session).items():
            if item['model']!=self.mode.currentData():continue
            self.history.addItem(item['metadata']['name']+f' · 第{item["revision"]}次保存',('scene',ref))
        if runs:
            for task,request,state in runs.list():
                if request.get('kind') in ('m4','link'):
                    if request.get('model')!=self.mode.currentData():continue
                    self.history.addItem(request.get('metadata',{}).get('name','历史输入')+' · '+request['created_at'][:19]+' · '+task[:8],('task',task))
    def open_history(self):
        selected=self.history.currentData()
        if selected is None:return
        kind,ref=selected
        if kind=='scene':body=FireSceneStore(self.host.session).load(ref)
        else:
            request,_=self.host.trial_runs().read(ref)
            if request['kind']=='link':
                # Early linked records did not persist a selected task ID.
                # Resolve only the exact immutable M3 snapshot/result pair,
                # using the same identity checks as the existing field reader.
                if not request['metadata'].get('linked_task_id'):
                    from .vce_field import VceFieldStore
                    from .trial_service import loads
                    runs=self.host.trial_runs();native=loads((runs.root/ref/'result.json').read_text(encoding='utf-8'))
                    source=VceFieldStore(runs)._linked_source_task(request,native['summary'])
                    request=dict(request,metadata=dict(request['metadata'],linked_task_id=source))
                options=request['options'];inputs={key:options['explosion_'+key] for key in ('source_x_m','source_y_m','source_z_m')}
                inputs['r0']=options['r0']
                if 'overpressure_thresholds' in options:inputs['overpressure_thresholds']=options['overpressure_thresholds']
                body=dict(scene_id=request['inputs']['snapshot']['scenario_id'],revision=0,model='steady_vce',inputs=inputs,
                    options={'linked_cell_limit':request['metadata'].get('linked_cell_limit',10000)},metadata=request['metadata'])
            else:body=dict(scene_id=request['inputs']['scenario_id'],revision=0,**{key:request[key] for key in ('model','inputs','options','metadata')})
        if self.mode.currentData() in ('vce','steady_vce') and body['model']!=self.mode.currentData():
            raise ValueError('该输入属于其他后果类型，不能载入当前VCE事故。')
        self.load_body(body)
    def material_source_changed(self):
        if getattr(self,'_loading',True):return
        self._fireball_gas_id=None
        self._native_extra.pop('fuel_composition',None)
        # Never carry heat/mass properties from LPG into a station-gas material.
        for key in ('fuel_name','participating_mass_kg','heat_of_combustion_kj_kg','vaporization_heat_kj_kg','liquid_cp_kj_kg_k'):
            self.editors[key].clear()
        self.editors['fuel_property_basis'].setText('用户手工输入，未提供外部物性依据')
        self.sync_material_summary()
        self.note.setText('物料来源已改变，请重新填写参与质量和该物料的热物性；没有从另一种物料沿用数值。')

    def sync_material_summary(self,record=None):
        self.sync_composition_summary()
        if hasattr(self,'fuel_summary'):
            self.fuel_summary.setText('燃烧热、参与质量和液相物性必须采用同一物料基准；气相组成不能推算汽化热和液相比热。' if self.mode.currentData() in ('jet_fire','fireball') else '')

    def load_body(self,body):
        self.stash_editor();self.host.clear_current_error(4)
        native=body['inputs'];mode=body['model']
        expected={'jet_fire':'m4_jet_fire_input_v1.0','fireball':'m4_fireball_input_v1.0','vce':'m4_vce_input_v1.0'}
        allowed=(expected.get(mode),expected.get(mode,'').replace('v1.0','v1.1')) if mode in ('jet_fire','fireball') else (expected.get(mode),)
        if mode!='steady_vce' and native.get('input_schema_version') not in allowed:raise ValueError('历史温度输入版本无法确认，停止读取，不猜测温标。')
        self._loading=True
        try:
            self.mode.setCurrentIndex(self.mode.findData(mode));self._native_extra=dict(native)
            self._native_extra.pop('fuel_molar_coefficient',None)
            self._jet_gas_id=body['metadata'].get('jet_fuel_stoichiometry',{}).get('composition_id')
            self._fireball_gas_id=(native.get('fuel_composition') or {}).get('composition_id')
            self.restore_composition(self.recover_historical_composition(body))
            self.name.setText(body['metadata']['name']);self.scene_id=body['scene_id'];self.scene_revision=body.get('revision',0)
            shown=temperatures_to_display(native)
            for k,editor in self.editors.items():
                value=shown.get(k,self.cls.model_fields[k].default)
                if isinstance(editor,QComboBox):editor.setCurrentIndex(editor.findData(value))
                else:editor.setText('' if value is None else str(value))
            if hasattr(self,'_sync_jet_azimuth'):self._sync_jet_azimuth()
            meta=body['metadata'];wanted=(meta.get('region_id'),meta.get('region_version'));match=-1
            for i in range(self.region.count()):
                r=self.region.itemData(i)
                if (r.aggregate_id,r.version)==wanted:match=i;break
            if match==-1 and meta.get('region_snapshot'):
                data=dict(meta['region_snapshot']);data['stations']=tuple(StationSource(**s) for s in data['stations'])
                self.region.addItem(data['name']+'（历史资料快照）',RegionSource(**data));match=self.region.count()-1
            self.region.setCurrentIndex(match);self.well.clear();self.well.addItem('历史手工坐标',None)
            trace=meta.get('well_adoption')
            if trace:
                well=AdoptedWell(trace['station_id'],trace['station_name'],*trace['original_xyz_m'][:2],trace['coordinate_id'],trace['coordinate_version'],trace['base_record_version'],trace['base_record_sha256'],trace.get('ground_elevation_m'))
                self.well.addItem(well.name+'（已保存快照）',well);self.well.setCurrentIndex(1)
            self.points.setRowCount(0);rows=meta.get('evaluation_points')
            if rows is None:
                rows=[dict(point_id=p['point_id'],name=f'历史评价点{i+1}',source='历史手工点',original_xyz_m=None,
                    final_xyz_m=[p['global_x_m'],p['global_y_m'],p['evaluation_height_m']]) for i,p in enumerate((body.get('options') or {}).get('grid',{}).get('points',[]))]
            for row in rows:self.add_point(row)
            if mode=='steady_vce':
                self.refresh_steady_sources()
                linked_task=meta.get('linked_task_id')
                if linked_task is not None:
                    selected=self.steady.findData(linked_task)
                    if selected<0:self.steady.addItem('历史稳态来源（待核对）',linked_task);selected=self.steady.count()-1
                    self.steady.setCurrentIndex(selected)
                saved_limit=(body.get('options') or {}).get('linked_cell_limit')
                if saved_limit not in (None,''):self.linked_cell_limit_edit.setText(str(saved_limit))
            self.coordinate_note.setText('历史手工坐标；未推测井站。' if not trace else '采用保存时的井站坐标快照；基础资料修改不会自动覆盖。')
            self.sync_source_height_mode();self.sync_evaluation_height_mode()
            self.restore_center(meta.get('equivalent_center'))
            unsupported=[]
            for row in range(self.points.rowCount()):
                cell=self.points.item(row,4)
                try:height=float(cell.text())
                except (TypeError,ValueError):height=None
                ok,_=ground_monitor_status(height)
                if not ok:unsupported.append(self.points.item(row,0).text())
            source_height=native.get('source_z_m')
            source_unsupported=not isinstance(source_height,(int,float)) or isinstance(source_height,bool) or not math.isfinite(float(source_height)) or float(source_height)!=0.0
            if source_unsupported:
                self.note.setText('已读取历史输入；保存的源高度不适用于当前二维地面效应模式。原值已保留；重新选择井站将采用0 m，另存后方可计算。')
            elif self._vce_ground_mode() and unsupported:
                self.note.setText('已读取保存输入；以下评价点不适用于当前地面模式：'+'、'.join(unsupported)+'。原高度已保留，请删除或替换后再计算。')
            else:
                self.note.setText('已读取保存输入；温度显示为℃，评价点继续使用保存时的坐标快照。')
        finally:self._loading=False
        self.sync_material_summary()
    def prepare_body(self,*,for_calculation=True):
        from .scenario_workspace import dumps
        self.sync_current_base_inputs()
        if not self.name.text().strip():raise ValueError('事故名称：请填写。')
        region=self.region.currentData();owner=self.host.session.document.workspace_id
        if region is None:raise ValueError('所属区域：请选择当前项目的已保存区域。')
        mode=self.mode.currentData();ui={}
        for key,editor in self.editors.items():
            if mode=='jet_fire' and key in ('ch4_mole_percent','h2s_mole_percent'):continue
            if isinstance(editor,QComboBox):ui[key]=editor.currentData()
            elif key in ('fuel_name','fuel_property_basis'):ui[key]=editor.text().strip()
            else:
                field=self.cls.model_fields[key]
                ui[key]=self._number(editor,self.field_labels[key].text(),integer=key=='r0',optional=not field.is_required() and field.default is None)
        if mode=='jet_fire' and ui.get('jet_direction')=='vertical':
            # Vertical physics has no horizontal azimuth.  Never let a value
            # left by another mode leak through a saved historical snapshot.
            ui['jet_azimuth_deg_clockwise_from_positive_y']=None
        values,temps=temperatures_to_native(ui);xyz=[values[k] for k in ('source_x_m','source_y_m','source_z_m')]
        adoption=well_trace(self.well.currentData(),region,xyz,owner)
        meta=dict(name=self.name.text().strip(),region_id=region.aggregate_id,region_version=region.version,crs=dumps(region.coordinate_system),
            region_snapshot=asdict(region),well_adoption=adoption,temperature_inputs=temps,scene_id=self.scene_id,scene_revision=self.scene_revision)
        if mode in ('vce','steady_vce'):meta['equivalent_center']=self.center_metadata(xyz,for_calculation=for_calculation)
        if mode=='steady_vce':
            if for_calculation:
                raise ValueError('稳态可燃云联动请使用当前联动计算入口。')
            rows=self.point_rows();meta['evaluation_points']=rows
            meta['linked_task_id']=self.steady.currentData()
            return dict(scene_id=self.scene_id,revision=self.scene_revision,model=mode,inputs=values,
                options={'linked_cell_limit':self.linked_cell_limit_edit.text()},metadata=meta)
        native_values=dict(self._native_extra);native_values.update(values,scenario_id=self.scene_id)
        composition=self.effective_composition()
        meta['composition_source']=composition
        record=self.composition_record(composition)
        if mode=='jet_fire':
            from .jet_fuel import assemble_jet_fuel
            native_values,meta['jet_fuel_stoichiometry']=assemble_jet_fuel(native_values,record)
            for key in ('ch4_mole_percent','h2s_mole_percent'):
                editor=self.editors[key];blocked=editor.blockSignals(True)
                try:editor.setText(str(native_values[key]))
                finally:editor.blockSignals(blocked)
        if mode=='fireball':
            from .jet_fuel import composition_snapshot
            native_values.update(input_schema_version='m4_fireball_input_v1.1',
                fuel_source='custom_composition' if composition['source_mode']=='custom_composition' else 'station_gas',
                fuel_composition=composition_snapshot(record).model_dump(mode='json'),fuel_name=record.name)
            meta['fuel_material']={'source':composition['source_mode'],'composition':native_values['fuel_composition'],
                'property_basis':native_values['fuel_property_basis'],'mass_basis':'whole selected material',
                'properties_automatically_inferred':False}
        if mode=='vce':native_values.update(explosion_source_id=self.scene_id,vs_method='direct_input')
        try:native=self.cls.model_validate(native_values)
        except Exception as error:
            from pydantic import ValidationError
            if not isinstance(error,ValidationError):raise
            issues=[]
            for e in error.errors():
                key=(e.get('ctx') or {}).get('field') or str(e['loc'][-1] if e['loc'] else '')
                field=self.field_labels.get(key);name=field.text() if field else '当前后果模型参数'
                reason={'positive_value_required':'必须大于零；温度须高于－273.15 ℃','composition_error':'CH₄与H₂S必须非负且合计100 mol%',
                    'conditional_field_required':'当前模型所需参数尚未填齐','range_error':'数值超出允许范围','net_heat_nonpositive':'扣除汽化与升温耗热后燃烧热必须大于零'}.get(e['type'],'请核对数值、选项及对应单位')
                group=next((title for code,title in self.GROUP_TITLES if key in self.group_fields.get(code,[])),'参数设置')
                issues.append('火灾爆炸后果 → '+group+' → '+name+'：'+reason)
            raise ValueError('；'.join(issues)) from error
        rows=self.point_rows();meta['evaluation_points']=rows
        if not for_calculation:
            return dict(scene_id=self.scene_id,revision=self.scene_revision,model=mode,
                inputs=native.model_dump(mode='json'),options={},metadata=meta)
        grid,points=point_grid(rows,region,owner)
        if native.source_z_m!=0:
            field={'jet_fire':'喷射源高度','fireball':'事故位置高度','vce':'爆炸源高度'}.get(mode,'源高度')
            raise ValueError(f'泄漏位置 → {field}：当前二维地面效应模式仅支持0 m；历史值不会自动归零。')
        if mode=='jet_fire' and native.jet_direction!='vertical':raise ValueError('喷射方向：当前地面效应评价仅支持垂直喷射火；水平喷射空间映射未批准。')
        meta['evaluation_points']=points
        return dict(scene_id=self.scene_id,revision=self.scene_revision,model=mode,inputs=native.model_dump(mode='json'),options={'grid':grid.model_dump(mode='json')},metadata=meta)
    def save_linked(self):
        body=self.prepare_body(for_calculation=False);ref,saved=FireSceneStore(self.host.session).save(body)
        self._composition_snapshot=saved['metadata'].get('composition_source')
        self.sync_composition_summary()
        self.scene_revision=saved['revision'];self.note.setText(f'场景已保存 · 第{self.scene_revision}次保存；历史输入和结果不变。')
        self.host.clear_current_error(4);self.refresh_history();self.host.refresh();return saved
    def _set_progress(self,text,value=None):
        self.stage.setText(self.stage.fontMetrics().elidedText(text,Qt.TextElideMode.ElideRight,max(120,self.stage.width())))
        self.stage.setToolTip(text);self.progress.setToolTip(text)
        if value is None:self.progress.setRange(0,0);self.progress.setFormat(text)
        else:self.progress.setRange(0,100);self.progress.setValue(value);self.progress.setFormat(f'{value}% · {text}' if value else text)
    def show_calculation_failure(self,error):
        from .gas_compatibility import GasCompatibilityError
        if isinstance(error,GasCompatibilityError):
            self.show_gas_compatibility(error.comparison);return
        from .fire_adapter import fire_failure
        reason=fire_failure(error) if isinstance(error,Exception) else str(error)
        self.failure_detail.setText(reason);self.failure_detail.setVisible(True)
        self.note.setText('');self._set_progress('计算未完成',0)
    def _set_running(self,busy):
        self.cancel_link_button.setVisible(busy and self.mode.currentData()=='steady_vce')
        self.cancel_link_button.setEnabled(busy)
        self.steady.setEnabled(not busy)
        self.start_button.setEnabled(not busy);self.save_button.setEnabled(not busy);self.check_button.setEnabled(not busy);self.load_button.setEnabled(not busy)
        for widget in (self.region,self.well,self.mode,self.name,self.points,self.add_button,self.monitor_button,self.delete_button,self.refresh_button):widget.setEnabled(not busy)
        for widget in self.editors.values():widget.setEnabled(not busy)
        for widget in (self.link_advanced_toggle,self.linked_cell_limit_edit):widget.setEnabled(not busy)
        if hasattr(self,'center_panel'):self.center_panel.setEnabled(not busy)
        if hasattr(self,'independent_button'):self.independent_button.setEnabled(not busy)
        if not busy and hasattr(self,'_sync_jet_azimuth'):self._sync_jet_azimuth()
    def cancel_link(self):
        for worker in self.host.trial_workers:
            if worker.task==self._active_task and worker.isRunning():
                worker.requestInterruption();self.cancel_link_button.setEnabled(False)
                self.note.setText('正在安全取消；未完成结果不会登记或叠加到地图。');return
    def run_linked(self):
        if self._active_task:raise ValueError('当前火灾爆炸任务仍在运行，请等待完成。')
        self.host.clear_current_error(4)
        self.failure_detail.clear();self.failure_detail.hide()
        mode=self.mode.currentData()
        # Validate before entering busy state.  In particular, an empty point
        # set must never create a worker which can only fail later.
        try:
            if mode=='steady_vce':runs,request=self.prepare_legacy_link()
            else:body=self.prepare_body()
            if mode=='steady_vce':
                trace=request['metadata'].get('flammability',{})
                self.failure_detail.setText(f'混合气体LFL={trace["lfl_vol_percent"]:.6g} vol%，UFL={trace["ufl_vol_percent"]:.6g} vol%。'+trace.get('limitation',''))
                self.failure_detail.setVisible(True)
            if mode in ('steady_vce','vce'):
                self.show_threshold_reference(request if mode=='steady_vce' else body,linked=mode=='steady_vce')
        except Exception as error:
            import logging
            logging.getLogger(__name__).exception('M4 input validation failed before submission')
            self.show_calculation_failure(error)
            from .gas_compatibility import GasCompatibilityError
            if not isinstance(error,GasCompatibilityError):
                self.note.setText('');self._set_progress('计算未开始',0)
            self._scene_check_passed=False
            raise
        self._set_running(True);self._set_progress('正在校验输入',0)
        try:
            if mode=='steady_vce':
                ref,body=FireSceneStore(self.host.session).save(self.prepare_body(for_calculation=False))
                self.scene_revision=body['revision'];request['metadata']['scene_revision']=body['revision']
                request['metadata'].update(input_origin='auto_saved_current_editor',saved_scene_ref=ref.model_dump(mode='json'))
                self.center_notice.setText(f'本次页面输入已固定为第{body["revision"]}版快照；计算采用当前中心。')
                self._set_progress('正在创建稳态可燃云联动任务',0)
                task=runs.submit('link','steady_vce',request['inputs'],request['options'],request['metadata'])
                self._active_task=task;self._active_owner=(str(self.host.session.path),self.host.session.document.workspace_id)
                # Register identity before start_task: a fast failure/completion
                # may emit its callback immediately after QThread.start().
                self.host.start_task(runs,task);self.note.setText('正在计算；采用本次输入和地面评价点，可切换页面。')
                return task
            self._set_progress('正在准备基础资料及场景快照',0)
            ref,body=FireSceneStore(self.host.session).save(body);self.scene_revision=body['revision']
            self._composition_snapshot=body['metadata'].get('composition_source')
            self._set_progress('正在创建计算任务',0);runs=self.host.trial_runs()
            meta=dict(body['metadata'],scene_revision=body['revision'],ui_preparation_stages=['输入校验','基础资料及场景快照准备','计算任务创建'])
            meta.update(input_origin='auto_saved_current_editor',saved_scene_ref=ref.model_dump(mode='json'))
            task=runs.submit('m4',body['model'],body['inputs'],body['options'],meta)
            self._active_task=task;self._active_owner=(str(self.host.session.path),self.host.session.document.workspace_id)
            self.host.start_task(runs,task);self.note.setText('正在计算；采用本次保存快照，可切换页面。')
            return task
        except Exception as error:
            self._active_task=None;self._set_running(False);self.show_calculation_failure(error)
            raise
    def live_progress(self,worker,state):
        if self._active_task!=worker.task or self._active_owner!=(str(self.host.session.path),getattr(self.host.session.document,'workspace_id',None)):return
        stage=state.get('message') or state.get('stage') or '正在计算'
        if state.get('status')=='running':
            work=state.get('work_progress') or {};self._set_progress(stage,work.get('percent'))
        elif state.get('status')=='failed':self.show_calculation_failure(state.get('message','计算失败，未返回详细原因。'))
        # Completion is not shown until task_done has refreshed the page.
    def finish_task(self,worker,result):
        if self._active_task!=worker.task:return
        if self._active_owner!=(str(self.host.session.path),getattr(self.host.session.document,'workspace_id',None)):return
        if not isinstance(result,Exception) and result[0].get('kind')=='cloud':
            self._active_task=None;self._set_running(False)
            if result[1]['status']=='succeeded':
                self._candidate_task=worker.task
                self._set_progress('可燃云候选生成完成',100)
                try:self.apply_candidate(worker.task,self.cloud_request())
                except (ValueError,OSError,KeyError) as error:
                    self._set_progress('候选未采用',0);self.center_notice.setText(str(error))
            else:
                reason=result[1].get('message','候选生成未完成。')
                self.show_calculation_failure(reason);self.center_notice.setText(reason)
            return
        self._set_progress('正在刷新页面')
        try:
            # Linked tasks are not entries in the independent M4 history list.
            # Reading every historical 3D payload here adds no visible entry.
            if isinstance(result,Exception) or result[0].get('kind')!='link':self.refresh_history(worker.runs)
            else:
                request=result[0]
                self.history.addItem(request.get('metadata',{}).get('name','历史输入')+' · '+request['created_at'][:19]+' · '+worker.task[:8],('task',worker.task))
        except (ValueError,OSError) as error:
            self._set_progress('页面刷新失败 · '+str(error),0);return
        finally:self._active_task=None;self._set_running(False)
        if isinstance(result,Exception):self.show_calculation_failure(result)
        else:
            _,state=result
            if state['status']=='cancelled':
                self._set_progress('已取消',0);self.note.setText(state['message']);return
            if state['status']=='partial':
                self._set_progress('任务结束 · 部分结果可用（非完整成功）',0)
                self.host.clear_current_error(4);self.note.setText(state['message'])
                self.host._active_notices[4]=state['message'];return
            self._set_progress('计算完成' if state['status']=='succeeded' else '计算未完成',100 if state['status']=='succeeded' else 0)
            if state['status']=='succeeded':
                self.host.clear_current_error(4)
                from .tno_diagnostics import saved_result_notice
                try:notice=worker.completion_notice if hasattr(worker,'completion_notice') else saved_result_notice(worker.runs,worker.task)
                except (OSError,ValueError,KeyError,TypeError) as error:
                    import logging
                    logging.getLogger(__name__).warning('Result range notice unavailable: %s',error)
                    notice='评价范围说明暂未读取，请在结果页核对已保存结果。'
                self.note.setText('计算完成；结果和本次输入已校验保存。'+('\n'+notice if notice else ''))
            else:
                self.show_calculation_failure(state.get('message','计算失败，未返回详细原因。'))
    def reset_linked(self):
        if self._active_task and self.mode.currentData()=='steady_vce':
            # Releasing the owning project also releases its optional long
            # integration. The immutable old task records cancellation only.
            self.cancel_link()
        self._drafts={};self._built_mode=None;self._scene_check_passed=False;self._jet_horizontal_azimuth='';self._steady_explicit_empty=False
        self.sources.key=None;self.scene_id=uuid4().hex;self.scene_revision=0;self._native_extra={}
        self._jet_gas_id=None
        self._composition_snapshot=None;self._composition_unresolved=False
        self._active_task=None;self._active_owner=None;self.well.clear();self.history.clear()
        # A project release must not carry a prior owner's region/source selection.
        for combo in (self.region,self.steady):
            blocked=combo.blockSignals(True)
            combo.clear()
            combo.blockSignals(blocked)
        self._set_running(False);self._set_progress('尚未开始',0)
        self.failure_detail.clear();self.failure_detail.hide()
        self.restore_center();self._candidate_task=None
