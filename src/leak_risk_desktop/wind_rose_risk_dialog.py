"""Integrated wind-rose risk import and execution dialog."""
from PySide6.QtCore import Qt,QThread,QSignalBlocker,Signal,Slot
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QComboBox,QPushButton,
    QTableWidget,QTableWidgetItem,QHeaderView,QProgressBar,QFileDialog,QDialogButtonBox)

from common import feature_flags as features
from .wind_rose_risk import parse_wind_rose,run_wind_rose_risk


class WindRoseRiskWorker(QThread):
    progress=Signal(object);succeeded=Signal(object);failed=Signal(str)
    def __init__(self,runs,document,base_task,base_row,risk_kind,risk_arguments,vce_template_task=None):
        super().__init__();self.runs=runs;self.document=document;self.base_task=base_task;self.base_row=base_row
        self.risk_kind=risk_kind;self.risk_arguments=risk_arguments;self.vce_template_task=vce_template_task
    def run(self):
        try:
            result=run_wind_rose_risk(self.runs,self.document,self.base_task,self.base_row,self.risk_kind,
                self.risk_arguments,vce_template_task=self.vce_template_task,cancel=self.isInterruptionRequested,
                progress=lambda value:self.progress.emit(value))
            self.succeeded.emit(result)
        except Exception as exc:self.failed.emit(str(exc))


