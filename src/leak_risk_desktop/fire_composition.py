"""Explicit material selection and immutable accident composition display."""
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QComboBox,QPushButton,QDialog,QTableWidget,QTableWidgetItem,QDialogButtonBox
from PySide6.QtCore import Qt
from common.composition_source import source_snapshot,validate_snapshot,rows_from_percent,percent_from_rows
from common.fuel_composition import FuelComposition

class FireComposition:
    def sync_current_base_inputs(self):
        """New editable input adopts current M1; opening history stays read-only."""
        old_region=self.region.currentData();old_well=self.well.currentData()
        if old_region is None or old_well is None:return
        import math
        if old_well.coordinate_id!=old_region.coordinate_record_id or old_well.coordinate_version!=str(old_region.version):
            raise ValueError('井站坐标系与采用区域不一致，请重新选择当前井站。')
        if not all(math.isfinite(v) for v in (old_well.x_m,old_well.y_m)):
            raise ValueError('井站位置必须为有限数值。')
        self.sources.ensure()
        regions=[r for r in self.sources.regions if r.aggregate_id==old_region.aggregate_id]
        if not regions:raise ValueError('基础区域已移除，请重新选择当前区域。')
        region=max(regions,key=lambda r:r.version)
        wells=[w for w in self.sources.stations(region) if w.station_id==old_well.station_id]
        if len(wells)!=1:raise ValueError('基础井站已移除，请重新选择当前井站。')
        well=wells[0]
        try:xy=[float(self.editors[k].text()) for k in ('source_x_m','source_y_m')]
        except ValueError:xy=[]
        inherited=xy==[old_well.x_m,old_well.y_m] and self.mode.currentData() not in ('vce','steady_vce')
        base_center=getattr(self,'center_state',{}).get('coordinate_kind')=='station_xy_explicitly_adopted_as_release'
        loading=self._loading;self._loading=True
        try:
            for combo,value in ((self.region,region),(self.well,well)):
                combo.blockSignals(True)
                combo.setItemData(combo.currentIndex(),value)
                combo.setItemText(combo.currentIndex(),value.name)
                combo.blockSignals(False)
            if inherited or base_center:
                for key,value in zip(('source_x_m','source_y_m'),(well.x_m,well.y_m)):self.editors[key].setText(str(value))
            if self.mode.currentData()!='steady_vce' and self.composition_source.currentData()=='current_base_data':
                self._composition_snapshot=self.current_composition();self._composition_unresolved=False
        finally:self._loading=loading
        if base_center and well!=old_well:self.adopt_base_leak()
        monitors={p.point_id:p for p in self.sources.points(region)}
        from .fire_adapter import monitor_snapshot,monitor_ground_position_snapshot
        for row in reversed(range(self.points.rowCount())):
            cell=self.points.item(row,0);saved=cell.data(Qt.ItemDataRole.UserRole)
            mid=saved.get('monitor_id')
            if not mid:continue
            if saved.get('workspace_id')!=self.host.session.document.workspace_id or saved.get('region_id')!=region.aggregate_id:
                raise ValueError('监测点来源与当前项目或区域不匹配。')
            point=monitors.get(mid)
            if point is None:
                self.points.removeRow(row)
                continue
            if point.version==saved.get('monitor_version') and saved.get('original_xyz_m')==[point.x_m,point.y_m,point.height_m]:continue
            snapshot=(monitor_ground_position_snapshot if saved.get('ground_position_adoption') else monitor_snapshot)(
                point,region,self.host.session.document.workspace_id)
            try:final=[float(self.points.item(row,c).text()) for c in (2,3,4)]
            except ValueError:raise ValueError('监测点坐标必须填写有效数值，请核对后再保存输入。')
            if not all(math.isfinite(v) for v in final):raise ValueError('监测点坐标必须为有限数值。')
            old_final=saved.get('final_xyz_m',saved['original_xyz_m'])
            if final!=old_final:snapshot['final_xyz_m']=final
            if cell.text()!=saved['name']:snapshot['name']=cell.text()
            self.points.removeRow(row);self.add_point(snapshot)
        self.sync_composition_summary()

    def setup_composition(self):
        self._composition_snapshot=None;self._composition_unresolved=False
        panel=QWidget();layout=QVBoxLayout(panel);row=QHBoxLayout();layout.addLayout(row)
        self.composition_source=QComboBox();self.composition_source.setAccessibleName('天然气组成来源')
        self.composition_source.addItem('采用当前基础数据','current_base_data')
        self.composition_source.addItem('自定义天然气组成','custom_composition')
        linked=self.mode.currentData()=='steady_vce'
        row.addWidget(QLabel('组分来源：所选稳态扩散结果' if linked else '天然气组成来源'))
        row.addWidget(self.composition_source);self.composition_source.setVisible(not linked)
        self.composition_view=QPushButton('查看组分');row.addWidget(self.composition_view)
        self.composition_edit=QPushButton('编辑自定义组成');row.addWidget(self.composition_edit);self.composition_edit.hide()
        self.composition_adopt=QPushButton('重新采用当前基础数据');row.addWidget(self.composition_adopt);self.composition_adopt.setVisible(not linked)
        self.composition_summary=QLabel();self.composition_summary.setWordWrap(True);layout.addWidget(self.composition_summary)
        self.form.insertWidget(0,panel)
        self.composition_source.currentIndexChanged.connect(self.composition_changed)
        self.composition_view.clicked.connect(lambda:self.host.safe(lambda:self.composition_dialog(False)))
        self.composition_edit.clicked.connect(lambda:self.host.safe(lambda:self.composition_dialog(True)))
        self.composition_adopt.clicked.connect(lambda:self.host.safe(self.adopt_current_composition))
        if 'fuel_source' in self.editors:
            self.editors['fuel_source'].hide();self.field_labels['fuel_source'].hide()

    def composition_owner(self):
        region=self.region.currentData();well=self.well.currentData()
        if region is None or well is None:raise ValueError('请先选择当前项目的区域和井站。')
        return dict(workspace_id=self.host.session.document.workspace_id,region_id=region.aggregate_id,
                    region_version=region.version,station_id=well.station_id)

    def current_composition(self):
        from .jet_fuel import resolve_gas
        from .scenario_sources import gas_components
        r=resolve_gas(self.host.session,self.region.currentData(),self.well.currentData())
        return source_snapshot('current_base_data',gas_components(r),record_id=r.composition_id,record_version=r.version,
            normalization='explicit_M1_normalization' if r.normalized else 'none',record=r.model_dump(mode='json'),**self.composition_owner())

    def linked_composition(self,check=True):
        task=self.steady.currentData()
        if check:
            from .vce_source import resolve_source
            r,_=resolve_source(self.host.session,self.host.trial_runs(),self.region.currentData(),self.well.currentData(),task)
        else:
            if not task:raise ValueError('尚未选择稳态扩散结果。')
            r=self.host.trial_runs().request(task)
        refs=[x for x in r['metadata'].get('source_records',[]) if x.get('source_type')=='m1_gas_composition']
        ref=refs[0] if len(refs)==1 else {}
        return source_snapshot('linked_dispersion',r['inputs']['components'],source_task_id=task,
            record_id=ref.get('record_id'),record_version=ref.get('version'),**self.composition_owner())

    def effective_composition(self):
        if self.mode.currentData()=='steady_vce':return self.linked_composition()
        if self._composition_unresolved:raise ValueError('历史来源信息不完整，请明确选择天然气组成来源后另存输入；不会以当前基础数据覆盖历史记录。')
        if self._composition_snapshot is not None:
            return validate_snapshot(deepcopy(self._composition_snapshot),**self.composition_owner())
        if self.composition_source.currentData()=='custom_composition':raise ValueError('请填写并保存自定义天然气组成。')
        return self.current_composition()

    def composition_record(self,value):
        owner=self.composition_owner();percent=(value.get('record') or {}).get('adopted_mol_percent') or percent_from_rows(value['components'])
        from modules.module1_basic_data.gas_composition import COMPONENT_CODES
        percent={k:percent.get(k,0.) for k in COMPONENT_CODES}
        return SimpleNamespace(composition_id=value['source_record_id'],version=value['source_record_version'],
            content_sha256=value['physical_fingerprint'],name=('自定义天然气组成' if value['source_mode']=='custom_composition' else '本次计算采用的天然气组成'),
            owner_workspace_id=owner['workspace_id'],region_record_id=owner['region_id'],region_version=owner['region_version'],
            station_ids=(owner['station_id'],),adopted_mol_percent=percent)

    def composition_changed(self):
        custom=self.composition_source.currentData()=='custom_composition'
        self.composition_edit.setVisible(custom and self.mode.currentData()!='steady_vce')
        if getattr(self,'_loading',True):return
        self._composition_snapshot=None;self._composition_unresolved=False
        self._invalidate_scene_check();self.sync_composition_summary()

    def adopt_current_composition(self):
        value=self.current_composition()
        self.composition_source.setCurrentIndex(self.composition_source.findData('current_base_data'))
        self._composition_snapshot=value;self._composition_unresolved=False
        self._invalidate_scene_check();self.sync_composition_summary()

    def sync_composition_summary(self):
        if not hasattr(self,'composition_summary') or not hasattr(self,'well'):return
        try:
            value=self.linked_composition(False) if self.mode.currentData()=='steady_vce' else self.effective_composition()
            d=value['derived_parameters'];f=d['flammability']
            text='；'.join(f"{r['component_id']}={r['mole_fraction']*100:.12g} mol%" for r in value['components'])
            self.composition_summary.setText('本次计算采用的天然气组成：'+text+f"。MW={d['molar_mass_g_mol']:.12g} g/mol；CT={d['fuel_molar_coefficient']:.12g}；LFL={f['lfl_vol_percent']:.12g} vol%；UFL={f['ufl_vol_percent']:.12g} vol%。")
        except (ValueError,OSError,KeyError,AttributeError) as e:self.composition_summary.setText(str(e))

    def composition_dialog(self,editable=False):
        if editable and (self.mode.currentData()=='steady_vce' or self.composition_source.currentData()!='custom_composition'):
            raise ValueError('当前来源只允许查看组分。')
        from modules.module1_basic_data.gas_composition import COMPONENT_CODES
        try:value=self.linked_composition(False) if self.mode.currentData()=='steady_vce' else self.effective_composition()
        except ValueError:
            if not editable:raise
            value=self.current_composition()
        percent=percent_from_rows(value['components'])
        dialog=QDialog(self);dialog.setWindowTitle('自定义天然气组成' if editable else '本次计算采用的天然气组成')
        layout=QVBoxLayout(dialog);layout.addWidget(QLabel('单位：mol%；合计必须为100，不自动归一化。' if editable else '保存的实际采用值；不会回写当前基础数据。'))
        table=QTableWidget(len(COMPONENT_CODES),2);table.setHorizontalHeaderLabels(['组分代码','mol%']);layout.addWidget(table)
        for i,code in enumerate(COMPONENT_CODES):
            a=QTableWidgetItem(code);a.setFlags(a.flags()&~Qt.ItemFlag.ItemIsEditable);table.setItem(i,0,a)
            b=QTableWidgetItem(str(percent.get(code,0.)))
            if not editable:b.setFlags(b.flags()&~Qt.ItemFlag.ItemIsEditable)
            table.setItem(i,1,b)
        error=QLabel();error.setWordWrap(True);layout.addWidget(error)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel if editable else QDialogButtonBox.StandardButton.Close)
        layout.addWidget(buttons);buttons.rejected.connect(dialog.reject)
        def save():
            try:
                values={code:float(table.item(i,1).text()) for i,code in enumerate(COMPONENT_CODES)}
                self._composition_snapshot=source_snapshot('custom_composition',rows_from_percent(values),record_id='CUSTOM-'+uuid4().hex,record_version=1,**self.composition_owner())
            except (ValueError,TypeError) as e:error.setText(str(e));return
            self._composition_unresolved=False;dialog.accept();self._invalidate_scene_check();self.sync_composition_summary()
        buttons.accepted.connect(save);dialog.resize(600,620);dialog.exec()

    def recover_historical_composition(self,body):
        value=body['metadata'].get('composition_source')
        if value is not None:return value
        native=body['inputs'];fuel=native.get('fuel_composition')
        if fuel:
            rows=rows_from_percent(fuel['adopted_mol_percent'])
            mode='custom_composition' if native.get('fuel_source')=='custom_composition' else 'current_base_data'
            result=source_snapshot(mode,rows,record_id=fuel['composition_id'],record_version=fuel['composition_version'],
                workspace_id=fuel['workspace_id'],region_id=fuel['region_id'],region_version=fuel['region_version'],
                station_id=body['metadata'].get('well_adoption',{}).get('station_id'))
            result['provenance']='由历史计算输入核对；运行时恢复，不改写原结果'
            return result
        trace=body['metadata'].get('jet_fuel_stoichiometry')
        if trace and trace.get('adopted_mol_percent'):
            result=source_snapshot('current_base_data',rows_from_percent(trace['adopted_mol_percent']),
                record_id=trace.get('composition_id'),record_version=trace.get('composition_version'),
                workspace_id=trace['workspace_id'],region_id=trace['region_id'],region_version=trace['region_version'],
                station_id=body['metadata'].get('well_adoption',{}).get('station_id'))
            result['provenance']='由历史计算输入核对；运行时恢复，不改写原结果'
            return result
        return None

    def restore_composition(self,value):
        self._composition_snapshot=deepcopy(value)
        self._composition_unresolved=value is None and self.mode.currentData()!='steady_vce'
        if value:
            self.composition_source.setCurrentIndex(self.composition_source.findData(value['source_mode']))
        self.composition_edit.setVisible(self.composition_source.currentData()=='custom_composition' and self.mode.currentData()!='steady_vce')
