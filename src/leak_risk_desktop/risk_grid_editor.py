"""Map-first independent grid editor and explicit population object ledger."""
import math
from PySide6.QtCore import Qt,QTimer
from PySide6.QtGui import QShortcut,QKeySequence
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLabel,QLineEdit,
    QComboBox,QCheckBox,QScrollArea,QSplitter,QTableWidget,QTableWidgetItem,QHeaderView,QFrame,QMessageBox,QAbstractItemView)
from modules.module5_risk.object_population import PopulationPlan,allocate,evaluate_plan,snapshot_objects
from modules.module5_risk.population_geometry import coverage
from .risk_map import RiskMap

class GridEditorMixin:
    def create_grid_editor(self,gl):
        self.population_plan=None;self._allocation_draft={};self.allocation_drafts={};self._filling_population=False
        self.allocation_draft_contexts={};self.manual_population_targets={};self._cell_popup=None
        bar=QHBoxLayout();self.left_toggle=QCheckBox('范围与网格');self.left_toggle.setChecked(True)
        self.right_toggle=QCheckBox('人口分配');self.right_toggle.setChecked(True)
        bar.addWidget(self.left_toggle);bar.addWidget(self.right_toggle)
        self.map_mode=QComboBox()
        for title,key in [('单选网格','single'),('多选网格','multi'),('框选网格（按中心）','box'),('框选评价范围','range'),('选择人口区域','population')]:self.map_mode.addItem(title,key)
        bar.addWidget(self.map_mode);self.add_button(bar,'取消选择',lambda:self.map.clear_selection());bar.addStretch();gl.addLayout(bar)
        self.grid_split=QSplitter(Qt.Orientation.Horizontal);gl.addWidget(self.grid_split,1)
        def panel():
            content=QWidget();layout=QVBoxLayout(content);layout.setContentsMargins(6,4,6,4);layout.setSpacing(6)
            scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setWidget(content);scroll.setMinimumWidth(190)
            return scroll,layout
        self.grid_left,left=panel();self.grid_left.setMinimumWidth(235);self.grid_split.addWidget(self.grid_left)
        self.range_method=QComboBox();self.range_method.addItems(['手动输入坐标','继承整个区域','在底图上框选'])
        left.addWidget(QLabel('评价范围'));left.addWidget(self.range_method)
        self.add_button(left,'以区域范围初始化',self.initialize)
        self.add_button(left,'以所选扩散范围初始化',self.initialize_m3)
        self.range_source=QLabel('项目局部坐标，单位m；原点与基础区域一致。');self.range_source.setWordWrap(True);left.addWidget(self.range_source)
        self.grid_fields={};self.grid_labels={};form=QFormLayout();form.setSpacing(6)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        for key,title in [('xmin','X下界（m）'),('xmax','X上界（m）'),('ymin','Y下界（m）'),('ymax','Y上界（m）'),('dx','X网格尺寸（m）'),('dy','Y网格尺寸（m）')]:
            e=QLineEdit();e.setMinimumWidth(85);e.setMaximumWidth(140);e.setAccessibleName('风险网格 '+title)
            self.grid_fields[key]=e;self.grid_labels[key]=QLabel(title);form.addRow(self.grid_labels[key],e)
            e.textChanged.connect(self.estimate);e.textEdited.connect(self.mark_dirty)
        left.addLayout(form)
        self.height_notice=QLabel('评价高度：0 m（地面）；扩散浓度按本高度自动获取。');self.height_notice.setWordWrap(True);left.addWidget(self.height_notice)
        self.generate_button=self.add_button(left,'生成风险网格',self.generate)
        self.grid_feedback=QLabel('修改尺寸后，点击生成以应用到本次风险设置。')
        self.grid_feedback.setWordWrap(True);left.addWidget(self.grid_feedback)
        self.grid_check=QCheckBox('显示网格');self.grid_check.setChecked(True);self.grid_check.toggled.connect(self.toggle_grid);left.addWidget(self.grid_check)
        self.scale=QLabel('尚未生成独立风险网格');self.scale.setWordWrap(True);left.addWidget(self.scale);left.addStretch()
        self.map=RiskMap();self.grid_split.addWidget(self.map)
        self.grid_right,right=panel();self.grid_split.addWidget(self.grid_right)
        right.addWidget(QLabel('基础人口对象（最大同时人数）'));self.population_objects=QComboBox();self.population_objects.setMinimumContentsLength(8)
        self.population_objects.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon);right.addWidget(self.population_objects)
        self.object_note=QLabel();self.object_note.setWordWrap(True);right.addWidget(self.object_note)
        self.cell=QLabel('已选择 0 格');right.addWidget(self.cell)
        self.add_button(right,'按区域面积比例分配',self.area_population)
        self.allocate_all_button=self.add_button(right,'全部按区域面积比例分配',self.area_all_population)
        self.allocate_all_button.setToolTip('将当前区域全部有有效边界的人口对象按与网格相交面积分配；范围外人口单独保留。不会自动确认人口清单。')
        self.batch_population_note=QLabel();self.batch_population_note.setWordWrap(True);right.addWidget(self.batch_population_note)
        layers=QHBoxLayout();self.population_check=QCheckBox('人口区域');self.population_check.setChecked(True)
        self.population_counts_check=QCheckBox('显示网格人数');layers.addWidget(self.population_check);layers.addWidget(self.population_counts_check);right.addLayout(layers)
        self.population_check.toggled.connect(self.population_layer_changed);self.population_counts_check.toggled.connect(self.population_labels_changed)
        self.manual_target_box=QWidget();mt=QVBoxLayout(self.manual_target_box);mt.setContentsMargins(0,0,0,0)
        text=QLabel('无边界对象：手动确认当前评价范围内目标人口（人）；其余计为范围外，不改原始总人数。');text.setWordWrap(True);mt.addWidget(text)
        self.manual_target=QLineEdit();self.manual_target.setMaximumWidth(150);mt.addWidget(self.manual_target);right.addWidget(self.manual_target_box)
        self.manual_target.textEdited.connect(self.manual_target_edited)
        self.allocation_table=QTableWidget(0,2);self.allocation_table.setHorizontalHeaderLabels(['网格','网格分配人口\n（人）'])
        self.allocation_table.horizontalHeader().setStyleSheet('QHeaderView::section { padding: 4px; }')
        self.allocation_table.verticalHeader().hide()
        self.allocation_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.allocation_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.allocation_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.allocation_table.setMinimumHeight(150);right.addWidget(self.allocation_table,1)
        self.add_button(right,'应用手动调整',self.apply_manual_population)
        self.add_button(right,'取消当前对象编辑',self.discard_population_edit)
        self.allocation_total=QLabel();self.allocation_total.setWordWrap(True);right.addWidget(self.allocation_total)
        self.inventory=QCheckBox('已核对本范围\n人口对象清单完整');self.inventory.setToolTip('确认后，全部范围内对象完成分配时，未分配到人口的网格才明确为零。范围外对象单独列示，不摊入。');right.addWidget(self.inventory)
        note=QLabel('面积分配假设区域内人口密度均匀，非标准强制规定。地图显示已分配合计（含当前草稿），未分配不视为零；表格/双击只编辑当前对象。');note.setWordWrap(True);right.addWidget(note)
        self.pop_note=QLabel();self.pop_note.setWordWrap(True);right.addWidget(self.pop_note)
        self.add_button(right,'前往管理人口与敏感点',lambda:self.host.navigate(1))
        self.grid_split.setChildrenCollapsible(True);self.grid_split.setStretchFactor(1,1);self.grid_split.setSizes([240,1100,260])
        self.left_toggle.toggled.connect(self.grid_left.setVisible);self.right_toggle.toggled.connect(self.grid_right.setVisible)
        self.map_mode.currentIndexChanged.connect(lambda:self.set_map_mode())
        self.range_method.activated.connect(self.range_mode_changed)
        self.map.range_selected.connect(self.range_picked);self.map.selection_changed.connect(self.selection_changed)
        self.map.population_selected.connect(self.population_picked);self.map.cell_edit_requested.connect(self.open_cell_editor)
        self.map.cell_selected.connect(lambda pid:self.cell.setText(f'已选择 {len(self.map.selection)} 格'))
        self.population_objects.currentIndexChanged.connect(self.show_population_object)
        self.allocation_table.itemChanged.connect(self.population_cell_edited);self.inventory.toggled.connect(self.inventory_changed)
        self.allocation_table.currentCellChanged.connect(self.table_cell_selected)
        self._preview_timer=QTimer(self);self._preview_timer.setSingleShot(True);self._preview_timer.setInterval(150)
        self._preview_timer.timeout.connect(lambda:self.map.draw())

    def layout_grid_fields(self):pass

    def set_map_mode(self):self.map.mode=self.map_mode.currentData()

    def range_mode_changed(self,index):
        if index==1:self.action(self.initialize)
        elif index==2:self.map_mode.setCurrentIndex(self.map_mode.findData('range'))
        else:self.map_mode.setCurrentIndex(0)

    def range_picked(self,bounds):
        self.range_method.setCurrentIndex(2)
        self._loading=True
        try:
            for key,value in zip(('xmin','xmax','ymin','ymax'),bounds):self.grid_fields[key].setText(format(value,'.12g'))
        finally:self._loading=False
        self.range_source.setText('底图框选范围；可继续手动微调。局部坐标m。');self.estimate();self.mark_dirty()

    def estimate(self):
        if self._loading or not hasattr(self,'scale'):return
        try:
            v={k:float(e.text()) for k,e in self.grid_fields.items()}
            if not all(math.isfinite(n) for n in v.values()) or v['dx']<=0 or v['dy']<=0 or v['xmax']<=v['xmin'] or v['ymax']<=v['ymin']:raise ValueError()
            count=math.ceil((v['xmax']-v['xmin'])/v['dx'])*math.ceil((v['ymax']-v['ymin'])/v['dy'])
            area=(v['xmax']-v['xmin'])*(v['ymax']-v['ymin'])
            pending=not self.config or any(getattr(self.config,k)!=n for k,n in v.items())
            from modules.module5_risk.independent_grid import MAX_RISK_CELLS,MAX_RISK_WORK
            self.scale.setText(f'{"待应用设置" if pending else "当前已生成网格"}：{count:,}格\nX {v["dx"]:g} m × Y {v["dy"]:g} m\n面积 {area:g} m² · 上限{MAX_RISK_CELLS:,}格\n场景×评价点上限{MAX_RISK_WORK:,}；边缘保留实际边界。')
            if pending:
                self.grid_feedback.setText(f'尚未应用：预计{count:,}格。'+('超过上限，需调整范围或尺寸；原网格保留。' if count>MAX_RISK_CELLS else '请点击生成风险网格。'))
            self.map.pending_bounds=tuple(v[k] for k in ('xmin','xmax','ymin','ymax')) if pending else None
        except (ValueError,OverflowError):self.scale.setText('范围/尺寸待补齐；当前旧网格未改变。');self.map.pending_bounds=None
        if hasattr(self,'_preview_timer'):self._preview_timer.start()

    def restore_population_plan(self,saved):
        self.base_sync_history=list(saved.get('base_sync_history',[]))
        self.batch_population_note.clear()
        # Historical atoms are kept verbatim until the user explicitly adopts
        # the new allocation method; never assign them to guessed objects.
        raw=saved.get('population_plan')
        self.population_plan=PopulationPlan.model_validate(raw) if raw is not None else None
        if self.population_plan:self.population_plan=self.population_plan.model_copy(update={'policy':'object_area_v2'})
        self.allocation_drafts=saved.get('allocation_drafts',{})
        self.allocation_draft_contexts=saved.get('allocation_draft_contexts',{})
        self.manual_population_targets=saved.get('manual_population_targets',{})
        if self.population_plan is None and not self.population:self.population_plan=PopulationPlan(objects=snapshot_objects(self.context))
        self.refresh_population_objects()
        prefs=saved.get('grid_display',{})
        self.grid_check.setChecked(prefs.get('show_grid',True));self.left_toggle.setChecked(prefs.get('left',True));self.right_toggle.setChecked(prefs.get('right',True))
        show_population=bool(prefs.get('show_population',True))
        show_population_counts=bool(prefs.get('show_population_counts',False))
        # Do not depend on QCheckBox::toggled during project restore: a checkbox
        # may already have the requested value while the map has just loaded a
        # different project/context.  Synchronise both independent layers
        # explicitly and redraw once.
        self.population_check.blockSignals(True);self.population_counts_check.blockSignals(True)
        self.population_check.setChecked(show_population);self.population_counts_check.setChecked(show_population_counts)
        self.population_check.blockSignals(False);self.population_counts_check.blockSignals(False)
        self.map.show_population=show_population;self.map.show_population_counts=show_population_counts;self.map.draw()
        index=self.population_objects.findData(prefs.get('selected_population'))
        if index>=0:self.population_objects.setCurrentIndex(index)

    def population_layer_changed(self,value):self.map.set_population_region_visible(value);self.mark_dirty()
    def population_labels_changed(self,value):self.map.set_population_count_labels_visible(value);self.mark_dirty()
    def population_picked(self,oid):self.population_objects.setCurrentIndex(self.population_objects.findData(oid))

    def refresh_population_objects(self):
        objects=snapshot_objects(self.context) if self.context else ()
        if self.population_plan is not None:
            from .population_sync import reconcile_population
            self.population_plan,changes=reconcile_population(self.population_plan,objects,self.config)
            if changes:
                from .trial_service import utc
                self.base_sync_history=getattr(self,'base_sync_history',[])+[dict(time=utc(),changes=changes)]
                for change in changes:
                    oid=change['object_id']
                    change['previous_draft']=self.allocation_drafts.get(oid)
                    change['previous_draft_context']=self.allocation_draft_contexts.get(oid)
                    change['previous_manual_target']=self.manual_population_targets.get(oid)
                    self.allocation_drafts.pop(oid,None);self.allocation_draft_contexts.pop(oid,None)
                    self.manual_population_targets.pop(oid,None)
                self.dirty=True
                self.batch_population_note.setText('已同步最新基础人口资料：'+ '；'.join(
                    c['name']+{'removed':'已退出当前分配','updated_area':'已按最新资料重分配',
                    'needs_allocation':'请按最新资料重新分配','added':'新增，请分配并核对清单'}[c['action']] for c in changes)
                    +'。社会风险需要重新计算；请保存风险设置，旧分配保留在变更记录及历史输入中。')
        old=self.population_objects.currentData();self.population_objects.blockSignals(True);self.population_objects.clear()
        for p in objects:self.population_objects.addItem(f'{p.name} · {p.total:g}人',p.object_id)
        self.population_objects.setCurrentIndex(max(0,self.population_objects.findData(old)));self.population_objects.blockSignals(False)
        self.inventory.blockSignals(True);self.inventory.setChecked(bool(self.population_plan and self.population_plan.inventory_confirmed));self.inventory.blockSignals(False)
        self.show_population_object()

    def selected_population_object(self):
        oid=self.population_objects.currentData()
        return next((p for p in snapshot_objects(self.context) if p.object_id==oid),None) if self.context else None

    def show_population_object(self,*args):
        self.close_cell_editor()
        obj=self.selected_population_object();self._allocation_draft={}
        if obj and self.population_plan:
            row=next((a for a in self.population_plan.allocations if a.source.object_id==obj.object_id),None)
            if row and self.config and row.grid_sha256==self.config.sha256() and row.source==obj and row.method!='uniform' and row.target_people is not None:self._allocation_draft=dict(row.cells)
        if obj and obj.object_id in self.allocation_drafts:self._allocation_draft=dict(self.allocation_drafts[obj.object_id])
        self.map.selected_population=obj.object_id if obj else None
        self.manual_target_box.setVisible(bool(obj and not obj.polygons));self.manual_target.setText(self.manual_population_targets.get(obj.object_id,'') if obj else '')
        self.object_note.setText(f'{obj.name}：总人数 {obj.total:g}人' if obj else '尚无人口资料，请到“2 人口与敏感目标”录入。')
        self.fill_allocation_table();self.population_summary()

    def fill_allocation_table(self):
        self._filling_population=True;self.allocation_table.setRowCount(0)
        keys=set(self._allocation_draft)
        if self.config:keys.update(self.map.selection)
        self._table_rows={}
        for i,pid in enumerate(sorted(keys,key=lambda k:tuple(int(v) for v in k.split(':')[1:]))):
            value=self._allocation_draft.get(pid,'')
            self.allocation_table.insertRow(i);key=QTableWidgetItem(pid);key.setFlags(key.flags() & ~Qt.ItemFlag.ItemIsEditable);self.allocation_table.setItem(i,0,key)
            cell=QTableWidgetItem(f'{value:.2f}' if isinstance(value,(float,int)) else str(value));cell.setToolTip(f'未舍入值：{value!r}');self.allocation_table.setItem(i,1,cell)
            self._table_rows[pid]=i
        self._filling_population=False;self.allocation_sum()

    def population_cell_edited(self,item):
        if self._filling_population or item.column()!=1:return
        pid=self.allocation_table.item(item.row(),0).text()
        try:self.require_editable_allocation()
        except ValueError as exc:self.note.setText(str(exc));self.fill_allocation_table();return
        try:
            value=float(item.text())
            if not math.isfinite(value):value=item.text()
        except ValueError:value=item.text()
        self._allocation_draft[pid]=value
        self.record_population_draft();self.allocation_sum();self.update_population_map();self.mark_dirty()

    def allocation_sum(self):
        obj=self.selected_population_object()
        try:
            values=list(self._allocation_draft.values())
            if any(not isinstance(v,(float,int)) or not math.isfinite(v) or v<0 for v in values):raise ValueError()
            total=math.fsum(values);target=self.population_target(obj) if obj else None
            self.allocation_total.setText(f'草稿合计 {total:.12g}人'+(f'\n范围内目标 {target:.12g} · 差额 {total-target:+.12g}人\n范围外 {obj.total-target:.12g}人（不自动调整）' if target is not None else '\n请明确范围内守恒目标'))
        except (TypeError,ValueError):self.allocation_total.setText('网格分配人口：请填写有限非负人数。')

    def selection_changed(self,ids):
        self.cell.setText(f'已选择 {len(ids)} 格'+(' · '+next(iter(ids)) if len(ids)==1 else ''))
        self.fill_allocation_table()
        if ids:
            pid=self.map.selected if self.map.selected in ids else next(iter(ids));row=self._table_rows.get(pid)
            if row is not None:
                self._filling_population=True;self.allocation_table.setCurrentCell(row,1);self.allocation_table.scrollToItem(self.allocation_table.item(row,0));self._filling_population=False
                self.reveal_population_row(pid)
                # A newly inserted table row can move after the outer scroll
                # layout is activated. Reveal that row, not the whole table.
                QTimer.singleShot(0,lambda key=pid:self.reveal_population_row(key))

    def reveal_population_row(self,pid):
        row=self._table_rows.get(pid)
        if row is None or self.map.selected!=pid or not self.isVisible():return
        item=self.allocation_table.item(row,0)
        self.allocation_table.scrollToItem(item)
        rect=self.allocation_table.visualItemRect(item)
        pos=self.allocation_table.viewport().mapTo(self.grid_right.widget(),rect.center())
        self.grid_right.ensureVisible(pos.x(),pos.y(),0,max(20,rect.height()))

    def table_cell_selected(self,row,col,*unused):
        if self._filling_population or row<0:return
        pid=self.allocation_table.item(row,0).text()
        self.map.selection={pid};self.map.selected=pid;self.cell.setText('已选择 1 格 · '+pid);self.map.draw()

    def require_current_grid(self):
        if not self.config:raise ValueError('请先生成风险网格。')
        if any(v!=getattr(self.config,k) for k,v in self.grid_numbers().items()):raise ValueError('评价范围或网格尺寸待应用，请先生成风险网格。')

    def population_target(self,obj):
        if not obj or not self.config:return None
        if obj.polygons:return coverage(self.config,obj)['target_people']
        text=self.manual_population_targets.get(obj.object_id,'')
        try:
            value=float(text)
            return value if math.isfinite(value) and 0<=value<=obj.total else None
        except (ValueError,TypeError):return None

    def manual_target_edited(self,text):
        obj=self.selected_population_object()
        if obj:
            self.manual_population_targets[obj.object_id]=text
            # A target edit cannot rebind stale cells to a new geometry/grid.
            try:self.require_editable_allocation()
            except ValueError as exc:self.note.setText(str(exc));self.mark_dirty();return
            self.record_population_draft();self.allocation_sum();self.mark_dirty()

    def draft_context(self,obj):return dict(grid=self.config.sha256(),source=obj.sha256())

    def record_population_draft(self):
        obj=self.selected_population_object()
        if obj and self.config:
            self.allocation_drafts[obj.object_id]=dict(self._allocation_draft)
            self.allocation_draft_contexts[obj.object_id]=self.draft_context(obj)

    def require_editable_allocation(self):
        self.require_current_grid();obj=self.selected_population_object()
        if not obj:raise ValueError('请先选择人口对象。')
        if obj.object_id in self.allocation_drafts:
            if self.allocation_draft_contexts.get(obj.object_id)!=self.draft_context(obj):raise ValueError('人口草稿对应的网格或边界已变化，请先取消当前对象编辑并重新分配。')
        elif self.population_plan:
            a=next((a for a in self.population_plan.allocations if a.source.object_id==obj.object_id),None)
            if a and (a.grid_sha256!=self.config.sha256() or a.source!=obj or a.method=='uniform' or a.target_people is None):raise ValueError('旧分配已失效，请按区域面积重新分配；无边界对象请先取消当前对象编辑并明确手动目标。')

    def close_cell_editor(self):
        if self._cell_popup:self._cell_popup.close();self._cell_popup.deleteLater();self._cell_popup=None

    def open_cell_editor(self,pid,position):
        try:self.require_editable_allocation()
        except ValueError as exc:self.note.setText(str(exc));return
        self.close_cell_editor();obj=self.selected_population_object();binding=self.draft_context(obj)
        popup=QFrame(self.map.canvas,Qt.WindowType.Popup);self._cell_popup=popup;popup.setFrameShape(QFrame.Shape.StyledPanel)
        layout=QVBoxLayout(popup);label=QLabel(f'{obj.name}在该网格分配人数（人）');layout.addWidget(label)
        edit=QLineEdit();edit.setObjectName('PopulationCellEditor');edit.setMinimumWidth(180);value=self._allocation_draft.get(pid,'');edit.setText(str(value));layout.addWidget(edit)
        error=QLabel('回车确认草稿 · Esc取消');layout.addWidget(error)
        def confirm():
            current=self.selected_population_object()
            if not current or current.object_id!=obj.object_id or not self.config or self.draft_context(current)!=binding:self.close_cell_editor();return
            try:
                number=float(edit.text())
                if not math.isfinite(number) or number<0:raise ValueError()
            except ValueError:error.setText('请输入有限非负人数');return
            self._allocation_draft[pid]=number;self.record_population_draft();self.fill_allocation_table();self.selection_changed({pid});self.update_population_map();self.mark_dirty();self.close_cell_editor()
        edit.returnPressed.connect(confirm);QShortcut(QKeySequence('Esc'),popup,activated=self.close_cell_editor)
        from PySide6.QtCore import QPoint
        popup.adjustSize();popup.move(self.map.canvas.mapToGlobal(QPoint(round(position[0]),round(position[1]))));popup.show();edit.setFocus();edit.selectAll()

    def discard_population_edit(self):
        obj=self.selected_population_object()
        if obj:
            self.allocation_drafts.pop(obj.object_id,None);self.allocation_draft_contexts.pop(obj.object_id,None)
            row=next((a for a in self.population_plan.allocations if a.source.object_id==obj.object_id),None) if self.population_plan else None
            if row and self.config and (row.grid_sha256!=self.config.sha256() or row.source!=obj or row.method=='uniform' or row.target_people is None):
                self.allocation_drafts[obj.object_id]={};self.allocation_draft_contexts[obj.object_id]=self.draft_context(obj)
        self.show_population_object();self.mark_dirty()

    def area_population(self):
        obj=self.selected_population_object()
        if obj and self.population_plan:
            row=next((a for a in self.population_plan.allocations if a.source.object_id==obj.object_id),None)
            if obj.object_id in self.allocation_drafts or (row and row.method=='manual'):
                if QMessageBox.question(self,'重新按面积分配',f'将替换“{obj.name}”当前手动修正或草稿，其他对象不受影响。是否继续？')!=QMessageBox.StandardButton.Yes:return
        self.commit_allocation('area',None)
    def apply_manual_population(self):self.commit_allocation('manual',self._allocation_draft)

    def area_all_population(self):
        self.refresh_population_objects()
        self.require_current_grid()
        objects=snapshot_objects(self.context)
        if not objects:raise ValueError('当前区域没有基础人口对象，请先在基础数据管理中录入。')
        plan=self.population_plan or PopulationPlan(objects=objects)
        candidates={};skipped=[]
        self.allocate_all_button.setEnabled(False)
        try:
            # Prepare each result without mutating the editor. Failed objects
            # retain their previous allocation and draft, never become zeros.
            for index,obj in enumerate(objects,1):
                self.batch_population_note.setText(f'正在按面积分配 {index}/{len(objects)}：{obj.name}')
                self.batch_population_note.repaint()
                try:candidates[obj.object_id]=allocate(self.config,obj,method='area')
                except ValueError as exc:skipped.append(f'{obj.name}：{exc}')
            if not candidates:
                self.batch_population_note.setText('未应用分配；全部对象需核对。\n'+'\n'.join(skipped));return
            manual=[a.source.name for a in plan.allocations if a.source.object_id in candidates and a.method=='manual']
            drafts=[o.name for o in objects if o.object_id in candidates and o.object_id in self.allocation_drafts]
            legacy=self.population_plan is None and bool(self.population)
            if manual or drafts or legacy:
                detail=f'将按面积重新分配{len(candidates)}个人口对象。'
                if manual or drafts:detail+='以下对象的手动修正或草稿将被替换：'+'、'.join(dict.fromkeys(manual+drafts))+'。'
                if legacy:detail+='旧版空间人口保留供历史回读，本次计算改用对象分配。'
                if QMessageBox.question(self,'全部按区域面积分配',detail+'未成功对象保持原状。是否继续？')!=QMessageBox.StandardButton.Yes:
                    self.batch_population_note.setText('已取消批量分配；原分配及草稿保持不变。');return
            allocations=tuple(a for a in plan.allocations if a.source.object_id not in candidates)+tuple(candidates.values())
            self.population_plan=plan.model_copy(update={'policy':'object_area_v2','objects':objects,'allocations':allocations})
            for oid in candidates:
                self.allocation_drafts.pop(oid,None);self.allocation_draft_contexts.pop(oid,None)
            self.show_population_object();self.mark_dirty();self.capture()
            message=f'已按面积分配 {len(candidates)}/{len(objects)} 个对象。请保存风险设置。'
            if skipped:message+='\n以下对象未应用，原分配保留：\n'+'\n'.join(skipped)
            if not self.population_plan.inventory_confirmed:message+='\n仍需核对并确认人口对象清单完整。'
            self.batch_population_note.setText(message);self.note.setText('批量人口分配已应用；请保存风险设置并重新计算社会风险。')
        finally:self.allocate_all_button.setEnabled(True)

    def commit_allocation(self,method,cells):
        self.require_current_grid();obj=self.selected_population_object()
        if obj is None:raise ValueError('请先选择基础人口对象。')
        if method=='manual':self.require_editable_allocation()
        a=allocate(self.config,obj,cells,method,manual_target=self.population_target(obj))
        if self.population_plan is None and self.population:
            from PySide6.QtWidgets import QMessageBox
            if QMessageBox.question(self,'采用对象分配','旧版空间人口将保留在项目中供历史回读，本次计算改用对象分配；不会合并或猜测原对象归属。是否继续？')!=QMessageBox.StandardButton.Yes:return
        plan=self.population_plan or PopulationPlan(objects=snapshot_objects(self.context))
        self.population_plan=plan.model_copy(update={'policy':'object_area_v2','allocations':tuple(v for v in plan.allocations if v.source.object_id!=obj.object_id)+(a,)})
        self.allocation_drafts.pop(obj.object_id,None)
        self.allocation_draft_contexts.pop(obj.object_id,None)
        self.show_population_object();self.mark_dirty();self.capture();self.note.setText('人口分配已应用；依赖原分配的社会风险需重新计算。个人风险公式不含人口。')

    def inventory_changed(self,value):
        if self._loading:return
        if self.population_plan is None:self.inventory.blockSignals(True);self.inventory.setChecked(False);self.inventory.blockSignals(False);return
        self.population_plan=self.population_plan.model_copy(update={'inventory_confirmed':value});self.population_summary();self.mark_dirty()

    def population_summary(self):
        if not hasattr(self,'pop_note'):return
        if not self.config:self.pop_note.setText('请先生成风险网格；人口未分配不代表零。');return
        if self.population_plan is None:
            self.pop_note.setText('已保留旧版空间人口。尚未归属到对象；选择基础对象并明确应用新分配后，本次计算才切换为对象方式。');return
        _,audit=evaluate_plan(self.config,self.population_plan);obj=self.selected_population_object()
        state=audit['states'].get(obj.object_id,'未分配') if obj else '无对象'
        if obj:
            row=next((a for a in self.population_plan.allocations if a.source.object_id==obj.object_id),None)
            assigned=math.fsum(row.cells.values()) if row and state in ('已分配','已明确为零','部分覆盖，已分配','评价范围外') else 0.
            target=audit.get('targets',{}).get(obj.object_id,{}).get('target_people')
            short_state=state if len(state)<55 else '边界无效，请到基础数据管理核对'
            self.object_note.setText(f'{obj.name}：总人数 {obj.total:g}人\n已应用 {assigned:.12g}人 · {short_state}'+(f'\n范围内 {target:.12g} · 范围外 {obj.total-target:.12g}人' if target is not None else '\n范围内目标待明确'))
            self.object_note.setToolTip(state)
        outside=f'{audit["outside_people"]:.12g}人' if audit['outside_people'] is not None else '待核对（边界或目标未确认）'
        short_state=state if len(state)<55 else '边界待核对（详情见上方）'
        self.pop_note.setText(f'当前对象：{short_state}\n全局总人数 {audit["source_people"]:g} · 已分配 {audit["allocated_people"]:.12g}\n范围外 {outside}\n'+('人口分配完整（用户已确认清单）' if audit['complete'] else '社会风险待完善'))
        self.pop_note.setToolTip('；'.join(audit['issues']))
        self.update_population_map()

    def update_population_map(self):
        counts={}
        if self.config and self.population_plan:
            _,audit=evaluate_plan(self.config,self.population_plan)
            for a in self.population_plan.allocations:
                if audit['states'].get(a.source.object_id) in ('已分配','部分覆盖，已分配','已明确为零','评价范围外'):
                    for pid,n in a.cells.items():counts[pid]=counts.get(pid,0.)+n
            obj=self.selected_population_object()
            if obj and obj.object_id in self.allocation_drafts and self.allocation_draft_contexts.get(obj.object_id)==self.draft_context(obj):
                old=next((a for a in self.population_plan.allocations if a.source.object_id==obj.object_id),None)
                if old and audit['states'].get(obj.object_id) in ('已分配','部分覆盖，已分配','已明确为零','评价范围外'):
                    for pid,n in old.cells.items():counts[pid]-=n
                for pid,n in self._allocation_draft.items():
                    if type(n) in (float,int) and math.isfinite(n) and n>=0:counts[pid]=counts.get(pid,0.)+n
        self.map.population_counts=counts;self.map.draw()