class WindRoseRiskDialog(QDialog):
    def __init__(self,page):
        super().__init__(page);features.require_enabled('WIND_ROSE_RISK')
        self.page=page;self.document=None;self.worker=None;self.setWindowTitle('风玫瑰条件下的个人风险与社会风险')
        self.setModal(True)
        self.setMinimumSize(820,570);layout=QVBoxLayout(self)
        lead=QLabel('选择一个已有稳态高斯或重气泄漏场景。风向为气象来向；稳定度及其他场景参数保持不变。联合概率只计一次，不自动归一化。重气仅计算H₂S毒性风险，不调用VCE。')
        lead.setWordWrap(True);layout.addWidget(lead)
        row=QHBoxLayout();row.addWidget(QLabel('泄漏场景'))
        self.source=QComboBox();row.addWidget(self.source,1)
        row.addWidget(QLabel('事故类型'));self.kind=QComboBox();self.kind.addItem('稳态有毒扩散','toxic_dispersion');self.kind.addItem('VCE','vce');row.addWidget(self.kind)
        self.import_button=QPushButton('导入风玫瑰表');self.import_button.clicked.connect(self.import_table);row.addWidget(self.import_button);layout.addLayout(row)
        saved_row=QHBoxLayout();saved_row.addWidget(QLabel('项目已保存风玫瑰'))
        self.saved_weather=QComboBox();saved_row.addWidget(self.saved_weather,1)
        self.use_saved=QPushButton('选用已保存资料');self.use_saved.clicked.connect(self.import_saved)
        saved_row.addWidget(self.use_saved);layout.addLayout(saved_row)
        self.source_note=QLabel();self.source_note.setWordWrap(True);layout.addWidget(self.source_note)
        self.table=QTableWidget(0,6);self.table.setHorizontalHeaderLabels(['序号','气象来向（°）','代表风速（m/s）','风速档','全年联合概率','状态'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents);self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers);layout.addWidget(self.table,1)
        self.summary=QLabel('尚未导入风玫瑰数据。');layout.addWidget(self.summary)
        self.status=QLabel('');self.status.setWordWrap(True);layout.addWidget(self.status)
        self.progress=QProgressBar();self.progress.setRange(0,100);self.progress.setValue(0);self.progress.setFormat('尚未开始');layout.addWidget(self.progress)
        buttons=QHBoxLayout();self.start=QPushButton('开始计算');self.start.setProperty('role','primary');self.start.clicked.connect(self.start_calculation);buttons.addWidget(self.start)
        self.cancel=QPushButton('取消计算');self.cancel.setEnabled(False);self.cancel.clicked.connect(self.cancel_calculation);buttons.addWidget(self.cancel)
        buttons.addStretch();close=QDialogButtonBox(QDialogButtonBox.StandardButton.Close);close.rejected.connect(self.reject);buttons.addWidget(close);layout.addLayout(buttons)
        self.source.currentIndexChanged.connect(self.update_source_note);self.kind.currentIndexChanged.connect(self.update_source_note)
        self.weather_context = None
        self.reload_sources()

    def reload_sources(self):
        previous=self.source.currentData();blocker=QSignalBlocker(self.source)
        self.source.clear();runs=self.page.host.trial_runs()
        for row in self.page._rows:
            if row.get('kind')!='toxic_dispersion' or row.get('state')!='succeeded':continue
            try:request=runs.request(row['task'])
            except (OSError,ValueError,KeyError):continue
            if request.get('metadata',{}).get('weather_case_id'):continue
            from .scenario_workspace import DEGADIS
            label='重气H₂S' if request.get('model')==DEGADIS else '稳态高斯'
            self.source.addItem(row.get('name','泄漏场景')+' · '+label,row['task'])
        index=self.source.findData(previous);self.source.setCurrentIndex(index if index>=0 else 0)
        blocker.unblock()
        self.update_source_note()

    def clear_weather(self, message):
        self.document = None
        self.table.setRowCount(0)
        self.summary.setText('尚未选用风玫瑰资料。')
        self.status.setText(message)
        self.progress.setValue(0)
        self.progress.setFormat('尚未开始')
        self.start.setEnabled(False)

    def update_source_note(self):
        task=self.source.currentData();kind=self.kind.currentData()
        if not task:
            self.weather_context = None
            self.clear_weather('请先完成当前区域的扩散计算。')
            self.saved_weather.clear()
            self.source_note.setText('当前区域没有可用的原始稳态高斯或含H₂S重气泄漏结果。')
            return
        request=self.page.host.trial_runs().request(task);stability=request['inputs'].get('stability_class','未设置')
        from .risk_workspace import binding
        session = self.page.host.session
        context = (session.path, session.document.workspace_id, binding(request))
        if context != self.weather_context:
            self.clear_weather('请选用当前区域的气象资料，或导入风玫瑰表。')
            self.weather_context = context
        from .scenario_workspace import DEGADIS
        heavy=request.get('model')==DEGADIS
        self.kind.blockSignals(True)
        self.kind.setItemText(0,'重气H₂S有毒扩散' if heavy else '稳态有毒扩散')
        self.kind.model().item(1).setEnabled(not heavy)
        if heavy:self.kind.setCurrentIndex(0)
        self.kind.blockSignals(False);kind=self.kind.currentData()
        text=f'固定条件：稳定度 {stability}；批算只替换气象来向和代表风速。'
        if heavy:text+=' H₂S采用保存的稳态剖面；暴露时间取用户值与释放持续时间较小值，上限30 min。未知浓度不补零。'
        if kind=='vce':
            template=self.page.wind_rose_vce_template(task)
            text+=(' 已找到关联VCE后果，将沿用其爆炸参数。' if template else ' 尚未找到关联VCE结果；请先完成该扩散场景的VCE计算。')
        self.source_note.setText(text)
        self.reload_saved_weather()

    def import_table(self):
        path,_=QFileDialog.getOpenFileName(self,'导入风玫瑰联合概率表','','气象数据 (*.csv *.xlsx)')
        if not path:return
        try:self.document=parse_wind_rose(path)
        except Exception as exc:self.clear_weather(str(exc));return
        self.show_document()

    def reload_saved_weather(self):
        from .m1_weather import WeatherManager
        from .risk_workspace import binding
        old=self.saved_weather.currentData();self.saved_weather.clear()
        task=self.source.currentData()
        if not task:return
        region=binding(self.page.host.trial_runs().request(task))
        for record in WeatherManager(self.page.host.session).list():
            if record.mode=='wind_rose' and region in {(r.region_id,r.region_version) for r in record.regions}:
                self.saved_weather.addItem(f'{record.name} · 版本{record.version} · {len(record.wind_rose_rows)}组',(record.weather_id,record.version))
        index=self.saved_weather.findData(old)
        if index>=0:self.saved_weather.setCurrentIndex(index)

    def import_saved(self):
        from .m1_weather import WeatherManager
        from .wind_rose_risk import wind_rose_from_weather
        identity=self.saved_weather.currentData()
        if identity is None:self.clear_weather('当前区域尚无已保存风玫瑰资料，请先在基础数据管理中保存。');return
        try:self.document=wind_rose_from_weather(WeatherManager(self.page.host.session).get(*identity))
        except Exception as exc:self.clear_weather(str(exc));return
        self.show_document()

    def show_document(self):
        self.start.setEnabled(self.worker is None and bool(self.source.currentData()))
        self.table.setRowCount(len(self.document.records))
        for i,row in enumerate(self.document.records):
            values=(i+1,f'{row.wind_direction_deg:g}',f'{row.representative_speed_m_s:g}',row.wind_speed_bin,
                f'{row.joint_probability:.12g}','参与计算' if row.joint_probability>0 else '概率为0，不提交')
            for column,value in enumerate(values):
                item=QTableWidgetItem(str(value));item.setTextAlignment(Qt.AlignmentFlag.AlignCenter);self.table.setItem(i,column,item)
        self.summary.setText(f'资料：{self.document.source_name}｜共{len(self.document.records)}条｜参与计算{len(self.document.active_records)}条｜联合概率合计 {self.document.probability_total:.12g}')
        self.status.setText('已读取；风向按气象来向解释，稳定度沿用所选场景。')

    def set_running(self,value):
        for widget in (self.source,self.kind,self.import_button,self.start,self.saved_weather,self.use_saved):widget.setEnabled(not value)
        self.start.setEnabled(not value and self.document is not None and bool(self.source.currentData()))
        self.cancel.setEnabled(value)

    def start_calculation(self):
        if self.worker is not None:return
        if self.document is None:self.status.setText('请先导入风玫瑰数据表。');return
        task=self.source.currentData()
        if not task:self.status.setText('请选择已有泄漏场景。');return
        try:
            payload=self.page.wind_rose_risk_inputs(task,self.kind.currentData())
        except Exception as exc:self.status.setText(str(exc));return
        self.worker=WindRoseRiskWorker(self.page.host.trial_runs(),self.document,task,payload['row'],self.kind.currentData(),
            payload['risk_arguments'],payload.get('vce_template_task'))
        self.worker.progress.connect(self.on_progress,Qt.ConnectionType.QueuedConnection)
        self.worker.succeeded.connect(self.on_success,Qt.ConnectionType.QueuedConnection)
        self.worker.failed.connect(self.on_failure,Qt.ConnectionType.QueuedConnection)
        self.worker.finished.connect(self.on_finished,Qt.ConnectionType.QueuedConnection)
        self.status.setText('正在计算，已完成并通过校验的扩散工况将继续使用。')
        self.set_running(True);self.progress.setValue(0);self.progress.setFormat('正在准备计算');self.worker.start()

    @Slot(object)
    def on_progress(self,value):
        stage=value.get('stage') or value.get('message') or value.get('status') or '正在计算'
        percent=value.get('percent')
        if percent is None:
            done=value.get('done',value.get('completed',0));total=value.get('total',1);percent=int(100*done/max(1,total))
        self.progress.setValue(max(0,min(99,int(percent))));self.progress.setFormat(stage+' · %p%')

    @Slot(object)
    def on_success(self,result):
        self.progress.setValue(100);self.progress.setFormat('计算完成')
        detail='个人风险和社会风险已生成。' if result['status']=='succeeded' else '已形成部分结果，请查看结果页的后果覆盖与人口完整性说明。'
        self.status.setText(f'已完成{result["active_weather_count"]}条气象记录；联合概率合计{result["probability_total"]:.12g}。'+detail)
        self.page.host._m5_preferred_task=result['task'];self.page.note.setText(self.status.text())
        self.page.show_results()
        self.page.host.results_framework.risk_results_page.reload()

    @Slot(str)
    def on_failure(self,text):
        self.progress.setValue(0);self.progress.setFormat('计算未完成');self.status.setText(text)

    @Slot()
    def on_finished(self):
        worker=self.worker;self.worker=None;self.set_running(False)
        if worker is not None:worker.deleteLater()

    def cancel_calculation(self):
        if self.worker is not None:
            self.worker.requestInterruption();self.cancel.setEnabled(False);self.status.setText('已请求安全取消；未完成工况不会进入风险汇总。')

    def closeEvent(self,event):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText('计算运行中，请先取消并等待当前工作单元结束。');event.ignore();return
        super().closeEvent(event)

    def reject(self):
        if self.worker is not None:
            self.status.setText('请先取消并等待计算结束后关闭。')
            return
        super().reject()
