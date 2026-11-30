"""Lossless editor drafts, separate from validated immutable calculation inputs."""
from dataclasses import asdict
import json
from pathlib import Path
from PySide6.QtCore import Qt,QSaveFile,QIODevice
from PySide6.QtWidgets import QComboBox,QTableWidgetItem
from .fire_adapter import AdoptedWell,FireSceneStore
from .scenario_sources import RegionSource,StationSource

SUFFIX='.m4-editor.json'
MODES=('jet_fire','fireball','vce','steady_vce')

def validate_drafts(data,owner):
    if not isinstance(data,dict) or data.get('version')!=1 or data.get('owner')!=owner:
        raise ValueError('火灾编辑草稿版本或项目归属不匹配。')
    if data.get('active') not in MODES or not isinstance(data.get('models'),dict):
        raise ValueError('火灾编辑草稿内容不完整。')
    if data['active'] not in data['models']:
        raise ValueError('火灾编辑草稿缺少当前模型输入，不能标记为完整恢复。')
    for mode,value in data['models'].items():
        if mode not in MODES or not isinstance(value,dict) or not isinstance(value.get('editors'),dict):
            raise ValueError('火灾编辑草稿模型或字段不可读取。')
        if not isinstance(value.get('rows'),list) or any(not isinstance(row,dict) or
            not isinstance(row.get('texts'),list) or len(row['texts'])!=5 or
            any(not isinstance(text,str) for text in row['texts']) or 'metadata' not in row for row in value['rows']):
            raise ValueError('火灾编辑草稿评价点表格不完整。')
        if any(key not in value for key in ('name','scene_id','revision','region','well')):
            raise ValueError('火灾编辑草稿缺少名称或采用资料。')
    return data

def save_drafts(session,data):
    if session.path is None or session.document is None:raise ValueError('请先保存项目。')
    if session.readonly:raise ValueError('当前项目只读，不能保存编辑草稿。')
    validate_drafts(data,session.document.workspace_id)
    content=json.dumps(data,ensure_ascii=False,allow_nan=False).encode('utf-8')
    target=QSaveFile(str(Path(session.path).with_suffix(SUFFIX)))
    if not target.open(QIODevice.OpenModeFlag.WriteOnly):raise OSError(target.errorString())
    if target.write(content)!=len(content):target.cancelWriting();raise OSError('编辑草稿写入不完整，原草稿保留。')
    if not target.commit():raise OSError(target.errorString())

