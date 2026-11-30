"""P1-1 model-specific editors. Typed collection only; business rules stay in M2."""
from __future__ import annotations
from dataclasses import asdict, fields
import json
from pathlib import Path
from typing import get_args, get_type_hints
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLineEdit,
    QPlainTextEdit,QComboBox,QPushButton,QTabWidget,QScrollArea,QSplitter,QListWidget,
    QListWidgetItem,QCheckBox,QDialog,QMessageBox,QGridLayout)
from contracts.m3_input import ScenarioInput
from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
from modules.module3_dispersion.degadis.project_input import DiagnosticProjectInput
from modules.module2_scenario.scenario import PARAMETER_TYPES, STEADY, TRANSIENT, DEGADIS, plain
from .scenario_workspace import ScenarioWorkspace, ScenarioDocument, MODES, dumps, loads
from .window import label, button
from .workspace import WorkspaceError


class ScenarioFieldError(WorkspaceError):
    """P1-1 field error with recovery advice; leaves the frozen P0 contract intact."""
    def __init__(self, field: str, message: str):
        super().__init__('scenario_field_error', field, message)
        self.suggested_action = '在所示区块修正该字段的JSON语法或合同类型；原输入保留，修正后重新校验。'


def parse_field(text: str, field: str):
    """Preserve strict JSON semantics and identify every structured editor."""
    try:
        return loads(text)
    except json.JSONDecodeError as exc:
        raise ScenarioFieldError(field, f'JSON语法错误，第{exc.lineno}行、第{exc.colno}列：{exc.msg}') from exc
    except ValueError as exc:
        raise ScenarioFieldError(field, str(exc)) from exc

NAMES={STEADY:'稳态高斯',TRANSIENT:'有限持续动态烟羽',DEGADIS:'重气扩散'}
DEGADIS_HELP='采用现有DEGADIS求解流程计算当前保存的重气场景。'
LABELS=dict(source_x_m='源点 X',source_y_m='源点 Y',source_height_m='源高',release_rate_kg_s='已知质量泄漏率',
    mass_release_rate_kg_s='质量释放率',release_area_m2='泄漏面积',release_diameter_m='圆形泄漏孔直径',
    gas_temperature_k='天然气温度',release_duration_s='释放持续时间',
    wind_x_m_s='气体去向 X 分量',wind_y_m_s='气体去向 Y 分量',
    wind_reference_height_m='风速参考高度',stability_class='稳定度',surface_category='地表类别',
    ambient_temperature_k='环境温度',ambient_pressure_pa='环境绝对压力',ambient_pressure_pa_a='环境绝对压力',
    release_start_time_s='泄漏开始时刻',release_end_time_s='泄漏停止时刻',calculation_end_time_s='计算结束时刻',
    output_interval_s='结果输出间隔（非计算步长）',explicit_output_times_s='显式输出时间表',
    eval_height_m='单评价高度',eval_heights_m='多评价高度',fixed_receptors='监测点（精确坐标）',
    domain_x_min_m='X 下界',domain_x_max_m='X 上界',domain_y_min_m='Y 下界',domain_y_max_m='Y 上界',
    grid_dx_m='X 网格间距',grid_dy_m='Y 网格间距',components='天然气组分 CH₄ / H₂S',
    coordinate_system='坐标系与轴向',gas_mixture_id='气质 ID',gas_mixture_version='气质版本',
    source_data_versions='采用数据版本',regime_assessment='适用性派生评估（由M2复算）',
    diagnostic_only='历史诊断标识',equivalent_source_radius_m='等效面源半径',source_temperature_k='源气温度',
    evaluation_height_m='评价高度',
    surface_temperature_k='地表温度',relative_humidity_percent='相对湿度',averaging_time_s='平均时间',
    surface_roughness_length_m='地表粗糙度',wind_speed_at_reference_height_m_s='参考高度风速',
    source_geometry='源几何',case_id='计算案例 ID',trace_id='计算追溯 ID',phase_state='相态',
    contains_liquid='含液相',contains_droplets='含液滴',contains_aerosol='含气溶胶',contains_condensate='含凝液',
    phase_change_allowed='允许相变',premixed_air_mass_fraction='预混空气质量分数',
    ground_water_transfer_enabled='地表水传递',source_parameter_provenance='源参数出处',
    property_validation_version='物性登记版本')

