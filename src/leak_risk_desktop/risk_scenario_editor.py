"""Type-specific compact risk form. Numeric policy lives in the M5 service."""
from common import feature_flags as features
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QGroupBox,
    QLabel,QLineEdit,QTableWidget,QTableWidgetItem,QHeaderView,QRadioButton,QButtonGroup,QScrollArea,QBoxLayout)
from modules.module5_risk.scenario_frequency import fields,evaluate,exposure_seconds,number,LABELS,POLICY,TOXIC_POLICY,CONDITIONAL_DELAY,BRANCH_NOTE

NAMES={'toxic_dispersion':'稳态有毒气体扩散','jet_fire':'喷射火','fireball':'火球','vce':'蒸气云爆炸'}


class ScenarioEditorMixin:
    def create_scenario_editor(self, layout):
        self._form_row=-1;self._form_loading=False
        hint=QLabel('点击左侧圆形按钮，单选一个独立后果来源进行风险计算。该场景的风玫瑰多组天气仍全部按原规则参与；多个已完成风险结果请到“5 场景风险叠加”选择。')
        hint.setWordWrap(True);layout.addWidget(hint)
        actions=QHBoxLayout()
        self.selection_count=QLabel('尚未选择本次计算来源')
        actions.addWidget(self.selection_count);actions.addStretch();layout.addLayout(actions)
        self.sources=QTableWidget(0,3)
        self.sources.setHorizontalHeaderLabels(['单选','事故场景 / 后果来源','事故类型'])
        self.sources.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.sources.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.sources.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.ResizeToContents)
        self.sources.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)
        self.sources.horizontalHeader().setSectionResizeMode(2,QHeaderView.ResizeMode.ResizeToContents)
        self.sources.setMinimumHeight(115);self.sources.setMaximumHeight(170)
        layout.addWidget(self.sources)
        area=self.scenario_scroll=QScrollArea();area.setWidgetResizable(True);area.setFrameShape(QScrollArea.Shape.NoFrame)
        content=QWidget();outer=QVBoxLayout(content);outer.setContentsMargins(0,4,0,0)
        self.source_status=QLabel('请选择事故场景。');self.source_status.setWordWrap(True);outer.addWidget(self.source_status)
        self.scenario_groups=QBoxLayout(QBoxLayout.Direction.LeftToRight);outer.addLayout(self.scenario_groups)
        self.frequency_group=QGroupBox('当前场景 · 频率与概率');form=QFormLayout(self.frequency_group)
        self.frequency_fields={};self.frequency_labels={}
        for key in fields('vce'):
            line=QHBoxLayout();edit=QLineEdit();edit.setMaximumWidth(170);edit.setMinimumWidth(120)
            edit.setAccessibleName(LABELS[key]);edit.setPlaceholderText('待填写')
            line.addWidget(edit);line.addWidget(QLabel('次/年' if key=='frequency' else '0～1'));line.addStretch()
            label=QLabel(LABELS[key]);form.addRow(label,line)
            self.frequency_fields[key]=edit;self.frequency_labels[key]=label
            edit.textChanged.connect(self.scenario_edit_changed)
        self.frequency_form=form
        self.joint_frequency=QLabel('待补齐参数');self.joint_frequency.setWordWrap(True)
        form.addRow(QLabel('联合频率（次/年）'),self.joint_frequency)
        self.scenario_groups.addWidget(self.frequency_group)
        self.effect_group=QGroupBox('当前场景 · 死亡概率计算参数');effect=QFormLayout(self.effect_group)
        self.effect_model=QLabel();self.effect_model.setWordWrap(True);effect.addRow('死亡概率模型',self.effect_model)
        self.spatial_data=QLabel();self.spatial_data.setWordWrap(True);effect.addRow('上游继承（只读）',self.spatial_data)
        self.coefficients=QLabel();self.coefficients.setWordWrap(True);effect.addRow('物质参数（只读）',self.coefficients)
        self.exposure=QLineEdit();self.exposure.setMaximumWidth(170);self.exposure.setAccessibleName('风险暴露时间')
        self.exposure_label=QLabel('暴露时间');effect.addRow(self.exposure_label,self.exposure)
        self.effective_time=QLabel();effect.addRow('有效暴露时间',self.effective_time)
        self.effect_form=effect
        self.exposure.textChanged.connect(self.scenario_edit_changed)
        self.scenario_groups.addWidget(self.effect_group)
        self.scenario_groups.setStretch(0,1);self.scenario_groups.setStretch(1,1)
        self.branch_note=QLabel();self.branch_note.setWordWrap(True);outer.addWidget(self.branch_note)
        outer.addStretch();area.setWidget(content);layout.addWidget(area,1)
        self.sources.currentCellChanged.connect(lambda row,*_:self.show_scenario(row))
        self.frequency_group.setEnabled(False);self.effect_group.setEnabled(False)

    def layout_scenario_editor(self):
        self.scenario_groups.setDirection(QBoxLayout.Direction.LeftToRight if self.width()>=1050 else QBoxLayout.Direction.TopToBottom)
        self.sources.setMaximumHeight(120 if self.height()<750 else 170)

    def fill_sources(self):
        previous=getattr(self,'_viewed_task',None);scene=getattr(self,'_viewed_scene',None)
        old_group=getattr(self,'source_choices',None)
        if old_group is not None:old_group.deleteLater()
        self.source_choices=QButtonGroup(self);self.source_choices.setExclusive(True)
        selected_count=sum(bool(r.get('selected')) for r in self._rows)
        self._form_loading=True;self.sources.blockSignals(True);self.sources.setRowCount(0)
        self.sources.setRowCount(len(self._rows))
        for i,row in enumerate(self._rows):
            check=QRadioButton();check.setAccessibleName('单选后果来源：'+row.get('name',row['task']))
            self.source_choices.addButton(check,i)
            # Do not silently choose one member of a historical multi-source draft.
            check.setChecked(selected_count==1 and row.get('selected',False))
            check.toggled.connect(lambda checked,r=row:self.select_risk_row(r,checked))
            self.sources.setCellWidget(i,0,check)
            for col,text in ((1,row.get('name',row['task'])),(2,NAMES.get(row.get('kind'),'不支持'))):
                w=QTableWidgetItem(text);w.setFlags(w.flags() & ~Qt.ItemFlag.ItemIsEditable);self.sources.setItem(i,col,w)
            self.sources.item(i,1).setToolTip('结果：'+row['task']+'\n'+('有效' if row.get('state')=='succeeded' else str(row.get('state'))))
        self.sources.blockSignals(False);self._form_loading=False
        self.update_selection_count()
        index=next((i for i,r in enumerate(self._rows) if r['task']==previous or (scene is not None and r.get('scene_key')==scene)),0) if self._rows else -1
        self.sources.setCurrentCell(index,1);self.show_scenario(index)

    def select_risk_row(self,row,checked):
        if checked:
            for other in self._rows:other['selected']=other is row
            self.sources.setCurrentCell(next(i for i,r in enumerate(self._rows) if r is row),1)
        else:row['selected']=False
        self.update_selection_count();self.mark_dirty()

    def update_selection_count(self):
        selected=[r for r in self._rows if r.get('selected')]
        self.selection_count.setText('历史设置含多个来源，请重新单选本次计算来源；历史结果保留。' if len(selected)>1 else
            '本次计算来源：'+selected[0].get('name',selected[0]['task']) if selected else '尚未选择本次计算来源')

    def show_scenario(self,index):
        self._form_row=index;self._form_loading=True
        active=0<=index<len(self._rows)
        self._viewed_task=self._rows[index]['task'] if active else None
        self._viewed_scene=self._rows[index].get('scene_key') if active else None
        self.frequency_group.setEnabled(active);self.effect_group.setEnabled(active)
        try:
            if not active:
                self.source_status.setText('暂无可用场景，请先完成同区域稳态扩散或火灾爆炸计算。')
                for edit in self.frequency_fields.values():edit.clear()
                self.exposure.clear();self.effect_model.clear();self.spatial_data.clear();self.coefficients.clear();self.effective_time.clear();self.joint_frequency.setText('待选择场景');self.branch_note.clear();return
            row=self._rows[index];kind=row['kind'];keys=fields(kind)
            self.source_status.setText(row.get('name',row['task'])+' · '+NAMES[kind]+' · '+('有效后果结果' if row.get('state')=='succeeded' else str(row.get('state'))))
            self.source_status.setToolTip('后果来源：'+row['task'])
            for key,edit in self.frequency_fields.items():
                field = CONDITIONAL_DELAY if kind=='toxic_dispersion' and key=='delayed_probability' else key
                self.frequency_form.setRowVisible(self.frequency_labels[key],field in keys)
                edit.setText(str(row.get(field,'') if row.get(field) is not None else ''))
            thermal=kind in ('jet_fire','fireball');toxic=kind=='toxic_dispersion'
            self.effect_model.setText('H₂S毒性Probit模型' if toxic else '热辐射Probit模型' if thermal else '爆炸超压Probit模型')
            self.spatial_data.setText('硫化氢 · 浓度C（mg/m³）\n模块3风险网格位置数据' if toxic else '入射热通量Q（W/m²）\n模块4空间数据；kW/m²先换算' if thermal else '峰值侧向表超压P（Pa）\n模块4空间数据；kPa先换算')
            self.spatial_data.setToolTip('按风险位置读取原始后果及有效掩码；不是全域常数。\n结果：'+row['task'])
            self.coefficients.setText('H₂S：a=−11.5，b=1，n=1.9\n软件自动提供 · 稳态毒性筛查' if toxic else '−36.38，2.56，指数4/3' if thermal else '−77.1，6.91')
            self.effect_form.setRowVisible(self.exposure_label,kind!='vce')
            self.effect_form.setRowVisible(self.effective_time,kind!='vce')
            self.exposure_label.setText('暴露时间（min，最大30 min）' if toxic else '暴露时间（s）')
            value=row.get('exposure_s','')
            if toxic and str(value).strip():
                try:value=f'{float(value)/60:.12g}'
                except (ValueError,TypeError):pass
            self.exposure.setText(str(value))
            legacy='旧联合概率不能反推出各原始概率，请补齐；旧值已保留。' if 'probability' in row and any(str(row.get(k,'')).strip()=='' for k in keys) else ''
            self.branch_note.setText(row.get('migration_note','')+legacy+(BRANCH_NOTE if toxic else '延迟点火概率指“未立即点火条件下”的概率；气象权重只计一次。' if kind=='vce' else '采用立即点火分支，不使用延迟点火概率。同一初始事故不能同时重复分配给喷射火与火球。'))
        finally:self._form_loading=False
        self.update_scenario_summary();self.layout_scenario_editor()

    def scenario_edit_changed(self,*args):
        if self._form_loading or self._loading or not 0<=self._form_row<len(self._rows):return
        row=self._rows[self._form_row]
        sender=self.sender()
        for key in fields(row['kind']):
            widget=self.frequency_fields['delayed_probability' if key==CONDITIONAL_DELAY else key]
            if sender is widget:row[key]=widget.text()
        if row['kind']!='vce' and sender is self.exposure:
            value=self.exposure.text()
            if row['kind']=='toxic_dispersion' and value.strip():
                try:value=str(float(value)*60)
                except ValueError:pass
            row['exposure_s']=value
        row['frequency_policy']=TOXIC_POLICY if row['kind']=='toxic_dispersion' else POLICY;self.mark_dirty();self.update_scenario_summary()

    def update_scenario_summary(self):
        if not 0<=self._form_row<len(self._rows):return
        row=self._rows[self._form_row]
        try:
            _,_,annual=evaluate(row);self.joint_frequency.setText(f'{annual:.8g} 次/年')
            self.joint_frequency.setToolTip('由当前各原始参数计算，与风险计算使用同一服务。')
        except ValueError as exc:
            self.joint_frequency.setText(str(exc));self.joint_frequency.setToolTip(str(exc))
        if row['kind']!='vce':
            try:
                value=number(row.get('exposure_s'),'exposure_s');toxic=row['kind']=='toxic_dispersion'
                self.effective_time.setText(f'{exposure_seconds(value)/60:g} min（上限30 min）' if toxic else f'{min(value,20):g} s（上限20 s）')
            except ValueError as exc:self.effective_time.setText(str(exc))
