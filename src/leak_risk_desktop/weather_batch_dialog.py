"""Manual generic weather records, deliberately without client-format import."""
from common import feature_flags as features
from PySide6.QtCore import QThread,Signal
from PySide6.QtWidgets import QDialog,QVBoxLayout,QHBoxLayout,QLabel,QComboBox,QTableWidget,QTableWidgetItem,QPushButton,QProgressBar
from .weather_batch import run_batch,validate_combinations

class BatchWorker(QThread):
    progress=Signal(object)
    outcome=Signal(str)
    def __init__(self,runs,task,rows,retry,parent):
        super().__init__(parent);self.runs=runs;self.task=task;self.rows=rows;self.retry=retry
    def run(self):
        try:
            state=run_batch(self.runs,self.task,self.rows,cancel=self.isInterruptionRequested,progress=self.progress.emit,retry_failed=self.retry)
            complete=sum(c['status']=='succeeded' for c in state['cases'].values())
            self.outcome.emit(f'已完成{complete}/{len(self.rows)}个工况。状态已保存，可用相同来源和组合继续或重试；历史结果保留。')
        except Exception as exc:self.outcome.emit(str(exc))

class WeatherBatchDialog(QDialog):
    def __init__(self,host):
        super().__init__(host);self.host=host;self.worker=None;self.runs=host.trial_runs()
        self.setWindowTitle('多风向、多风速批量计算');self.resize(1080,620)
        box=QVBoxLayout(self);note=QLabel('通用框架：采用已保存的单工况输入，仅替换气象字段。串行上限1；联合概率和必须为1。风向为北起顺时针来向。无默认风玫瑰；静风及模型适用性仍按原模型拦截。')
        note.setWordWrap(True);box.addWidget(note);self.source=QComboBox();box.addWidget(self.source)
        from .scenario_workspace import STEADY,TRANSIENT
        for task,request,state in self.runs.list():
            if request.get('kind')=='m3' and request.get('model') in (STEADY,TRANSIENT) and not request.get('metadata',{}).get('weather_batch_id'):
                self.source.addItem(f'{request.get("metadata",{}).get("name",task)} [{task}]',task)
        self.table=QTableWidget(0,7);self.table.setHorizontalHeaderLabels(['风向deg','风速m/s','风速分箱','稳定度A–F','联合概率','静风true/false','来源ID']);self.table.horizontalHeader().setStretchLastSection(True);box.addWidget(self.table,1)
        actions=QHBoxLayout();self.buttons=[]
        for label,callback in [('加载已有批次',self.load_batch),('添加空白组合',self.add_row),('删除选中组合',self.remove_row),('开始/识别断点',lambda:self.start(False)),('重试失败/中断',lambda:self.start(True))]:
            button=QPushButton(label);button.clicked.connect(callback);actions.addWidget(button);self.buttons.append(button)
        self.cancel=QPushButton('取消计算');self.cancel.clicked.connect(self.cancel_run);self.cancel.setEnabled(False);actions.addWidget(self.cancel);box.addLayout(actions)
        self.progress=QProgressBar();box.addWidget(self.progress);self.status=QLabel('请填写真实气象组合及来源。未填写时不生成任务。');self.status.setWordWrap(True);box.addWidget(self.status)
    def add_row(self):self.table.insertRow(self.table.rowCount())
    def load_batch(self):
        import json
        from PySide6.QtWidgets import QInputDialog
        try:
            from .weather_batch import batch_directory
            files=sorted(batch_directory(self.runs).glob('*.json'))
            if not files:raise ValueError('当前项目尚无已保存的气象批次。')
            name,ok=QInputDialog.getItem(self,'继续气象批算','选择批次',[p.stem for p in files],0,False)
            if not ok:return
            data=json.loads(next(p for p in files if p.stem==name).read_text(encoding='utf-8'));spec=data['spec']
            if spec['owner']!=self.runs.owner:raise ValueError('批次不属于当前项目。')
            index=self.source.findData(spec['source_task'])
            if index<0:raise ValueError('批次原始输入已缺失，不能推测替代来源。')
            self.source.setCurrentIndex(index);self.table.setRowCount(0)
            for row in spec['cases']:
                i=self.table.rowCount();self.table.insertRow(i)
                for j,key in enumerate(('wind_direction_deg','wind_speed_m_s','wind_speed_bin','stability_class','joint_probability','calm_flag','source_id')):
                    self.table.setItem(i,j,QTableWidgetItem(str(row[key]).lower() if key=='calm_flag' else str(row[key])))
            self.status.setText('已读取原批次；开始时会核验实际任务状态，已成功结果不重算。')
        except Exception as exc:self.status.setText(str(exc))
    def remove_row(self):
        for row in sorted({v.row() for v in self.table.selectedIndexes()},reverse=True):self.table.removeRow(row)
    def records(self):
        rows=[]
        for i in range(self.table.rowCount()):
            values=[self.table.item(i,j).text().strip() if self.table.item(i,j) else '' for j in range(7)]
            if values[5].lower() not in ('true','false'):raise ValueError(f'第{i+1}行：静风请明确填写true或false。')
            rows.append(dict(wind_direction_deg=float(values[0]),wind_speed_m_s=float(values[1]),wind_speed_bin=values[2],stability_class=values[3].upper(),joint_probability=float(values[4]),calm_flag=values[5].lower()=='true',source_id=values[6]))
        return [c.model_dump() for c in validate_combinations(rows)]
    def start(self,retry):
        try:
            if not self.source.currentData():raise ValueError('请先保存一个可用的M3计算输入。')
            rows=self.records()
            self.worker=BatchWorker(self.runs,self.source.currentData(),rows,retry,self)
            self.worker.progress.connect(self.on_progress);self.worker.outcome.connect(self.status.setText);self.worker.finished.connect(self.batch_finished)
            for button in self.buttons:button.setEnabled(False)
            self.table.setEnabled(False);self.source.setEnabled(False);self.cancel.setEnabled(True);self.worker.start()
        except Exception as exc:self.status.setText(str(exc))
    def on_progress(self,info):
        self.progress.setValue(int(100*info['done']/max(1,info['total'])))
        self.status.setText(f'{info["done"]}/{info["total"]} · {info["case_id"]} · {info.get("status","")} · {info.get("message","")}')
    def batch_finished(self):
        for button in self.buttons:button.setEnabled(True)
        self.table.setEnabled(True);self.source.setEnabled(True);self.cancel.setEnabled(False)
    def cancel_run(self):
        if self.worker:self.worker.requestInterruption();self.status.setText('已请求取消，等待当前求解器安全停止。')
    def closeEvent(self,event):
        if self.worker and self.worker.isRunning():self.cancel_run();event.ignore()
        else:super().closeEvent(event)

def open_weather_batch(host):
    features.require_enabled('WEATHER_BATCH')
    if not host.session.path:raise ValueError('请先打开并保存项目。')
    WeatherBatchDialog(host).exec()
