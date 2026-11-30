"""Explicit human choice and optional, non-computational scenario trace."""
from copy import deepcopy
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGroupBox,QVBoxLayout,QHBoxLayout,QFormLayout,QComboBox,QLineEdit,QLabel,QPushButton,QMessageBox
from modules.module2_scenario.scenario import PARAMETER_TYPES, plain
from modules.module3_dispersion.degadis.properties import SPECIES
from .scenario_workspace import DEGADIS, dumps, loads
from . import model_advice as advice


def transferred_parameters(values, old_mode, target):
    """Existing explicit model-switch rules, shared with composition screening."""
    transferred={k:v for k,v in values.items() if k in PARAMETER_TYPES[target].allowed_fields and k!='confirmed_warning_codes'}
    if target==DEGADIS:
        transferred = {key: value for key, value in transferred.items()
                       if key in PARAMETER_TYPES[old_mode].allowed_fields}
        # The ordinary DEGADIS draft is populated from the exact saved scene
        # facts.  Derived values are calculated once here and then become part
        # of the immutable DEGADIS input snapshot.
        if old_mode != DEGADIS and "release_rate_kg_s" in values:
            transferred["mass_release_rate_kg_s"] = values["release_rate_kg_s"]
        area = values.get('release_area_m2')
        diameter = values.get('release_diameter_m')
        if type(area) in (int,float) and area > 0:
            transferred['equivalent_source_radius_m'] = __import__('math').sqrt(area/__import__('math').pi)
        elif type(diameter) in (int,float) and diameter > 0:
            transferred['equivalent_source_radius_m'] = diameter/2.0
        if type(values.get('gas_temperature_k')) in (int,float):
            transferred['source_temperature_k'] = values['gas_temperature_k']
        if type(values.get('release_duration_s')) in (int,float):
            transferred['release_duration_s'] = values['release_duration_s']
        wx,wy=values.get('wind_x_m_s'),values.get('wind_y_m_s')
        if all(type(v) in (int,float) for v in (wx,wy)):
            transferred['wind_x_m_s']=wx;transferred['wind_y_m_s']=wy
            transferred['wind_speed_at_reference_height_m_s']=__import__('math').hypot(wx,wy)
        aliases=(('ambient_pressure_pa','ambient_pressure_pa_a'),('eval_height_m','evaluation_height_m'))
        for source,target_key in aliases:
            if source in values:transferred[target_key]=values[source]
        transferred['diagnostic_only']=False
        transferred.setdefault('case_id','PROJECT_SCENE')
        transferred.setdefault('trace_id','ordinary_project_scene')
        transferred.setdefault('averaging_time_s',10.0)
        transferred.setdefault('relative_humidity_percent',30.0)
        if 'ambient_temperature_k' in values:
            transferred.setdefault('surface_temperature_k',values['ambient_temperature_k'])
        transferred.setdefault('phase_state','single_gas')
        transferred.setdefault('source_parameter_provenance','saved_project_scene')
        if 'components' in transferred:
            transferred['components']=[{k:x[k] for k in ('component_id','mole_fraction')} for x in transferred['components']]
    elif old_mode==DEGADIS:
        transferred.pop('coordinate_system',None)
        transferred['components']=[dict(x,component_name=x['component_id'],molar_mass_kg_mol=SPECIES[x['component_id']].molecular_weight_kg_mol) for x in values.get('components',[]) if x['component_id'] in SPECIES]
    return transferred


