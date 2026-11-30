"""Explicit user adoption of an equivalent centre; refresh never moves it."""
import copy
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox,QLineEdit,QLabel,QPushButton,QHBoxLayout,QVBoxLayout,QWidget,QDialog
from services.vce_center import METHOD,volume_center,validate_center
from .vce_center_state import find_integral,read_integral


class VceCenterControls:
    def setup_center_controls(self):
        self.center_state={};self.center_panel=QWidget();layout=QVBoxLayout(self.center_panel)
        layout.setContentsMargins(0,0,0,0);layout.setSpacing(6)
        row=QHBoxLayout();row.addWidget(QLabel('等效爆炸中心'))
        self.center_mode=QComboBox();self.center_mode.addItem('手动指定','manual')
        self.center_mode.addItem('可燃云体积加权中心（工程估计）','volume_weighted')
        row.addWidget(self.center_mode);row.addStretch();layout.addLayout(row)
        actions=QHBoxLayout()
        self.center_leak=QPushButton('使用基础数据泄漏点')
        self.center_preview=QPushButton('从最新稳态扩散结果生成可燃云候选')
        self.center_map=QPushButton('地图预览／点选中心')
        for button,fn in ((self.center_leak,self.adopt_base_leak),(self.center_preview,self.prepare_center_candidate),(self.center_map,self.open_center_map)):
            actions.addWidget(button);button.clicked.connect(lambda checked=False,f=fn:self.center_action(f))
        actions.addStretch();layout.addLayout(actions)
        row=QHBoxLayout();row.addWidget(QLabel('选择依据'));self.center_basis=QLineEdit();self.center_basis.setPlaceholderText('简述设备、阻塞区域或工程估计依据')
        row.addWidget(self.center_basis,1);layout.addLayout(row)
        self.center_notice=QLabel('等效中心用于TNO距离计算；不是点火模拟。');self.center_notice.setWordWrap(True);layout.addWidget(self.center_notice)
        self.center_mode.currentIndexChanged.connect(self.center_mode_changed)
        self.center_basis.textChanged.connect(self._invalidate_scene_check)
        # Same compact panel is moved into the newly built VCE form.
        self._form_scroll.widget().layout().insertWidget(4,self.center_panel)
        self.sync_center_controls()

    def sync_center_controls(self):
        if not hasattr(self,'center_panel'):return
        is_vce=self.mode.currentData() in ('vce','steady_vce');linked=self.mode.currentData()=='steady_vce'
        self.center_panel.setVisible(is_vce);self.center_preview.setVisible(linked)
        self.history_panel.setVisible(not is_vce)
        if hasattr(self,'inherited_type'):
            self.mode.setVisible(not linked);self.inherited_type.setVisible(linked)
            self.independent_button.setVisible(linked)
        self.center_mode.model().item(1).setEnabled(linked)
        weighted=self.center_mode.currentData()=='volume_weighted'
        self.center_leak.setEnabled(not bool(self._active_task))
        for key in ('source_x_m','source_y_m'):
            if key in self.editors:self.editors[key].setReadOnly(is_vce and weighted)
        if is_vce:
            self.group_widgets['location'].setTitle('等效爆炸中心坐标（地面0 m）')
            self.field_labels['source_x_m'].setText('中心X（m）');self.field_labels['source_y_m'].setText('中心Y（m）')

    def center_action(self,action):
        """Keep the local failure visible as well as the existing message log."""
        def execute():
            try:return action()
            except Exception as error:
                self.center_notice.setText(str(error));self.show_calculation_failure(error);raise
        return self.host.safe(execute)

    def enter_linked_scene(self):
        if self.mode.currentData()!='steady_vce' or self._active_task or self.host.session.readonly:return
        self.refresh_steady_sources()
        # Never overwrite an explicitly adopted/manual centre on navigation.
        if self.center_state.get('source') or self.center_state.get('candidate'):return
        identity=(str(self.host.session.path),self.scene_id,self.steady.currentData())
        if getattr(self,'_auto_center_attempt',None)==identity:return
        self._auto_center_attempt=identity
        self.center_action(self.prepare_center_candidate)

    def restore_center(self,state=None):
        if not hasattr(self,'center_mode'):return
        if hasattr(self,'_manual_center'):del self._manual_center
        self._candidate_task=None
        self.center_state=copy.deepcopy(state or {})
        self.center_mode.blockSignals(True);self.center_basis.blockSignals(True)
        self.center_mode.setCurrentIndex(self.center_mode.findData(self.center_state.get('mode','manual')))
        self.center_basis.setText(self.center_state.get('basis',''))
        self.center_mode.blockSignals(False);self.center_basis.blockSignals(False)
        self.sync_center_controls()
        self.center_notice.setText('已保留保存时中心；重新计算生成新结果，历史结果不覆盖。' if state else '手动坐标保留；选择方式由用户确认，不模拟点火。')

    def center_mode_changed(self):
        if getattr(self,'_loading',True):return
        previous=copy.deepcopy(self.center_state)
        if self.center_mode.currentData()=='volume_weighted':
            self._manual_center=[self.editors[k].text() for k in ('source_x_m','source_y_m')]
            try:
                request=self.cloud_request();task=find_integral(self.host.trial_runs(),request)
                if task:self.apply_candidate(task,request)
                else:
                    self.center_state=dict(mode='volume_weighted')
                    self.center_notice.setText('请先生成可燃云候选；当前旧坐标不会作为候选参与计算。')
            except (ValueError,OSError) as error:
                self.center_state=dict(mode='volume_weighted');self.center_notice.setText(str(error))
        else:
            self.center_state=dict(mode='manual',source='手动指定')
            if previous.get('mode')=='volume_weighted' and hasattr(self,'_manual_center'):
                for key,value in zip(('source_x_m','source_y_m'),self._manual_center):self.editors[key].setText(value)
            self.center_notice.setText('可编辑X/Y或地图点选；高度固定0 m。')
        self.sync_center_controls();self._invalidate_scene_check()

    def center_coordinate_edited(self):
        if self._loading or not hasattr(self,'center_mode') or self.mode.currentData() not in ('vce','steady_vce'):return
        if self.center_mode.currentData()=='manual':
            # Preserve adopted provenance separately even after manual adjustment.
            self.center_state['mode']='manual'
            self.center_state['source']='手动指定'
            self.center_notice.setText('中心已修改：原超压场和风险结果仅供历史查看，请保存并重新计算。')

    def center_metadata(self,xyz,*,for_calculation=True):
        state=copy.deepcopy(self.center_state);state.update(version=1,mode=self.center_mode.currentData(),xyz_m=list(xyz),basis=self.center_basis.text().strip())
        state.setdefault('source','手动指定')
        # Keep unsupported historical heights in saved drafts; only an actual
        # computation may require the ground-model domain. Never force Z=0.
        if for_calculation or state['mode']=='volume_weighted':validate_center(state,*xyz)
        if state['mode']=='volume_weighted':
            _,p=read_integral(self.host.trial_runs(),state['integral_task'],self.cloud_request())
            candidate=volume_center(p)
            if list(xyz)!=[candidate['x_m'],candidate['y_m'],0.]:raise ValueError('等效爆炸中心：坐标不等于已确认候选，请重新选择模式。')
        return state

    def cloud_request(self):
        region=self.region.currentData();task=self.steady.currentData()
        if not self.host.session.document or region is None:raise ValueError('等效爆炸中心 → 所属区域：请先保存项目并选择区域。')
        if self.well.currentData() is None:raise ValueError('请先选择当前事故对应的井站，不能按区域猜测泄漏来源。')
        if task is None:raise ValueError(getattr(self,'_steady_source_reason','') or '未找到与当前场景匹配的稳态高斯计算结果。')
        runs=self.host.trial_runs()
        from .vce_source import resolve_source
        r,payload=resolve_source(self.host.session,runs,region,self.well.currentData(),task)
        from contracts.m3_input import M3InputSnapshot
        from services.mixture_flammability import mixture_trace
        flammability=mixture_trace(M3InputSnapshot.model_validate(r['inputs']))
        # The cloud-only task never calls TNO; these options only satisfy the
        # existing integrator signature and do not select an explosion centre.
        return dict(inputs=dict(snapshot=r['inputs'],result=payload),
            options=dict(explosion_source_id=self.scene_id,explosion_source_x_m=r['inputs']['source_x_m'],
                explosion_source_y_m=r['inputs']['source_y_m'],explosion_source_z_m=0.,r0=1),
            metadata=dict(name=(self.name.text().strip() or '当前场景')+' · 可燃云候选预览',region_id=region.aggregate_id,
                region_version=region.version,linked_task_id=task,linked_cell_limit=self.vce_link_cell_limit(),scene_id=self.scene_id,
                flammability=flammability))

    def prepare_center_candidate(self):
        if self._active_task:raise ValueError('当前任务仍在运行，请等待或取消。')
        self.refresh_steady_sources()
        request=self.cloud_request();runs=self.host.trial_runs();cached=find_integral(runs,request)
        if cached:
            self._candidate_task=cached
            self.apply_candidate(cached,request)
            return cached
        task=runs.submit('cloud','steady_vce',request['inputs'],request['options'],request['metadata'])
        self._active_task=task;self._active_owner=(str(self.host.session.path),self.host.session.document.workspace_id)
        self._set_running(True);self._set_progress('正在生成可燃云候选',0);self.host.start_task(runs,task);return task

    def apply_candidate(self,task,request):
        _,projection=read_integral(self.host.trial_runs(),task,request);candidate=volume_center(projection)
        previous=self._loading;self._loading=True
        try:
            self.center_mode.blockSignals(True)
            self.center_mode.setCurrentIndex(self.center_mode.findData('volume_weighted'))
            self.center_mode.blockSignals(False)
            for key,value in zip(('source_x_m','source_y_m','source_z_m'),(candidate['x_m'],candidate['y_m'],0.)):
                self.editors[key].setText(repr(value))
            self.center_state=dict(version=1,mode='volume_weighted',source='可燃云体积加权中心（工程估计）',
                integral_task=task,method=METHOD,candidate=candidate)
            self._candidate_task=task
        finally:self._loading=previous
        self.sync_center_controls();self.center_preview.setText('读取/刷新可燃云候选')
        message=f"已采用可燃云体积加权中心：X={candidate['x_m']:.3f} m，Y={candidate['y_m']:.3f} m；高度0 m。稳态任务 {request['metadata']['linked_task_id'][:8]}；不代表真实点火点。"
        self.center_notice.setText(message+' '.join(candidate['warnings']))
        self.note.setText('等效爆炸中心已修改，请保存场景；生成候选不代表已完成VCE后果计算。')
        if candidate['warnings']:self._publish_check_detail('center_candidate','\n'.join(candidate['warnings']))
        self._invalidate_scene_check()

    def adopt_base_leak(self):
        if self.region.currentData() is None:raise ValueError('基础数据管理 → 区域与地图：请先选择对应区域。')
        region=self.region.currentData();selected=self.well.currentData()
        if selected is None:raise ValueError('请先在井站名称中选择对应井站；多个井站不能默认采用第一条。')
        self.sources.ensure()
        wells=[w for w in self.sources.stations(region) if w.station_id==selected.station_id]
        if len(wells)!=1:raise ValueError('当前井站尚未设置泄漏点坐标，请先在基础数据管理中完成设置。')
        well=wells[0]
        from .fire_adapter import well_trace
        trace=well_trace(well,region,[well.x_m,well.y_m,0.],self.host.session.document.workspace_id)
        # This is an explicit user adoption of the saved station XY as the
        # leakage reference; do not invent an independent M1 release record.
        self.center_mode.blockSignals(True);self.center_mode.setCurrentIndex(0);self.center_mode.blockSignals(False)
        self._loading=True
        try:
            for key,value in zip(('source_x_m','source_y_m','source_z_m'),(well.x_m,well.y_m,0.)):
                self.editors[key].setText(repr(value))
            self.center_state=dict(version=1,mode='manual',source='基础数据泄漏点',
                coordinate_kind='station_xy_explicitly_adopted_as_release',base_adoption=trace)
        finally:self._loading=False
        self.sync_center_controls();self._invalidate_scene_check()
        self.note.setText('等效爆炸中心已修改，请保存场景。')
        self.center_notice.setText(f'已采用基础数据泄漏点：X={well.x_m:.3f} m，Y={well.y_m:.3f} m。来源为所选井站保存坐标，由用户主动作为泄漏点参考；输入已修改，请保存。')

    def open_center_map(self):
        from .m6_gis_data import M1SpatialReader
        from .vce_center_map import CenterMapDialog
        region=self.region.currentData();reader=M1SpatialReader(self.host.session);context=None
        if region:
            for ref,_,_ in reader.list_regions():
                c=reader.load(ref)
                if (c.region_id,c.version)==(region.aggregate_id,region.version):context=c;break
        if context is None:raise ValueError('等效爆炸中心 → 地图：当前区域已确认底图或坐标资料缺失。')
        projection=leak=None
        if self.mode.currentData()=='steady_vce':
            request=self.cloud_request();s=request['inputs']['snapshot'];leak=(s['source_x_m'],s['source_y_m'])
            task=find_integral(self.host.trial_runs(),request)
            if task:_,projection=read_integral(self.host.trial_runs(),task,request)
        try:xy=tuple(float(self.editors[k].text()) for k in ('source_x_m','source_y_m'))
        except ValueError:xy=None
        dialog=CenterMapDialog(self,context,xy,leak,projection,self.center_mode.currentData()=='manual')
        try:
            if dialog.exec()==QDialog.DialogCode.Accepted and dialog.map.selected_xy is not None:
                for key,value in zip(('source_x_m','source_y_m'),dialog.map.selected_xy):self.editors[key].setText(repr(value))
                self.editors['source_z_m'].setText('0.0');self.center_state.update(mode='manual',source='地图点选')
                self._invalidate_scene_check()
        finally:dialog.deleteLater()