def unit(key):
    if key=='components':return 'mol/mol；kg/mol（高斯）；JSON'
    if key=='fixed_receptors':return 'X/Y/Z：m'
    if key=='explicit_output_times_s':return 's；JSON数组 / null'
    if key=='eval_heights_m':return 'm；JSON数组'
    if key.endswith('_kg_s'):return 'kg/s'
    if key.endswith('_m_s'):return 'm/s'
    if key.endswith('_m'):return 'm'
    if key.endswith('_k'):return 'K'
    if key.endswith(('_pa','_pa_a')):return 'Pa(a)'
    if key.endswith('_s'):return 's'
    if key.endswith('_percent'):return '%'
    return '合同原单位 / 无量纲'

def definitions(mode):
    """All editable fields come from the frozen model's actual allowed field set."""
    if mode==DEGADIS:
        hints=get_type_hints(DiagnosticProjectInput);spec={}
        for f in fields(DiagnosticProjectInput):
            types=(hints[f.name],*get_args(hints[f.name]))
            kind=('json' if f.name in ('components','coordinate_system') else
                  'bool' if bool in types else 'number' if float in types or int in types else 'string')
            spec[f.name]={'kind':kind,'required':f.default is __import__('dataclasses').MISSING}
    else:
        model=ScenarioInput if mode==STEADY else GaussianTransientPlumeInputSnapshot
        schema=model.model_json_schema();spec={}
        for k,v in schema['properties'].items():
            variants=v.get('anyOf',[v]);kind='string'
            if any(a.get('type') in ('number','integer') for a in variants):kind='number'
            if any(a.get('type') in ('array','object') or '$ref' in a for a in variants):kind='json'
            spec[k]={'kind':kind,'required':k in schema.get('required',[]),'enum':v.get('enum'), 'schema':v}
    return {k:spec[k] for k in sorted(PARAMETER_TYPES[mode].allowed_fields) if k!='confirmed_warning_codes'}

