"""Readonly list/details with explicit file selection. No plot synthesis or export."""
from __future__ import annotations
import json
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QLineEdit,
    QComboBox,QPushButton,QTableWidget,QTableWidgetItem,QHeaderView,QDialog,
    QFormLayout,QFileDialog,QDialogButtonBox,QPlainTextEdit,QTabWidget)
from .result_index import LABELS,ResultReference,register_result,list_results,inspect_reference

STATUS={'available':'可查看（不等于工程批准）','partial':'受限可查看','unavailable':'不可浏览数值'}

class ResultBrowser(QWidget):
    def __init__(self,session,changed,report):
        super().__init__();self.session=session;self.changed=changed;self.report=report
        self.rows=[];self.setMinimumHeight(520);box=QVBoxLayout(self)
        title=QLabel('已有结果 · 只读索引与浏览');title.setObjectName('PageTitle');box.addWidget(title)
        note=QLabel('仅引用明确指定的原输入与完整工件；不计算、不导出、不插值。运行成功不代表工程正式可用。');note.setWordWrap(True);box.addWidget(note)
        row=QHBoxLayout();self.register=QPushButton('登记已有工件…');self.register.clicked.connect(self.registration_dialog);row.addWidget(self.register)
        self.refresh_button=QPushButton('重新核验引用');self.refresh_button.clicked.connect(self.reload);row.addWidget(self.refresh_button)
        self.lane=QComboBox();self.lane.addItem('工程常规结果','ordinary');self.lane.addItem('受限 / 开发 / 来源未核实','limited');self.lane.setAccessibleName('结果质量分区');row.addWidget(self.lane);box.addLayout(row)
        row=QHBoxLayout();self.search=QLineEdit();self.search.setPlaceholderText('筛选当前项目：场景 / 版本 / 独立事件 / 模型 / 标题');self.search.setAccessibleName('结果身份筛选');row.addWidget(self.search)
        self.kind=QComboBox();self.kind.addItem('全部结果类型','')
        for k,v in LABELS.items():self.kind.addItem(v,k)
        row.addWidget(self.kind);box.addLayout(row)
        self.notice=QLabel();self.notice.setWordWrap(True);self.notice.setObjectName('Notice');box.addWidget(self.notice)
        self.table=QTableWidget(0,5);self.table.setHorizontalHeaderLabels(['结果 / 原始标识','模型 / 合同','可用性','工程质量','原因'])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers);self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive);self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0,220);self.table.setColumnWidth(1,230);self.table.setColumnWidth(2,120);self.table.setColumnWidth(3,130)
        self.table.setWordWrap(False);self.table.setMinimumHeight(170);box.addWidget(self.table,1)
        self.details=QPushButton('查看所选结果详情 / 原始数据表');self.details.clicked.connect(self.open_selected);box.addWidget(self.details)
        self.table.itemDoubleClicked.connect(lambda *_:self.open_selected())
        self.search.textChanged.connect(self.reload);self.kind.currentIndexChanged.connect(self.reload);self.lane.currentIndexChanged.connect(self.reload)
        self.reload()
    def reset(self):
        for w in (self.search,self.kind,self.lane):w.blockSignals(True)
        self.search.clear();self.kind.setCurrentIndex(0);self.lane.setCurrentIndex(0)
        for w in (self.search,self.kind,self.lane):w.blockSignals(False)
        self.reload()
    def reload(self,*_):
        d=self.session.document
        self.register.setEnabled(d is not None and not self.session.readonly)
        self.rows=list_results(d,query=self.search.text(),kind=self.kind.currentData(),lane=self.lane.currentData())
        self.table.setRowCount(len(self.rows));self.details.setEnabled(bool(self.rows))
        self.notice.setText('未打开项目。' if d is None else f'当前工作区：{d.name} · {len(self.rows)}条匹配引用。'+('工程常规视图不会展示开发、筛查或来源未核实数据；可主动切换受限分区。' if self.lane.currentData()=='ordinary' else '受限分区：原始质量照录，绝不升级为正式工程结果。')+(' 无可浏览结果，请显式登记工件。' if not self.rows else ' 每次打开详情重新核验原工件。'))
        for i,(ref,state) in enumerate(self.rows):
            ids=dict(ref.native_identity) if isinstance(ref,ResultReference) else {}
            values=[getattr(ref,'title',ref.artifact_id)+' / '+ids.get('scenario_id',ids.get('event_id',ids.get('run_id',''))),ids.get('model_version','未验证')+' / '+ref.version,STATUS[state.capability],state.quality,state.code+'：'+'；'.join(state.reasons)]
            for j,v in enumerate(values):item=QTableWidgetItem(v);item.setToolTip(v);self.table.setItem(i,j,item)
        if self.rows:self.table.selectRow(0)
    def registration_dialog(self):
        if self.session.document is None or self.session.readonly:return
        dialog=QDialog(self);dialog.setWindowTitle('明确登记原工件（不扫描目录）');dialog.resize(820,570)
        box=QVBoxLayout(dialog);form=QFormLayout();kind=QComboBox()
        for k,v in LABELS.items():kind.addItem(v,k)
        form.addRow('结果类型',kind);title=QLineEdit();form.addRow('引用名称',title)
        edits={}
        for key,caption in [('input_path','原输入JSON'),('result_path','原结果JSON / M6 view.json'),('source_path','M6原结果JSON（仅M6）'),('manifest_path','M6 manifest.json（仅M6）')]:
            row=QHBoxLayout();e=QLineEdit();edits[key]=e;row.addWidget(e);b=QPushButton('选择…')
            def pick(checked=False,edit=e):
                path,_=QFileDialog.getOpenFileName(dialog,'选择明确的原工件','','JSON (*.json)')
                if path:edit.setText(path)
            b.clicked.connect(pick);row.addWidget(b);form.addRow(caption,row)
        source_kind=QComboBox()
        for k,v in LABELS.items():
            if k!='m6_display':source_kind.addItem(v,k)
        form.addRow('M6原结果类型',source_kind)
        expected=QLineEdit();expected.setPlaceholderText('可选：{"scenario_id":"…","scenario_version":"1"}；只验证，不覆盖原值');form.addRow('预期身份JSON',expected)
        crs=QLineEdit();form.addRow('独立M4距离原坐标依据',crs);box.addLayout(form)
        note=QLabel('原输入与结果身份由后台只读合同核实。没有原生项目/发布版本字段时，仅显式关联此工作区，不证明工程归属。登记后须保存工作区；不会复制原工件。');note.setWordWrap(True);box.addWidget(note)
        error=QLabel();error.setWordWrap(True);error.setObjectName('Notice');box.addWidget(error)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel);buttons.rejected.connect(dialog.reject);box.addWidget(buttons)
        def accept():
            try:
                m6=kind.currentData()=='m6_display'
                options={k:e.text().strip() or None for k,e in edits.items()}
                if not m6:options.update(source_path=None,manifest_path=None)
                expectation=json.loads(expected.text()) if expected.text().strip() else None
                if expectation is not None and (not isinstance(expectation,dict) or any(type(v) is not str for v in expectation.values())):raise ValueError('预期身份必须为字符串值对象')
                ref,state=register_result(self.session.document,kind=kind.currentData(),title=title.text(),source_kind=source_kind.currentData() if m6 else None,crs_definition=crs.text().strip() or None,expected_identity=expectation,**options)
                if any(isinstance(r,ResultReference) and r.kind==ref.kind and r.path==ref.path for r in self.session.document.result_refs):raise ValueError('此类型/工件已登记；请重新核验原引用，不重复登记')
                self.session.revise(result_refs=(*self.session.document.result_refs,ref))
                self.session.notify(6,'result_registered',f'{ref.title}：{STATUS[state.capability]}；引用尚需保存，不表示计算成功或工程批准。')
                self.lane.setCurrentIndex(1);self.changed();self.reload();dialog.accept()
            except (OSError,ValueError,TypeError,KeyError,AttributeError) as e:
                error.setText(getattr(e,'code','registration_rejected')+'：'+str(e));self.report(e)
        buttons.accepted.connect(accept);dialog.exec()
    def open_selected(self):
        i=self.table.currentRow()
        if i<0 or i>=len(self.rows):return
        ref,_=self.rows[i];state=inspect_reference(self.session.document,ref) if isinstance(ref,ResultReference) else self.rows[i][1]
        dialog=QDialog(self);dialog.setWindowTitle('只读结果详情 · '+getattr(ref,'title',ref.artifact_id));dialog.resize(1000,660)
        box=QVBoxLayout(dialog);summary=QLabel(f'{STATUS[state.capability]} | 原始运行：{state.original_status} | 原始质量：{state.quality}\n'+ '；'.join(state.reasons));summary.setWordWrap(True);summary.setObjectName('Notice');box.addWidget(summary)
        tabs=QTabWidget();box.addWidget(tabs,1);trace=QPlainTextEdit();trace.setReadOnly(True)
        trace.setPlainText(json.dumps({'reference':ref.model_dump(mode='json'),'code':state.code,'origin':state.origin,'quality':state.quality,'metadata':state.metadata,'limitations':state.reasons,'views':[v.model_dump(mode='json',exclude={'samples','series','fn_points'}) for v in state.views]},ensure_ascii=False,indent=2));tabs.addTab(trace,'结果详情 / 追溯 / 限制')
        for view in state.views:
            if state.capability=='unavailable':break
            pane=QWidget();layout=QVBoxLayout(pane);caption=QLabel(f'{view.display_id} · {view.metric} [{view.unit}] · 时间={view.time_s} s · 高度={view.height_m} m · 监测点={view.receptor_id}\n原始离散数据表；未知保持空值，不连接、不插值、不补零。');caption.setWordWrap(True);layout.addWidget(caption)
            if view.samples:
                headers=['点ID','X (m)','Y (m)','高度 (m)',view.unit,'原始状态'];rows=[(p.point_id,p.x_m,p.y_m,p.z_m,p.value,p.status) for p in view.samples]
            elif view.series:
                headers=['时间 (s)',view.unit,'原始状态'];rows=[(p.time_s,p.value,p.status) for p in view.series]
            elif view.fn_points:
                headers=['N','F (1/year)'];rows=list(view.fn_points)
            else:
                headers=['指标','原值','单位','含义'];rows=[(p.label,p.value,p.unit,p.meaning) for p in view.table]
            table=QTableWidget(len(rows),len(headers));table.setHorizontalHeaderLabels(headers);table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            for j,row in enumerate(rows):
                for k,value in enumerate(row):
                    item=QTableWidgetItem('未知 / 空值' if value is None else str(value));table.setItem(j,k,item)
            table.horizontalHeader().setStretchLastSection(True);layout.addWidget(table);tabs.addTab(pane,f'{view.display_id} / z={view.height_m}')
        close=QPushButton('关闭（不运行计算）');close.clicked.connect(dialog.accept);box.addWidget(close);dialog.exec();self.reload()
