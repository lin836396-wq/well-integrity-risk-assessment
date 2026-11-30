"""Additive P1-2A window. P0/P1-1 source and contracts remain frozen."""
from pathlib import Path
from PySide6.QtCore import QThread,Signal,QTimer,Qt
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QComboBox,QPlainTextEdit,QListWidget,QListWidgetItem,QProgressBar,QScrollArea
from .p1_window import P1MainWindow
from .scenario_workspace import ScenarioWorkspace,STEADY
from .steady_run import SteadyRunService
from .workspace import WorkspaceSession,WorkspaceError

STATES={'pending':'待运行','running':'运行中','succeeded':'成功 · 可查看受限结果','failed':'失败 / 不可认定成功'}

class SteadyWorker(QThread):
    completed=Signal(object)
    def __init__(self,service,receipt,parent):
        super().__init__(parent);self.service=service;self.receipt=receipt
    def run(self):
        try:self.completed.emit(self.service.execute(self.receipt))
        except Exception as exc:self.completed.emit(exc) # UI records unexpected task infrastructure failure

class RunPage(QWidget):
    def __init__(self,host):
        super().__init__();self.host=host;self.services={};self.workers=[];self.rows=[];self.rows_context=None
        box=QVBoxLayout(self)
        title=QLabel('P1-2A · 稳态高斯受控运行');title.setObjectName('PageTitle');box.addWidget(title)
        self.note=QLabel('仅 gaussian_briggs_v1.1；选择已保存、回读核验的快照。动态烟羽/DEGADIS运行未授权，其表单与快照仍可用。无可靠后台取消能力，不提供取消计算按钮。');self.note.setWordWrap(True);box.addWidget(self.note)
        self.editing=QLabel();self.editing.setWordWrap(True);box.addWidget(self.editing)
        row=QHBoxLayout();self.snapshots=QComboBox();self.snapshots.setAccessibleName('本次运行的持久化快照');self.snapshots.setMinimumContentsLength(15);self.snapshots.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon);row.addWidget(self.snapshots,1)
        reload=QPushButton('刷新已保存快照');reload.clicked.connect(self.reload);row.addWidget(reload);box.addLayout(row)
        self.selected=QLabel();self.selected.setWordWrap(True);box.addWidget(self.selected)
        self.run_button=QPushButton('提交所选稳态快照运行');self.run_button.clicked.connect(self.submit);box.addWidget(self.run_button)
        self.progress=QProgressBar();self.progress.setRange(0,1);box.addWidget(self.progress)
        self.tasks=QListWidget();self.tasks.setMinimumHeight(120);self.tasks.currentRowChanged.connect(self.show_task);box.addWidget(self.tasks)
        self.details=QPlainTextEdit();self.details.setReadOnly(True);self.details.setMinimumHeight(140);box.addWidget(self.details)
        self.view=QPushButton('查看此任务结果（P0-B只读）');self.view.clicked.connect(self.browse);self.view.setEnabled(False);box.addWidget(self.view)
        self.snapshots.currentIndexChanged.connect(self.update_selection)
        self.timer=QTimer(self);self.timer.setInterval(500);self.timer.timeout.connect(self.poll);self.timer.start()
        self.update_selection()

    def service(self):
        p=self.host.session.path
        if p is None:raise WorkspaceError('workspace_path_required','workspace','请先保存项目')
        if p not in self.services:self.services[p]=SteadyRunService(p)
        return self.services[p]

    def context(self):
        doc=self.host.session.document
        return (self.host.session.path,doc.workspace_id,doc.m1_project_id) if doc else None

    def clear_tasks(self,message='当前项目尚未提交任务'):
        self.rows=[]
        self.tasks.blockSignals(True);self.tasks.clear();self.tasks.setCurrentRow(-1);self.tasks.blockSignals(False)
        self.details.setPlainText(message);self.view.setEnabled(False)

    def reset_context(self):
        self.rows_context=self.context();self.clear_tasks()
        self.snapshots.blockSignals(True);self.snapshots.clear();self.snapshots.blockSignals(False)
        self.reload()

    def update_selection(self,*_):
        doc=self.host.scenarios.doc
        self.editing.setText('正在编辑：'+('未打开场景' if doc is None else f'{doc.scenario.scenario_id} / v{doc.scenario.scenario_version} / {doc.scenario.calculation_mode}')+(' · 未保存修改（禁止提交）' if self.host.scenarios.dirty else ''))
        data=self.snapshots.currentData();enabled=False
        if data:
            ref,item=data;s=item.document.scenario
            self.selected.setText(f'本次运行：{s.scenario_id} / v{s.scenario_version}\n快照文件：{item.native.path}\n原始输入SHA-256：{item.native.sha256}')
            enabled=doc is not None and not self.host.scenarios.dirty and doc==item.document and not self.host.session.readonly and not self.host.session.dirty and not self.host.form_dirty and not self.host.reference_dirty
            enabled=enabled and not any(w.isRunning() and w.service.path==self.host.session.path for w in self.workers)
        else:self.selected.setText('没有所选稳态快照。请先在模块2打开对应修订并创建不可变快照；不能使用编辑区临时值。')
        # Service has an atomic duplicate guard as well; UI busy state is not authorization.
        self.run_button.setEnabled(enabled)

    def reload(self,*_):
        prior=self.snapshots.currentData();prior_id=prior[0].artifact_id if prior else None
        self.snapshots.blockSignals(True);self.snapshots.clear()
        try:
            if self.host.session.document:
                for ref,item,error in ScenarioWorkspace(self.host.session).items():
                    if error:self.host.session.notify(3,'snapshot_unreadable',error)
                    elif item.kind=='snapshot' and item.document.scenario.calculation_mode==STEADY:
                        s=item.document.scenario;self.snapshots.addItem(f'{s.scenario_name} · v{s.scenario_version} · {ref.artifact_id}',(ref,item))
                        if ref.artifact_id==prior_id:self.snapshots.setCurrentIndex(self.snapshots.count()-1)
        except (ValueError,OSError,TypeError) as e:self.host.report(e)
        finally:self.snapshots.blockSignals(False)
        self.update_selection();self.poll()

    def submit(self):
        try:
            self.update_selection()
            if not self.run_button.isEnabled():raise WorkspaceError('editing_not_saved','scenario','打开与所选快照相同的已保存版本；先保存或放弃编辑区修改')
            ref,item=self.snapshots.currentData();doc=self.host.scenarios.doc
            service=self.service();receipt=service.submit(self.host.session,ref,scenario_id=doc.scenario.scenario_id,scenario_version=doc.scenario.scenario_version)
            worker=SteadyWorker(service,receipt,self);self.workers.append(worker)
            worker.completed.connect(lambda result,w=worker:self.completed(w,result));worker.finished.connect(self.poll)
            self.host.session.notify(3,'steady_submitted',f'待运行任务 {receipt.artifact_id}；固定快照版本 v{doc.scenario.scenario_version}，后续编辑不改变任务输入')
            worker.start();self.poll()
        except (ValueError,TypeError,OSError) as e:self.host.report(e);self.details.setPlainText('预检/提交失败：'+str(e))

    def completed(self,worker,result):
        if worker.service.path!=self.host.session.path:return # no cross-project messages or data
        if worker not in self.workers:return
        try:
            task=worker.service.submission(worker.receipt)
            if self.context()!=(worker.service.path,task.workspace_id,task.project_id):return
            if not isinstance(result,Exception):
                if result.application_task_id!=worker.receipt.artifact_id or result.submission_sha256!=worker.receipt.sha256:
                    raise WorkspaceError('callback_task_mismatch','task','异步回调任务身份不一致；拒绝展示')
                result=worker.service.read(worker.receipt) # authoritative state, including unpersisted failure
        except (ValueError,OSError,TypeError) as error:self.host.report(error);return
        if isinstance(result,Exception):self.host.report(result);return
        # Never discard in-progress edits. Merge only the new result references
        # via a fresh saved workspace, keeping scenario editor objects untouched.
        if not self.host.session.dirty and not self.host.form_dirty:
            try:
                doc,h=self.host.session.store.load(worker.service.path)
                if (doc.workspace_id,doc.m1_project_id)!=(task.workspace_id,task.project_id):
                    raise WorkspaceError('callback_project_mismatch','task','回读项目身份不一致')
                self.host.session.document=doc;self.host.session.saved=doc;self.host.session.disk_hash=h
                self.host.session.state='readonly' if self.host.session.readonly else 'saved'
            except (ValueError,OSError) as e:self.host.report(e)
        self.host.session.notify(3,'steady_'+result.status,f'{result.application_task_id}：{STATES[result.status]}；'+(result.error_message or ('模型成功、工件和登记均回读通过；工程质量未升级' if result.status=='succeeded' else '以持久化任务记录为准')))
        self.host.refresh();self.poll()

    def poll(self):
        context=self.context()
        if context!=self.rows_context:
            self.rows_context=context;self.clear_tasks()
        if self.host.session.path is None:
            self.clear_tasks('请先保存项目；尚无运行任务');return
        try:
            old=self.tasks.currentRow()
            prior=self.rows[old][0] if 0<=old<len(self.rows) else None
            self.rows=self.service().tasks()
            texts=[error if error else f'{ref.artifact_id} · {STATES[state.status]} · {state.stage}' for ref,state,error in self.rows]
            if texts!=[self.tasks.item(i).text() for i in range(self.tasks.count())]:
                self.tasks.blockSignals(True);self.tasks.clear();self.tasks.addItems(texts);self.tasks.blockSignals(False)
                if self.rows:self.tasks.setCurrentRow(next((i for i,row in enumerate(self.rows) if prior is not None and row[0]==prior),0))
            self.show_task(self.tasks.currentRow())
            busy=any(w.isRunning() and w.service.path==self.host.session.path for w in self.workers)
            self.progress.setRange(0,0 if busy else 1);self.progress.setValue(0 if busy else 1)
            self.progress.setFormat('后台运行中（不提供进度百分比）' if busy else '任务状态见下方；不表示工程批准' if self.rows else '尚未提交任务')
            self.update_selection()
        except (ValueError,OSError,TypeError) as e:self.clear_tasks('任务读取失败：'+str(e))

    def show_task(self,index):
        self.view.setEnabled(False)
        if self.rows_context!=self.context() or index<0 or index>=len(self.rows):
            self.details.setPlainText('当前项目尚未提交任务' if not self.rows else '请选择当前项目任务');return
        ref,state,error=self.rows[index]
        if error:self.details.setPlainText(error);return
        text=state.model_dump_json(indent=2)
        if self.details.toPlainText()!=text:self.details.setPlainText(text)
        self.view.setEnabled(state.status=='succeeded')

    def browse(self):
        i=self.tasks.currentRow()
        if self.rows_context!=self.context() or i<0 or i>=len(self.rows):return
        try:
            ref,_,_=self.rows[i];state=self.service().read(ref)
            if state.status!='succeeded':raise ValueError('任务尚无可验证成功结果')
            self.host.navigate(6)
            if self.host.current_page!=6:return
            b=self.host.result_browser;b.lane.setCurrentIndex(1);b.search.setText(dict(state.result_reference.native_identity)['run_id']);b.reload()
        except (ValueError,OSError) as e:self.host.report(e)