class ScenarioPage(QWidget):
    def __init__(self, host):
        super().__init__();self.setMinimumHeight(670);self.host=host;self.api=ScenarioWorkspace(host.session)
        self.drafts={};self.saved_docs={};self.doc=None;self.dirty=False;self.loading=False;self.editors={};self.active_mode=STEADY
        root=QVBoxLayout(self)
        root.addWidget(label('模块2 · 三模型场景设置','PageTitle'))
        root.addWidget(label('仅保存、校验与创建输入快照；不运行求解。模块2只供应模块3。','Notice'))
        bar=QHBoxLayout();self.mode=QComboBox()
        for m in MODES:self.mode.addItem(NAMES[m],m)
        self.mode.setItemData(self.mode.findData(DEGADIS),DEGADIS_HELP,Qt.ItemDataRole.ToolTipRole)
        bar.addWidget(self.mode);bar.addStretch();root.addLayout(bar)
        bar=QHBoxLayout()
        for text,slot in [('新建',self.new),('复制为新场景',self.copy),('采用顶部正式发布版本',self.adopt)]:bar.addWidget(button(text,lambda checked=False,f=slot:self.safe(f)))
        root.addLayout(bar)
        split=QSplitter();root.addWidget(split,1)
        left=QWidget();lb=QVBoxLayout(left);lb.setContentsMargins(0,0,0,0)
        lb.addWidget(label('本项目场景历史 / 输入快照'))
        self.history=QListWidget();self.history.setMinimumWidth(160);self.history.setMaximumWidth(240);self.history.setAccessibleName('本项目场景历史')
        lb.addWidget(self.history);lb.addWidget(button('打开所选修订 / 快照',lambda:self.safe(self.open_selected)))
        split.addWidget(left)
        right=QWidget();box=QVBoxLayout(right);box.setContentsMargins(4,0,0,0);split.addWidget(right);split.setStretchFactor(1,1)
        self.identity=label('新建场景后录入；无默认工程参数','Subtitle');box.addWidget(self.identity)
        meta=QFormLayout();self.name=QLineEdit();self.description=QLineEdit()
        meta.addRow('场景名称 *',self.name);meta.addRow('说明（不参与计算）',self.description);box.addLayout(meta)
        self.tabs=QTabWidget();self.tabs.setMinimumHeight(230);box.addWidget(self.tabs,1)
        actions=QGridLayout()
        for i,(text,slot) in enumerate([('保存草稿并回读',self.save),('真实校验',self.validate),('创建不可变快照',self.snapshot)]):actions.addWidget(button(text,lambda checked=False,f=slot:self.safe(f)),i//2,i%2)
        disabled=button('运行（P1-2未接通）');disabled.setEnabled(False);actions.addWidget(disabled,1,1);box.addLayout(actions)
        self.status=label('没有场景。');box.addWidget(self.status)
        self.mode.currentIndexChanged.connect(self.switch);self.name.textEdited.connect(self.mark);self.description.textEdited.connect(self.mark)
        self.render()

    def safe(self, call):
        try:call()
        except (ValueError,TypeError,OSError) as exc:self.host.report(exc);self.status.setText('操作未完成：'+str(exc))

    def mark(self,*_):
        if not self.loading:
            self.dirty=True;self.status.setText('有未保存场景修改；校验与警告确认需重新执行');self.host.refresh()

    def reset(self):
        self.drafts.clear();self.saved_docs.clear();self.doc=None;self.dirty=False;self.render();self.reload_history()

    def reload_history(self):
        self.history.clear()
        if self.host.session.document is None:return
        for ref,item,error in self.api.items():
            text=('不可读取 · '+error) if item is None else f'{item.document.scenario.scenario_name} · v{item.document.scenario.scenario_version}\n{NAMES[item.document.scenario.calculation_mode]} · {"快照" if item.kind=="snapshot" else "场景"}\n保存时 {loads(item.validation_json)["status"]}（资格待重新核验）'
            row=QListWidgetItem(text);row.setData(Qt.ItemDataRole.UserRole,ref);row.setToolTip(ref.path);self.history.addItem(row)

    def guard(self):
        if not self.dirty:return True
        answer=self.confirm_leave()
        if answer=='cancel':return False
        if answer=='save':
            try:self.save();return True
            except (ValueError,TypeError,OSError) as exc:self.host.report(exc);return False
        if self.doc:
            mode=self.doc.scenario.calculation_mode;self.doc=self.saved_docs.get(self.doc.scenario.scenario_id)
            if self.doc is None:self.drafts.pop(mode,None)
            else:self.drafts[mode]=self.doc
        self.dirty=False;self.render();return True

    def confirm_leave(self):
        a=QMessageBox.question(self,'未保存场景修改','保存当前模型草稿后离开？取消将保留当前表单。',QMessageBox.StandardButton.Save|QMessageBox.StandardButton.Discard|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)
        return {QMessageBox.StandardButton.Save:'save',QMessageBox.StandardButton.Discard:'discard'}.get(a,'cancel')

    def switch(self):
        if self.loading:return
        wanted=self.mode.currentData()
        # Qt changes the selector before emitting this signal. Save/discard must
        # still operate on the departing document, never on the destination key.
        self.select_mode(self.active_mode)
        if not self.guard():
            return
        self.select_mode(wanted)
        self.doc=self.drafts.get(wanted);self.dirty=False;self.render()

    def select_mode(self, mode: str):
        if mode not in MODES:raise ScenarioFieldError('calculation_mode','未知模型；禁止回退')
        self.active_mode=mode
        self.mode.blockSignals(True);self.mode.setCurrentIndex(self.mode.findData(mode));self.mode.blockSignals(False)
        self.mode.setToolTip(DEGADIS_HELP if mode==DEGADIS else '')

    def new(self):
        if not self.guard():return
        self.doc=self.api.new(self.mode.currentData());self.drafts[self.mode.currentData()]=self.doc;self.dirty=True;self.render()

    def copy(self):
        self.collect();self.doc=self.api.copy(self.doc);self.drafts[self.doc.scenario.calculation_mode]=self.doc;self.dirty=True;self.render()

    def collect(self):
        if self.doc is None:raise ValueError('请先新建或打开场景')
        if self.mode.currentData()!=self.doc.scenario.calculation_mode or self.active_mode!=self.doc.scenario.calculation_mode:
            raise ScenarioFieldError('calculation_mode','模型选择与当前文档不一致；请重新打开所属场景，不会转换模型')
        params={}
        for key,(editor,definition) in self.editors.items():
            text=editor.toPlainText() if isinstance(editor,QPlainTextEdit) else editor.currentText() if isinstance(editor,QComboBox) else editor.text()
            if not text.strip():continue
            params[key]=parse_field(text,'model_parameters.'+key) if definition['kind'] in ('json','number','bool') else text
        config=parse_field(self.execution.toPlainText() or 'null','execution_options')
        rose=parse_field(self.rose.toPlainText() or 'null','wind_rose')
        self.doc=self.api.edit(self.doc,parameters=params,name=self.name.text(),description=self.description.text(),
            wind_input_mode=self.wind_mode.currentText(),wind_rose=rose,execution_configuration=config)
        self.drafts[self.doc.scenario.calculation_mode]=self.doc

    def adopt(self):
        self.collect();self.doc=self.api.adopt_selected(self.doc);self.drafts[self.doc.scenario.calculation_mode]=self.doc;self.dirty=True;self.render()

    def show_report(self,check):
        self.report.setPlainText(dumps(asdict(check)))
        state='可创建快照 ready' if check.can_snapshot else '草稿 / 有阻断 draft'
        execution={'not_configured':'未配置（运行未启用）','invalid':'配置无效','validated_not_executed':'已校验、未执行'}[check.execution_status]
        self.status.setText(f'{state} · 执行配置：{execution} · v{self.doc.scenario.scenario_version}；不代表工程批准')
        while self.warning_box.count():
            item=self.warning_box.takeAt(0)
            if item.widget():item.widget().deleteLater()
        for w in check.report['warnings']:
            cb=QCheckBox(w['code']);cb.setToolTip(w['message']+'\n'+w['suggested_action']);cb.setEnabled(w['requires_confirmation'] and not self.host.session.readonly)
            cb.setChecked(w['code'] in check.report['confirmed_warning_codes']);cb.setMinimumHeight(32)
            cb.toggled.connect(lambda value,code=w['code']:self.safe(lambda:self.confirm(code,value)))
            self.warning_box.addWidget(cb)
            self.warning_box.addWidget(label(w['message']))

    def confirm(self,code,value):
        self.collect();self.doc=self.api.confirm(self.doc,code,value);self.drafts[self.doc.scenario.calculation_mode]=self.doc;self.dirty=True
        self.show_report(self.api.validate(self.doc));self.identity.setText(self.identity_text())

    def validate(self):
        self.collect();self.show_report(self.api.validate(self.doc));self.identity.setText(self.identity_text());self.tabs.setCurrentIndex(self.tabs.count()-1)

    def save(self):
        self.collect();ref=self.api.persist(self.doc);self.saved_docs[self.doc.scenario.scenario_id]=self.doc;self.dirty=False
        self.reload_history();self.host.refresh();self.status.setText('场景已保存并回读（不等于已校验） · '+ref.artifact_id);self.identity.setText(self.identity_text())

    def snapshot(self):
        self.collect();ref=self.api.persist(self.doc,snapshot=True);self.saved_docs[self.doc.scenario.scenario_id]=self.doc;self.dirty=False
        self.reload_history();self.host.refresh();self.status.setText('输入快照已保存并回读；求解未启用 · '+ref.artifact_id)

    def open_selected(self):
        row=self.history.currentItem()
        if row is None:raise ValueError('请选择一项已保存修订或快照')
        ref=row.data(Qt.ItemDataRole.UserRole)
        if not self.guard():return
        item=self.api.load(ref)
        self.doc=item.document;mode=self.doc.scenario.calculation_mode;self.drafts[mode]=self.doc;self.saved_docs[self.doc.scenario.scenario_id]=self.doc
        self.select_mode(mode);self.dirty=False;self.render()
        if item.kind=='snapshot':
            dialog=QDialog(self);dialog.setWindowTitle('不可变输入快照 · 只读');dialog.resize(800,520);box=QVBoxLayout(dialog)
            box.addWidget(label('原快照只读；关闭后修改的是其场景修订，不会覆盖此快照。'))
            view=QPlainTextEdit();view.setReadOnly(True);view.setPlainText(Path(item.native.path).read_text(encoding='utf-8'));box.addWidget(view);box.addWidget(button('关闭',dialog.accept));dialog.exec();return

    def identity_text(self):
        if self.doc is None:return '当前模型尚无草稿。新建时不预填工程算例。'
        s=self.doc.scenario
        return f'{s.scenario_id} · v{s.scenario_version} · {s.calculation_mode}\n'+('普通重气场景' if s.calculation_mode==DEGADIS else '采用发布包：'+(self.doc.publication.bundle_id if self.doc.publication else '未采用（仅草稿）'))

    def render(self):
        self.loading=True
        if self.doc is not None:self.select_mode(self.doc.scenario.calculation_mode)
        while self.tabs.count():
            old=self.tabs.widget(0);self.tabs.removeTab(0);old.deleteLater()
        self.editors={};self.identity.setText(self.identity_text())
        s=self.doc.scenario if self.doc else None;mode=self.mode.currentData();values=plain(s.model_parameters.values) if s else {}
        self.name.setText(str(s.scenario_name or '') if s else '');self.description.setText(str(s.scenario_description or '') if s else '')
        groups={}
        def tab(title):
            content=QWidget();form=QFormLayout(content);form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow);form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setWidget(content);self.tabs.addTab(scroll,title);return form
        for title in ('源项与气象','网格与时刻','来源与专属参数'):groups[title]=tab(title)
        groups['来源与专属参数'].addRow(label('高斯坐标系、气质及版本仅从M1正式发布包采用。源点/地表为预填值，显式修改留在当前场景版本。其余录入值由用户负责提供依据；不自动换算单位。' if mode!=DEGADIS else '重气计算参数来自当前已保存场景：质量释放率直接继承，等效面源半径由泄漏面积生成，源气温度继承天然气温度。','Notice'))
        for key,d in definitions(mode).items():
            title='网格与时刻' if key.startswith(('domain_','grid_','eval_','release_start','release_end','calculation_end','output_','explicit_','fixed_')) else '源项与气象' if key.startswith(('source_x','source_y','source_height','wind_','ambient_','release_rate','mass_release','stability','surface_')) else '来源与专属参数'
            if mode == DEGADIS and key in ('equivalent_source_radius_m', 'source_temperature_k'):
                title = '源项与气象'
            if d.get('enum') or d['kind']=='bool':
                edit=QComboBox();edit.addItem('');edit.addItems(d.get('enum') or ['true','false'])
                if key in values:
                    text=dumps(values[key]) if d['kind']=='bool' else str(values[key])
                    if edit.findText(text)<0:edit.addItem(text)
                    edit.setCurrentText(text)
                edit.currentTextChanged.connect(self.mark)
            elif d['kind']=='json':
                edit=QPlainTextEdit();edit.setMinimumHeight(90);edit.setMaximumHeight(160);edit.setPlainText(dumps(values[key]) if key in values else '');edit.textChanged.connect(self.mark)
            else:
                edit=QLineEdit();edit.setText((dumps(values[key]) if d['kind']=='number' else str(values[key])) if key in values else '');edit.textEdited.connect(self.mark)
            edit.setAccessibleName(LABELS.get(key,key)+' '+unit(key));edit.setToolTip(key+'\n'+dumps(d.get('schema',{})))
            locked=(mode!=DEGADIS and key in ('coordinate_system','components','gas_mixture_id','gas_mixture_version','source_data_versions','regime_assessment'))
            if locked and hasattr(edit,'setReadOnly'):edit.setReadOnly(True)
            edit.setEnabled(s is not None and not self.host.session.readonly)
            groups[title].addRow(LABELS.get(key,key)+(' *' if d['required'] else '')+' ['+unit(key)+']',edit);self.editors[key]=(edit,d)
        config=tab('风况 / 执行选项')
        self.wind_mode=QComboBox();self.wind_mode.addItems(['manual','wind_rose']);self.wind_mode.setCurrentText(s.wind_input_mode if s else 'manual');self.wind_mode.currentTextChanged.connect(self.mark)
        self.rose=QPlainTextEdit();self.rose.setPlainText(dumps(plain(s.wind_rose)) if s else 'null');self.rose.textChanged.connect(self.mark)
        self.execution=QPlainTextEdit();self.execution.setPlainText(self.doc.execution_configuration_json if self.doc else 'null');self.execution.textChanged.connect(self.mark)
        config.addRow('风况方式（冻结规则校验）',self.wind_mode);config.addRow('风玫瑰来源 / 代表风速 / 概率 JSON',self.rose)
        hint='稳态仅接受 null，无独立执行配置' if mode==STEADY else 'TransientPlumeRunOptions：resource_budget、max_frames、max_concentration_values' if mode==TRANSIENT else 'DEGADIS运行选项：输入文件、求解程序及配套控制文件位置'
        config.addRow(label(hint+'。null表示尚未配置，不构造默认预算。本轮不执行。'));config.addRow('独立 execution_options JSON',self.execution)
        if mode==TRANSIENT:
            from modules.module3_dispersion.gaussian_transient_plume.resource_precheck import ResourceBudget
            self.execution.setToolTip(dumps(ResourceBudget.model_json_schema()))
        self.rose.setToolTip('字段按冻结 project_wind：wind_rose_dataset_id / wind_rose_dataset_version / direction_sector_id / direction_label / speed_bin_id / wind_from_deg / speed_min_m_s / speed_max_m_s / representative_speed_m_s / representative_speed_method / occurrence_probability / stability_class；user_specified还需operator和updated_at；measured_mean还需measurement_basis。')
        for edit in (self.wind_mode,self.rose,self.execution):edit.setEnabled(s is not None and not self.host.session.readonly)
        reportpage=QWidget();v=QVBoxLayout(reportpage);self.warning_box=QVBoxLayout();v.addLayout(self.warning_box)
        self.report=QPlainTextEdit();self.report.setReadOnly(True);self.report.setPlainText('尚未执行本版本校验。字段错误、单位、派生预览和警告将显示在此。');v.addWidget(self.report)
        self.tabs.addTab(reportpage,'校验 / 逐条确认')
        self.name.setEnabled(s is not None and not self.host.session.readonly);self.description.setEnabled(self.name.isEnabled())
        self.status.setText('未打开当前模型草稿' if s is None else '有未保存场景修改' if self.dirty else '已打开修订；请真实校验当前资格。历史快照不会被修改。')
        self.loading=False
        self.host.refresh()