class ModelAdviceMixin:
    def __init__(self,host):
        self.advice_record=None;self._advice_loading=False
        super().__init__(host)
        group=QGroupBox('扩散模型适用性建议');self.advice_group=group
        layout=QVBoxLayout(group);bar=QHBoxLayout()
        self.assess_button=QPushButton('判断适用模型');self.adopt_advice_button=QPushButton('采用建议')
        bar.addWidget(self.assess_button);bar.addWidget(self.adopt_advice_button)
        bar.addWidget(QLabel('最终模型由用户确认。'));bar.addStretch();layout.addLayout(bar)
        self.advice_result=QLabel('适用性建议：尚未判断');self.advice_result.setWordWrap(True);layout.addWidget(self.advice_result)
        self.advice_details=QLabel();self.advice_details.setWordWrap(True);self.advice_details.setTextFormat(Qt.TextFormat.PlainText)
        details=QGroupBox('判断条件和依据（展开）');details.setCheckable(True);details.setChecked(False)
        body=QVBoxLayout(details);self.advice_body=QGroupBox();form=QFormLayout(self.advice_body)
        self.advice_conditions={}
        labels={'site':'当前场地可近似视为平坦开阔地面，且无明显障碍物影响。',
                'uniform_wind':'风场可近似为均匀风',
                'supported_release':'释放形式符合现有DEGADIS受限诊断支持范围',
                'single_gas':'为单一气相，不涉及复杂两相闪蒸、液滴或相变',
                'post_release':'气体温度代表释放后、接近环境压力时的近源状态',
                'precision':'已核实输入精度足以区分密度比与1'}
        for key,title in labels.items():
            combo=QComboBox();combo.addItem('尚未确认',None);combo.addItem('是',True);combo.addItem('否',False)
            combo.setAccessibleName(title);form.addRow(title,combo);self.advice_conditions[key]=combo
            combo.currentIndexChanged.connect(self._advice_changed)
        self.advice_temperature=QLineEdit();self.advice_temperature.setPlaceholderText('仅在当前场景没有释放后温度时补充，不作计算输入')
        form.addRow('释放后气体温度 [℃]',self.advice_temperature);self.advice_temperature.textEdited.connect(self._advice_changed)
        self.advice_extras={}
        for key,title in [('surface_temperature_k','地表温度 [℃]'),('relative_humidity_percent','相对湿度 [%]')]:
            edit=QLineEdit();edit.setPlaceholderText('仅补充当前场景没有的条件，不作计算输入')
            form.addRow(title,edit);edit.textEdited.connect(self._advice_changed);self.advice_extras[key]=edit
        body.addWidget(self.advice_body);body.addWidget(self.advice_details)
        details.toggled.connect(self.advice_body.setVisible);details.toggled.connect(self.advice_details.setVisible)
        self.advice_body.hide();self.advice_details.hide();layout.addWidget(details)
        # Immediately below the existing model selector, without touching other modules.
        self.layout().insertWidget(4,group)
        self.assess_button.clicked.connect(lambda:self.safe(self.judge_model))
        self.adopt_advice_button.clicked.connect(lambda:self.safe(self.apply_model_advice))
        self._restore_advice()

    def render(self):
        super().render()
        if hasattr(self,'advice_group'):self._restore_advice()

    def _restore_advice(self):
        self._advice_loading=True
        self.advice_record=loads(self.doc.model_advice_json) if self.doc else None
        conditions=(self.advice_record or {}).get('pending_conditions',(self.advice_record or {}).get('conditions',{}))
        for key,combo in self.advice_conditions.items():combo.setCurrentIndex(combo.findData(conditions.get(key)))
        existing='source_temperature_k' in self.editors
        self.advice_temperature.setEnabled(bool(self.doc) and not existing and not self.host.session.readonly)
        temp=conditions.get('release_temperature_k')
        self.advice_temperature.setText('' if temp is None else format(temp-273.15,'.12g'))
        self.advice_temperature.setToolTip('当前场景已提供源气温度，直接读取该值。' if existing else '只用于适用性建议，不替代模型计算输入。')
        for key,edit in self.advice_extras.items():
            edit.setEnabled(bool(self.doc) and key not in self.editors and not self.host.session.readonly)
            value=conditions.get(key)
            edit.setText('' if value is None else format(value-(273.15 if key.endswith('_k') else 0),'.12g'))
            edit.setToolTip('已有对应输入时直接读取，不需重复填写。')
        self.assess_button.setEnabled(self.doc is not None and not self.host.session.readonly)
        for combo in self.advice_conditions.values():combo.setEnabled(self.doc is not None and not self.host.session.readonly)
        self._advice_loading=False;self._show_advice()
        # V210 uses the single composition rule (Mmix > 28.97 g/mol) and no
        # secondary applicability questionnaire.
        self.advice_group.setVisible(False)

    def _advice_changed(self,*_):
        if self._advice_loading or not self.doc:return
        if self.advice_record:self.advice_record['stale']=True
        self.mark();self._show_advice()

    def _advice_values(self):
        values=plain(self.doc.scenario.model_parameters.values)
        # Read the currently displayed values, without committing, refreshing M1,
        # validating unrelated fields or filling missing values from defaults.
        for key in advice.KEYS:
            if key not in self.editors:continue
            editor,definition=self.editors[key]
            try:value=self._editor_model_value(key,editor,definition)
            except (ValueError,TypeError):value=None
            if value is None:values.pop(key,None)
            else:values[key]=value
        if self.doc.scenario.calculation_mode!=DEGADIS and hasattr(self,'gas_table'):
            try:values['components']=self._collect_gas_components()
            except (ValueError,TypeError):values.pop('components',None)
        for key,editor in getattr(self,'dynamic_time_edits',{}).items():
            if key in advice.KEYS:
                try:
                    value=float(editor.text())
                    if not __import__('math').isfinite(value):raise ValueError()
                    values[key]=value
                except ValueError:values.pop(key,None)
        return values

    def _conditions(self):
        c={k:box.currentData() for k,box in self.advice_conditions.items()}
        if 'source_temperature_k' not in self.editors and self.advice_temperature.text().strip():
            try:
                value=float(self.advice_temperature.text())+273.15
                if not advice.positive(value):raise ValueError()
            except ValueError:raise ValueError('释放后温度请输入有效的摄氏温度，且必须高于绝对零度。')
            c['release_temperature_k']=value
        for key,edit in self.advice_extras.items():
            if key not in self.editors and edit.text().strip():
                try:
                    value=float(edit.text())+(273.15 if key.endswith('_k') else 0)
                    valid=advice.positive(value) if key.endswith('_k') else 0<=value<=100
                    if not valid:raise ValueError()
                except ValueError:raise ValueError('请核对补充的地表温度或相对湿度。')
                c[key]=value
        return c

    def judge_model(self):
        if not self.doc:raise ValueError('请先新建或打开场景。')
        if self.host.session.readonly:raise ValueError('当前项目为只读。')
        values=self._advice_values();c=self._conditions()
        source='当前重气场景保存的专用组分（不自动读取基础气质）'
        if self.doc.scenario.calculation_mode!=DEGADIS:
            source='区域：'+self.region_combo.currentText()+'；井站：'+self.station_combo.currentText()+'；气质：'+self.gas_combo.currentText()
            gas=self.gas_combo.currentData()
            if gas is not None:source+='（第'+str(gas.version)+'版）'
            from common.gas_identity import compare_components
            from .scenario_sources import gas_components
            region=self._regions.get(self.region_combo.currentData())
            if region and self.station_combo.currentData():
                resolution=self.source_catalog.current_gas(region,self.station_combo.currentData())
                c['source_current']=resolution.record is not None and compare_components(gas_components(resolution.record),values.get('components')).status=='compatible'
            else:c['source_current']=False
        self.advice_record=advice.assess(values,c,source=source,mode=self.doc.scenario.calculation_mode)
        self.advice_record.update(final_model=self.doc.scenario.calculation_mode,selection='manual',stale=False)
        self.doc=self.doc.model_copy(update={'model_advice_json':dumps(self.advice_record)})
        self.drafts[self.active_mode]=self.doc;self.mark();self._show_advice()

    def _show_advice(self):
        r=self.advice_record
        self.adopt_advice_button.setEnabled(bool(r and r.get('recommended_model')==DEGADIS and not r.get('stale') and not self.host.session.readonly))
        if not r:
            self.advice_result.setText('适用性建议：尚未判断；旧场景原模型保持不变。');self.advice_details.clear();return
        text='适用性建议：'+r['status']
        if r.get('stale'):text+='（条件已变化，请重新判断）'
        model=self.mode.currentData()
        if (r.get('recommended_model') and model!=r['recommended_model']) or (r['status'] in (advice.LIGHT,advice.OUTSIDE) and model==DEGADIS):
            text+='\n当前选择与适用性建议不同，请确认场景条件。'
        self.advice_result.setText(text)
        lines=['判断依据：']+['• '+x for x in r.get('evidence',[])]
        if r.get('missing'):lines+=['缺少：']+['• '+x for x in r['missing']]
        self.advice_details.setText('\n'.join(lines))

    def mark(self,*args):
        if not self.loading and getattr(self,'advice_record',None) and self.doc:
            try:
                if advice.signature(self._advice_values())!=self.advice_record.get('input_signature'):self.advice_record['stale']=True
            except (ValueError,TypeError):self.advice_record['stale']=True
        super().mark(*args)
        if hasattr(self,'advice_group'):self._show_advice()

    def collect(self):
        super().collect()
        if self.advice_record:
            r=deepcopy(self.advice_record);r['final_model']=self.doc.scenario.calculation_mode
            pending=self._conditions()
            if any(pending.get(k)!=r.get('conditions',{}).get(k) for k in set(pending)| (set(r.get('conditions',{}))-{'source_current'})):
                r['pending_conditions']=pending;r['stale']=True
            r['stale']=bool(r.get('stale') or advice.signature(plain(self.doc.scenario.model_parameters.values))!=r.get('input_signature'))
            self.advice_record=r;self.doc=self.doc.model_copy(update={'model_advice_json':dumps(r)})
            self.drafts[self.active_mode]=self.doc

    def save(self):
        super().save()

    def switch(self):
        if self.loading:return
        if not getattr(self,'advice_record',None):return super().switch()
        target=self.mode.currentData();self.select_mode(self.active_mode)
        self._choose_model(target,'manual')

    def apply_model_advice(self):
        if not self.advice_record or self.advice_record.get('stale') or self.advice_record.get('recommended_model')!=DEGADIS:
            raise ValueError('当前没有可直接采用的重气建议，请补齐条件并重新判断。')
        if advice.signature(self._advice_values())!=self.advice_record.get('input_signature'):
            self.advice_record['stale']=True;self._show_advice()
            raise ValueError('当前条件已改变，请重新判断后再采用建议。')
        self._choose_model(DEGADIS,'recommendation')

    def _choose_model(self,target,selection):
        if self.host.session.readonly:raise ValueError('当前项目为只读。')
        self.collect();old=self.doc;r=deepcopy(self.advice_record)
        if target!=old.scenario.calculation_mode:
            # Explicit model change creates a separate draft. Old scene and its
            # snapshots stay intact; only exactly shared, typed inputs are copied.
            values=plain(old.scenario.model_parameters.values)
            transferred=transferred_parameters(values,old.scenario.calculation_mode,target)
            self.drafts[old.scenario.calculation_mode]=old
            self.doc=self.api.edit(self.api.new(target,str(old.scenario.scenario_name or '')),parameters=transferred)
            r['assessment_scene_id']=old.scenario.scenario_id
            # Original conditions remain an explicit historical reference; a
            # different model draft must be assessed again before another adoption.
            r['stale']=advice.signature(transferred)!=r.get('input_signature')
        r.update(final_model=target,selection=selection)
        self.doc=self.doc.model_copy(update={'model_advice_json':dumps(r)})
        self.drafts[target]=self.doc;self.select_mode(target);self.dirty=True;self.view_state='edit';self.render()
        self.status.setText('已按用户选择切换模型；原场景保留。请核对新模型所需条件并保存，软件不会自动补齐参数。')


def confirm_before_run(parent,doc):
    """Ordinary DEGADIS scenes need no diagnostic-case confirmation."""
    return True