class P12MainWindow(P1MainWindow):
    def __init__(self):
        super().__init__()
        old=self.stack.widget(3);retired=old.findChildren(QPushButton);self.disabled_actions=[x for x in self.disabled_actions if x not in retired]
        self.stack.removeWidget(old);old.deleteLater()
        self.runs=RunPage(self);scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setWidget(self.runs);self.stack.insertWidget(3,scroll)
        for b in self.scenarios.findChildren(QPushButton):
            if b.text()=='运行（P1-2未接通）':b.setText('本页不运行；请到气体扩散分析')
        self.limit.setText('P1-2A：仅稳态高斯受控运行。动态/DEGADIS仅场景和快照；M4～M6新计算、发布及导出未接通。')
        self.findChild(QLabel,'SidebarFootnote').setText('P1-2A · 仅稳态运行\n不是整个P1-2完成')
        self.refresh()
    def refresh(self):
        super().refresh()
        if hasattr(self,'runs'):
            self.status.setText('P1-2A | 编辑版本与运行快照分离 | 结果受限只读，不等于工程批准')
            self.runs.update_selection()
    def navigate(self,index):
        super().navigate(index)
        if self.current_page==3 and hasattr(self,'runs'):self.runs.reload()
    def reset_context(self):
        super().reset_context()
        if hasattr(self,'runs'):self.runs.reset_context()
    def closeEvent(self,event):
        if hasattr(self,'runs') and any(w.isRunning() for w in self.runs.workers):
            self.session.notify(self.current_page,'run_in_progress','有后台任务运行；无可靠取消能力，请等待任务结束后退出。可继续编辑或换页。');self.refresh();event.ignore();return
        super().closeEvent(event)