class FireDrafts:
    def capture_editor(self):
        region=self.region.currentData();well=self.well.currentData()
        native_extra={k:v for k,v in self._native_extra.items() if k!='fuel_molar_coefficient'}
        return dict(name=self.name.text(),scene_id=self.scene_id,revision=self.scene_revision,
            editors={key:(e.currentData() if isinstance(e,QComboBox) else e.text()) for key,e in self.editors.items()},
            region=asdict(region) if region else None,well=asdict(well) if well else None,
            rows=[dict(texts=[self.points.item(i,c).text() if self.points.item(i,c) else '' for c in range(5)],
                       metadata=self.points.item(i,0).data(Qt.ItemDataRole.UserRole)) for i in range(self.points.rowCount())],
            composition_source=getattr(self,'_composition_snapshot',None),composition_mode=self.composition_source.currentData(),composition_unresolved=getattr(self,'_composition_unresolved',False),
            native_extra=native_extra,jet_gas_id=getattr(self,'_jet_gas_id',None),fireball_gas_id=getattr(self,'_fireball_gas_id',None),linked_task=self.steady.currentData(),
            linked_task_label=self.steady.currentText(),linked_limit=self.linked_cell_limit_edit.text(),
            horizontal_azimuth=self._jet_horizontal_azimuth,
            equivalent_center=dict(getattr(self,'center_state',{}),
                mode=self.center_mode.currentData(),basis=self.center_basis.text()) if hasattr(self,'center_mode') else {})

    def stash_editor(self):
        if getattr(self,'_built_mode',None) and hasattr(self,'scene_id'):
            self._drafts[self._built_mode]=self.capture_editor()

    def export_editor(self):
        self.stash_editor()
        # Old, inactive model drafts may still contain the former manual field.
        models={mode:{**value,'editors':{k:v for k,v in value['editors'].items() if k!='fuel_molar_coefficient'},
                      'native_extra':{k:v for k,v in value.get('native_extra',{}).items() if k!='fuel_molar_coefficient'}}
                for mode,value in self._drafts.items()}
        return dict(version=1,owner=self.host.session.document.workspace_id,
                    active=self.mode.currentData(),models=models)

    def restore_editor(self,value):
        previous=self._loading;self._loading=True
        try:
            self.name.setText(value['name']);self.scene_id=value['scene_id'];self.scene_revision=value['revision']
            self.composition_source.setCurrentIndex(self.composition_source.findData(value.get('composition_mode','current_base_data')))
            self.restore_composition(value.get('composition_source'))
            self._composition_unresolved=value.get('composition_unresolved',False)
            self._native_extra=dict(value.get('native_extra',{}));self._jet_horizontal_azimuth=value.get('horizontal_azimuth','')
            self._native_extra.pop('fuel_molar_coefficient',None)
            self._jet_gas_id=value.get('jet_gas_id')
            self._fireball_gas_id=value.get('fireball_gas_id')
            data=value.get('region');match=-1
            if data:
                for i in range(self.region.count()):
                    r=self.region.itemData(i)
                    if (r.aggregate_id,r.version,r.content_sha256)==(data['aggregate_id'],data['version'],data['content_sha256']):match=i;break
                if match<0:
                    data=dict(data);data['stations']=tuple(StationSource(**s) for s in data['stations'])
                    self.region.addItem(data['name']+'（编辑时采用资料）',RegionSource(**data));match=self.region.count()-1
            self.region.setCurrentIndex(match)
            self.well.clear();self.well.addItem('请选择井站',None)
            region=self.region.currentData()
            if region:
                for well in self.sources.stations(region):self.well.addItem(well.name,well)
            if value.get('well'):
                well=AdoptedWell(**value['well']);self.well.addItem(well.name+'（编辑时采用资料）',well);self.well.setCurrentIndex(self.well.count()-1)
            for key,editor in self.editors.items():
                if key not in value['editors']:continue
                v=value['editors'][key]
                if isinstance(editor,QComboBox):editor.setCurrentIndex(editor.findData(v))
                else:editor.setText(v)
            self.points.blockSignals(True)
            try:
                self.points.setRowCount(0)
                for i,row in enumerate(value['rows']):
                    self.points.insertRow(i)
                    for c,text in enumerate(row['texts']):
                        cell=QTableWidgetItem(text)
                        if c==0:cell.setData(Qt.ItemDataRole.UserRole,row['metadata'])
                        if c in (1,4):cell.setFlags(cell.flags()&~Qt.ItemFlag.ItemIsEditable)
                        self.points.setItem(i,c,cell)
            finally:self.points.blockSignals(False)
            task=value.get('linked_task');index=self.steady.findData(task)
            if task and index<0:
                self.steady.addItem(value.get('linked_task_label','已选稳态来源')+'（来源待核对）',task);index=self.steady.count()-1
            self.steady.setCurrentIndex(index)
            self.linked_cell_limit_edit.setText(value.get('linked_limit',self.linked_cell_limit_edit.text()))
            self._sync_jet_azimuth();self.sync_source_height_mode()
            self.coordinate_note.setText('已恢复编辑时的输入与采用资料；检查或计算时核对当前资料关联。')
            self._scene_check_passed=False
            self.restore_center(value.get('equivalent_center'))
        finally:self._loading=previous
        self.sync_material_summary()
        if self.mode.currentData()=='steady_vce':self.refresh_steady_sources()

    def restore_project_editor(self):
        session=self.host.session
        if not session.path or not session.document:return
        path=Path(session.path).with_suffix(SUFFIX)
        if path.exists():
            data=validate_drafts(json.loads(path.read_text(encoding='utf-8')),session.document.workspace_id)
            self._drafts=data['models'];mode=data['active']
            self._loading=True
            try:self.mode.setCurrentIndex(self.mode.findData(mode))
            finally:self._loading=False
            if mode in self._drafts:
                draft=self._drafts[mode]
                compatible=[b for _,b in FireSceneStore(session).items() if b['scene_id']==draft['scene_id'] and b['model']==mode]
                latest=max(compatible,key=lambda b:b['revision'],default=None)
                if latest and latest['revision']>draft['revision']:self.load_body(latest)
                else:self.restore_editor(draft)
            self.note.setText('已恢复各后果类型的编辑输入；尚未保存的内容仍为草稿，计算前需检查。')
        else:
            # Old packages retain registered immutable scenes, but never held
            # unregistered UI text. Recover only what they actually contain.
            items=FireSceneStore(session).items()
            for _,body in items:
                self.load_body(body);self.stash_editor()
            if items:self.note.setText('已恢复旧项目中保存的场景；旧包未记录未保存的编辑内容。')
