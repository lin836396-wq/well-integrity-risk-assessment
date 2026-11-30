"""User-facing Module 1 region and station desktop."""
import logging
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QComboBox, QMessageBox
from pydantic import ValidationError
from .m1_window import M1Phase1MainWindow
from .m1_page import Module1DataPage
from .m1_aggregate import AggregateRegionManager
from .m1_gas_page import GasCompositionPage
from .m1_weather_page import WeatherPage
from .m1_population_page import PopulationTargetPage
from .m1_monitor_page import MonitorPointPage
from .m1_region import M1UiError

LOGGER = logging.getLogger(__name__)

STATE={
    'draft':'资料已保存',
    'validated':'资料已核对',
    'approved':'资料已审核',
    'published':'可用于正式场景',
    'superseded':'已有更新资料',
    'withdrawn':'资料已停用',
}

class AggregateRegionPage(Module1DataPage):
    UNSAVED_ACTION_LABELS=('保存并继续','放弃修改','取消')
    def __init__(self,host,advanced):
        super().__init__(host,advanced)
        self.manager=AggregateRegionManager(host.session)
        placeholder=self.tabs.widget(2)
        self.tabs.removeTab(2)
        placeholder.deleteLater()
        self.gas_page=GasCompositionPage(host,self)
        self.tabs.insertTab(2,self.gas_page,'天然气组成')
        weather_placeholder=self.tabs.widget(3)
        self.tabs.removeTab(3)
        weather_placeholder.deleteLater()
        self.weather_page=WeatherPage(host,self)
        self.tabs.insertTab(3,self.weather_page,'气象与风况')
        population_placeholder=self.tabs.widget(4)
        self.tabs.removeTab(4)
        population_placeholder.deleteLater()
        self.population_page=PopulationTargetPage(host,self)
        self.tabs.insertTab(4,self.population_page,'人口与敏感目标')
        self.monitor_page=MonitorPointPage(host,self)
        self.tabs.addTab(self.monitor_page,'监测点')
        self.tabs.currentChanged.connect(self._tab_changed)
        self.new_region_button.setEnabled(True); self.new_region_button.setText('新建区域'); self.new_region_button.setToolTip('开始填写一份新的区域资料')
        self.advanced_button.setVisible(False)
        form=self.region_name.parentWidget().layout()
        self.origin=QComboBox()
        self.origin.addItem('请选择资料类型',None)
        self.origin.addItem('工程现场资料（待核对）','engineering_observed')
        self.origin.addItem('演示资料（仅供试用）','development_synthetic')
        form.insertRow(1,'资料类型',self.origin)
        self.origin.currentIndexChanged.connect(self._mark_region_dirty)
        self.elevation.setEnabled(False); self.elevation.setToolTip('未建立高程基准；本轮不接入地面高程')
        self.manager.loaded.clear()

    def _tab_changed(self,index):
        if index==2:
            self.gas_page.refresh_context(force=not self.gas_page.dirty)
        elif index==3:
            self.weather_page.refresh_context(force=not self.weather_page.dirty)
        elif self.tabs.widget(index) is self.population_page:
            self.population_page.refresh_context(force=not self.population_page.dirty)
        elif self.tabs.widget(index) is self.monitor_page:
            self.monitor_page.refresh_context(force=not self.monitor_page.dirty)

    def _mark_region_dirty(self,*args):
        super()._mark_region_dirty(*args)
        self.host.refresh()

    def _mark_well_dirty(self,*args):
        super()._mark_well_dirty(*args)
        self.host.refresh()

    def _region_change_details(self):
        fields=[]; saved=self._saved_region_signature
        try: current=self._region_signature(verify_image=False)
        except (OSError,ValueError,ValidationError): current=None
        labels={2:'区域名称',3:'底图',6:'东西长度',7:'南北宽度',8:'图片方向',9:'坐标类型',10:'基准井站位置',11:'基准井站位置',14:'基准井站经度',15:'基准井站纬度',17:'资料类型'}
        if current is not None and saved is not None:
            fields=[label for index,label in labels.items() if current[index]!=saved[index]]
        if not fields:
            fields=['新建区域资料'] if saved is None else ['区域资料']
        subject=self.region_name.text().strip() or ('当前区域' if self.region is not None else '新建区域')
        return {'key':'region','tab':0,'section':'区域与地图','subject':subject,'fields':list(dict.fromkeys(fields))}

    def _well_change_details(self):
        fields=[]; saved=self._saved_well_signature
        try: current=self._well_signature()
        except (ValueError,ValidationError): current=None
        labels={3:'井站名称',4:'井站位置',5:'经度',6:'纬度',7:'地面高程',8:'定位精度',9:'地表类别'}
        if current is not None and saved is not None:
            fields=[label for index,label in labels.items() if current[index]!=saved[index]]
        if not fields: fields=['新增井站'] if saved is None else ['井站资料']
        subject=self.well_name.text().strip() or ('当前井站' if self.current_well_ref is not None else '新增井站')
        return {'key':'well','tab':1,'section':'井站管理','subject':subject,'fields':list(dict.fromkeys(fields))}

    def unsaved_changes(self):
        """Return current engineering differences across all Module-1 columns."""
        if self.region_dirty and self._saved_region_signature is not None: self._sync_region_dirty()
        if self.well_dirty and self._saved_well_signature is not None: self._sync_well_dirty()
        changes=[]
        if self.region_dirty: changes.append(self._region_change_details())
        if self.well_dirty: changes.append(self._well_change_details())
        if hasattr(self,'gas_page') and self.gas_page.dirty:
            changes.append({'key':'gas','tab':2,**self.gas_page.change_details()})
        if hasattr(self,'weather_page') and self.weather_page.dirty:
            changes.append({'key':'weather','tab':3,**self.weather_page.change_details()})
        if hasattr(self,'population_page') and self.population_page.dirty:
            changes.append({'key':'population','tab':4,**self.population_page.change_details()})
        if hasattr(self,'monitor_page') and self.monitor_page.dirty:
            changes.append({'key':'monitor','tab':self.tabs.indexOf(self.monitor_page),**self.monitor_page.change_details()})
        return changes

    def unsaved_summary(self):
        return '、'.join(dict.fromkeys(item['section'] for item in self.unsaved_changes()))

    def _choose_unsaved_action(self,changes):
        lines=['以下资料尚未保存：']
        separator='、'
        lines.extend(f"• {item['section']}｜{item['subject']}：{separator.join(item['fields'])}" for item in changes)
        box=QMessageBox(self); box.setWindowTitle('未保存修改'); box.setText('\n'.join(lines))
        box.setInformativeText('保存失败时将停留当前页面，已填内容不会丢失。')
        save=box.addButton(self.UNSAVED_ACTION_LABELS[0],QMessageBox.ButtonRole.AcceptRole)
        discard=box.addButton(self.UNSAVED_ACTION_LABELS[1],QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(self.UNSAVED_ACTION_LABELS[2],QMessageBox.ButtonRole.RejectRole); box.exec()
        if box.clickedButton() is save: return 'save'
        if box.clickedButton() is discard: return 'discard'
        return 'cancel'

    def _focus_unsaved(self,item):
        if item['key']=='population' and hasattr(self.host,'risk_page'):
            self.host.current_page=5;self.host.stack.setCurrentIndex(5)
            self.host.risk_page.tabs.setCurrentWidget(self.population_page)
            self.host.refresh();return
        self.tabs.setCurrentIndex(item['tab'])
        self.host.session.notify(1,'unsaved_save_failed',f"请在“{item['section']}”中检查{item['subject']}后再保存。")
        self.host.refresh()

    def _save_unsaved(self,changes):
        for item in changes:
            key=item['key']
            if key=='region': result=self.save_region()
            elif key=='well': result=self.save_well()
            elif key=='gas': result=self.gas_page.save()
            elif key=='weather': result=self.weather_page.save()
            elif key=='population':
                result='saved'
                if self.population_page.population_dirty: result=self.population_page.save_population()
                if result in {'saved','no_change'} and self.population_page.target_dirty: result=self.population_page.save_target()
            else: result=self.monitor_page.save()
            if result not in {'saved','no_change'}:
                self._focus_unsaved(item); return False
        return not self.unsaved_changes()

    def _discard_unsaved(self,changes):
        keys={item['key'] for item in changes}
        if 'region' in keys: self.cancel_region_edit()
        if 'well' in keys: self.cancel_well()
        if 'gas' in keys: self.gas_page.cancel()
        if 'weather' in keys: self.weather_page.cancel()
        if 'population' in keys: self.population_page.discard_changes()
        if 'monitor' in keys: self.monitor_page.discard_changes()
        self._refresh_header(); self.host.refresh()

    def _guard_dirty(self):
        changes=self.unsaved_changes()
        if not changes: return True
        action=self._choose_unsaved_action(changes)
        if action=='cancel': return False
        if action=='save': return self._save_unsaved(changes)
        self._discard_unsaved(changes); return True

    def _handle(self,error):
        if isinstance(error,ValidationError):
            fields={'region_name':'区域名称','east_west_m':'东西覆盖距离','north_south_m':'南北覆盖距离','north_up':'正北方向确认','well_name':'井站名称','x_m':'局部X','y_m':'局部Y','longitude_deg':'经度','latitude_deg':'纬度','control_longitude_deg':'基准井站经度','control_latitude_deg':'基准井站纬度','quality_origin':'资料来源'}
            details='；'.join('/'.join(fields.get(str(x),str(x)) for x in e['loc'])+'：'+e['msg'] for e in error.errors())
            self.host.session.notify(2,'input_invalid','请检查填写内容：'+details)
            self.host.refresh(); return
        if isinstance(error,M1UiError):
            friendly={
                'source_required':'请选择资料类型。',
                'input_missing':error.message,
                'control_point_missing':'请标记基准井站。',
                'north_up_required':'请确认图片上方为北。',
                'number_invalid':'请填写正确的数值。',
                'number_nonfinite':'请填写有限数值。',
                'region_required':'请先选择并保存区域。',
                'well_point_missing':'请在地图上标记井站位置。',
                'save_status_unconfirmed':'保存状态暂时无法确认，请重新打开当前区域核实。',
            }.get(error.code)
            if friendly is None:
                if error.code in {'immutable_version','record_immutable'}:
                    friendly='该区域已经用于计算。本次修改将另存，不影响原有计算结果。'
                elif error.field.startswith('well'):
                    friendly='井站资料保存失败，请检查后重试。'
                else:
                    friendly='区域资料保存失败，原有资料未被修改。请检查输入后重试。'
            LOGGER.warning('M1 UI operation rejected: %s %s',error.code,error.message)
            self.host.session.notify(2,error.code,friendly); self.host.refresh(); return
        LOGGER.error('Unexpected M1 UI error: %r',error,exc_info=True)
        self.host.session.notify(2,'m1_ui_error','区域资料保存失败，原有资料未被修改。请检查输入后重试。'); self.host.refresh()

    def reload(self):
        if self._loading: return
        if (self.region_dirty or self.well_dirty) and not self._guard_dirty(): return
        current=self.region.project.ref if self.region else None
        self._loading=True
        try:
            self.region_list.clear()
            if self.host.session.document and self.host.session.path:
                for ref,name,state in self.manager.list_regions():
                    self.region_list.addItem(name)
                    item=self.region_list.item(self.region_list.count()-1); item.setData(Qt.ItemDataRole.UserRole,ref)
                    if current==ref: self.region_list.setCurrentItem(item)
            if self.region_list.currentRow()<0 and self.region_list.count(): self.region_list.setCurrentRow(0)
            if not self.region_list.count(): self._clear_region_display()
            self.region_dirty=False; self.well_dirty=False
        except (OSError,ValueError) as e: self._handle(e); self._clear_region_display()
        finally: self._loading=False
        if self.region_list.currentRow()>=0: self.select_region(self.region_list.currentRow())
        self._refresh_header()
        if hasattr(self,'gas_page') and not self.gas_page.dirty: self.gas_page.refresh_context(force=True)
        if hasattr(self,'weather_page') and not self.weather_page.dirty: self.weather_page.refresh_context(force=True)
        if hasattr(self,'population_page') and not self.population_page.dirty: self.population_page.refresh_context(force=True)
        if hasattr(self,'monitor_page') and not self.monitor_page.dirty: self.monitor_page.refresh_context(force=True)

    def guard(self):
        return self._guard_dirty()

    def _refresh_header(self):
        super()._refresh_header()
        if self.region and hasattr(self.manager,'loaded') and self.host.session.document:
            a=self.manager.loaded.get((self.host.session.document.workspace_id,self.region.project.ref))
            if a: self.completeness.setText('基础资料状态：'+STATE[a.state])
        if hasattr(self,'gas_page'):
            summary=self.unsaved_summary()
            self.dirty_badge.setText('无未保存修改' if not summary else '未保存：'+summary)

    def _load_region(self,region):
        super()._load_region(region)
        a=self.manager.loaded.get((self.host.session.document.workspace_id,region.project.ref))
        if a:
            self.origin.blockSignals(True); self.origin.setCurrentIndex(self.origin.findData(a.calibration.quality_origin)); self.origin.setEnabled(False); self.origin.blockSignals(False)
            self.completeness.setText('基础资料状态：'+STATE[a.state])
            self._capture_saved_region_state()
        self.select_well(self.well_list.currentRow())
        if hasattr(self,'gas_page') and not self.gas_page.dirty: self.gas_page.refresh_context(force=True)
        if hasattr(self,'weather_page') and not self.weather_page.dirty: self.weather_page.refresh_context(force=True)
        if hasattr(self,'population_page') and not self.population_page.dirty: self.population_page.refresh_context(force=True)
        if hasattr(self,'monitor_page') and not self.monitor_page.dirty: self.monitor_page.refresh_context(force=True)

    def new_region(self):
        # A cancelled new-form action must not discard a retry identity.
        if not self._guard_dirty(): return
        self.region_list.clearSelection(); self.region=None; self.pending_control=None
        self._saved_region_signature=None
        self._clear_forms(); self.region_map.clear_map(); self.well_map.clear_map(); self.well_list.clear()
        self.north_up.setChecked(True); self.region_dirty=True
        self.current_well_ref=None; self.pending_well=None; self.well_dirty=False
        self.origin.blockSignals(True); self.origin.setCurrentIndex(0); self.origin.setEnabled(True); self.origin.blockSignals(False)
        self._region_save_button_text='保存区域'; self.save_region_button.setText(self._region_save_button_text)
        self.manager.begin_region(); self.region_name.setFocus(); self._refresh_header()
        if hasattr(self,'gas_page') and not self.gas_page.dirty: self.gas_page.refresh_context(force=True)
        if hasattr(self,'weather_page') and not self.weather_page.dirty: self.weather_page.refresh_context(force=True)
        if hasattr(self,'population_page') and not self.population_page.dirty: self.population_page.refresh_context(force=True)
        if hasattr(self,'monitor_page') and not self.monitor_page.dirty: self.monitor_page.refresh_context(force=True)

    def reset(self):
        self.manager.loaded.clear()
        super().reset()
        self.origin.blockSignals(True); self.origin.setCurrentIndex(0); self.origin.setEnabled(True); self.origin.blockSignals(False)
        if hasattr(self,'gas_page') and not self.gas_page.dirty: self.gas_page.refresh_context(force=True)
        if hasattr(self,'weather_page') and not self.weather_page.dirty: self.weather_page.refresh_context(force=True)
        if hasattr(self,'population_page') and not self.population_page.dirty: self.population_page.refresh_context(force=True)
        if hasattr(self,'monitor_page') and not self.monitor_page.dirty: self.monitor_page.refresh_context(force=True)

    def save_region(self):
        self.manager.quality_origin=self.origin.currentData()
        if self.region is not None and self.region_dirty and self.host.session.document:
            aggregate=self.manager.loaded.get((self.host.session.document.workspace_id,self.region.project.ref))
            if aggregate is not None and aggregate.state!='draft':
                box=QMessageBox(self)
                box.setWindowTitle('保存区域')
                box.setText('该区域已经用于计算。本次修改将另存，不影响原有计算结果。')
                proceed=box.addButton('继续保存',QMessageBox.ButtonRole.AcceptRole)
                box.addButton('取消',QMessageBox.ButtonRole.RejectRole)
                box.exec()
                if box.clickedButton() is not proceed:
                    return 'cancelled'
                try:
                    self.region=self.manager.revise_region(self.region.project.ref)
                    self._saved_region_signature=None
                except (OSError,ValueError) as error:
                    self._handle(error); return 'failed'
        result=super().save_region()
        if result in ('saved','no_change'): self.host.refresh()
        return result

    def select_well(self,row):
        old=self.current_well_ref
        super().select_well(row)
        if self.well_dirty and self.current_well_ref==old:
            self.well_list.blockSignals(True)
            for i in range(self.well_list.count()):
                if self.well_list.item(i).data(Qt.ItemDataRole.UserRole)==old: self.well_list.setCurrentRow(i)
            self.well_list.blockSignals(False)

    def save_well(self):
        super().save_well()
        if not self.well_dirty and self.region:
            # Re-read the region too, including a moved control point and etag.
            self.region=self.manager.get_region(self.region.project.ref); self._load_region(self.region)
        if hasattr(self,'gas_page') and not self.gas_page.dirty: self.gas_page.refresh_context(force=True)
        if hasattr(self,'weather_page') and not self.weather_page.dirty: self.weather_page.refresh_context(force=True)
        if hasattr(self,'population_page') and not self.population_page.dirty: self.population_page.refresh_context(force=True)
        if hasattr(self,'monitor_page') and not self.monitor_page.dirty: self.monitor_page.refresh_context(force=True)

    def delete_well(self):
        super().delete_well()
        if self.region: self._reload_wells()
        if hasattr(self,'gas_page') and not self.gas_page.dirty: self.gas_page.refresh_context(force=True)

    def validate_region(self):
        if self.region is None or self.region_dirty or self.well_dirty:
            self._handle(M1UiError('unsaved','区域资料','请先保存当前区域和井站修改','完整性校验不会自动保存、审核或发布。')); return
        try:
            self.manager.validate_region(self.region.project.ref); self.reload()
            self.host.session.notify(1,'region_validated','区域完整性已校验；尚未审核、未发布，不可直接进入正式场景。')
            self.host.refresh()
        except (OSError,ValueError) as e: self._handle(e)

    def revise_region(self):
        if not self.region or not self._guard_dirty(): return
        try:
            self.region=self.manager.revise_region(self.region.project.ref)
            self.region_dirty=False; self.well_dirty=False; self.reload()
        except (OSError,ValueError) as e: self._handle(e)

class M1AggregateMainWindow(M1Phase1MainWindow):
    def __init__(self):
        super().__init__()
        # The frozen P1-1 page remains unchanged for its historical launcher.
        # The current integrated application uses a plain-language presentation
        # over the same ScenarioWorkspace validation and persistence boundary.
        from .scenario_engineering_page import EngineeringScenarioPage
        old_scenarios = self.scenarios
        self.scenario_scroll.takeWidget()
        self.scenarios = EngineeringScenarioPage(self)
        self.scenario_scroll.setWidget(self.scenarios)
        old_scenarios.deleteLater()
        old=self.m1_data; self.stack.removeWidget(old); old.deleteLater()
        self.m1_data=AggregateRegionPage(self,self.advanced_dialog)
        self.stack.insertWidget(1,self.m1_data)
        self.limit.setText('模块1已接入区域、井站、气质、气象、人口敏感目标和监测点管理。')
        footnote=self.findChild(QLabel,'SidebarFootnote')
        if footnote is not None: footnote.setText('基础数据管理\n区域、井站、气质、气象、监测点')
        self.refresh()

    def refresh(self):
        super().refresh()
        if hasattr(self,'m1_data'):
            if hasattr(self.m1_data,'unsaved_summary'):
                summary=self.m1_data.unsaved_summary()
                project_state=self.save_badge.text()
                self.save_badge.setText(f'项目：{project_state}｜'+(f'未保存：{summary}' if summary else '无未保存修改'))
            if self.current_page==1:
                self.status.setText('基础数据管理 | 区域、井站、气质、气象、人口敏感目标与监测点')
                self.limit.setText('模块1监测点按当前项目和区域独立保存，可在动态场景中勾选。')
            elif self.current_page==2:
                self.status.setText('泄漏场景设置 | 选择基础资料、填写本次采用值并保存场景')
                self.limit.setText('场景保存与模型计算相互独立；当前页面不会启动求解器。')
            if self.session.messages:
                self.message.setText(self.session.messages[-1].text)
                self.message.setToolTip('\n'.join(item.text for item in self.session.messages))

    def navigate(self,index):
        if hasattr(self,'m1_data') and index==1 and self.current_page==1:
            return # No reload silently discarding unsaved fields on same-page click.
        super().navigate(index)
