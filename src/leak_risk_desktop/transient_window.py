"""Additive P1-2B desktop page; frozen P0/P1-1/P1-2A widgets are reused."""
from pathlib import Path
from PySide6.QtWidgets import QTabWidget,QScrollArea,QLabel
from .p12_window import P12MainWindow,RunPage,SteadyWorker,STATES
from .scenario_workspace import ScenarioWorkspace,TRANSIENT
from .transient_run import TransientRunService
from .workspace import WorkspaceError
from .transient_browser import TransientResultBrowser

class TransientRunPage(RunPage):
    def __init__(self,host):
        super().__init__(host)
        title=self.findChild(QLabel,'PageTitle');title.setText('P1-2B · 有限持续动态烟羽受控运行');title.setWordWrap(True)
        self.note.setText('仅 gaussian_transient_plume_v0.1。\n资源预算和汇总上限须在模块2执行选项中明确配置。原始时序结果只提供受限元数据浏览；不进入正式动态毒性风险链。无可靠取消能力。')
        self.run_button.setText('提交所选动态快照运行')
        self.view.setText('查看此任务元数据（P0-B受限只读）')
        self.update_selection()

    def service(self):
        p=self.host.session.path
        if p is None:raise WorkspaceError('workspace_path_required','workspace','请先保存项目')
        if p not in self.services:self.services[p]=TransientRunService(p)
        return self.services[p]

    def update_selection(self,*_):
        doc=self.host.scenarios.doc
        self.editing.setText('正在编辑：'+('未打开场景' if doc is None else f'{doc.scenario.scenario_id} / v{doc.scenario.scenario_version} / {doc.scenario.calculation_mode}')+(' · 未保存修改（禁止提交）' if self.host.scenarios.dirty else ''))
        data=self.snapshots.currentData();enabled=False
        if data:
            ref,item=data;s=item.document.scenario
            self.selected.setText(f'本次运行：{s.scenario_id} / v{s.scenario_version}\n快照文件：{Path(item.native.path).name}\n输入SHA-256：{item.native.sha256}\n执行选项：'+('未配置，运行阻断' if item.document.execution_configuration is None else '已单独保存，提交时复验资源预算及汇总限制'))
            self.selected.setToolTip(item.native.path)
            enabled=doc is not None and not self.host.scenarios.dirty and doc==item.document and not self.host.session.readonly and not self.host.session.dirty and not self.host.form_dirty and not self.host.reference_dirty
            enabled=enabled and not any(w.isRunning() and w.service.path==self.host.session.path for w in self.workers)
            enabled=enabled and item.document.execution_configuration is not None
            if enabled:enabled=not (self.service().root/ref.sha256).exists()
        else:self.selected.setText('没有所选动态快照。先在模块2明确配置执行预算、确认警告并创建不可变快照。')
        self.run_button.setEnabled(enabled)

    def reload(self,*_):
        prior=self.snapshots.currentData();prior_id=prior[0].artifact_id if prior else None
        self.snapshots.blockSignals(True);self.snapshots.clear()
        try:
            if self.host.session.document:
                for ref,item,error in ScenarioWorkspace(self.host.session).items():
                    if error:self.host.session.notify(3,'snapshot_unreadable',error)
                    elif item.kind=='snapshot' and item.document.scenario.calculation_mode==TRANSIENT:
                        s=item.document.scenario;self.snapshots.addItem(f'{s.scenario_name} · v{s.scenario_version} · {ref.artifact_id}',(ref,item))
                        if ref.artifact_id==prior_id:self.snapshots.setCurrentIndex(self.snapshots.count()-1)
        except (ValueError,OSError,TypeError) as error:self.host.report(error)
        finally:self.snapshots.blockSignals(False)
        self.update_selection();self.poll()

    def submit(self):
        try:
            self.update_selection()
            if not self.run_button.isEnabled():raise WorkspaceError('editing_not_saved','scenario','打开与所选动态快照相同的保存版本，明确执行预算并保存')
            ref,_=self.snapshots.currentData();doc=self.host.scenarios.doc
            service=self.service();receipt=service.submit(self.host.session,ref,scenario_id=doc.scenario.scenario_id,scenario_version=doc.scenario.scenario_version)
            worker=SteadyWorker(service,receipt,self);self.workers.append(worker)
            worker.completed.connect(lambda result,w=worker:self.completed(w,result));worker.finished.connect(self.poll)
            self.host.session.notify(3,'transient_submitted',f'动态任务 {receipt.artifact_id} 已提交；固定快照v{doc.scenario.scenario_version}及独立执行选项')
            worker.start();self.poll()
        except (ValueError,TypeError,OSError) as error:
            self.host.report(error);self.details.setPlainText('动态预检/提交失败：'+str(error))

    def completed(self,worker,result):
        if worker.service.path!=self.host.session.path or worker not in self.workers:return
        try:
            task=worker.service.submission(worker.receipt)
            if self.context()!=(worker.service.path,task.workspace_id,task.project_id):return
            if not isinstance(result,Exception):
                if result.application_task_id!=worker.receipt.artifact_id or result.submission_sha256!=worker.receipt.sha256:
                    raise WorkspaceError('callback_task_mismatch','task','动态回调任务身份不一致')
                result=worker.service.read(worker.receipt)
        except (ValueError,OSError,TypeError) as error:self.host.report(error);return
        if isinstance(result,Exception):self.host.report(result);return
        if not self.host.session.dirty and not self.host.form_dirty:
            try:
                doc,h=self.host.session.store.load(worker.service.path)
                if (doc.workspace_id,doc.m1_project_id)!=(task.workspace_id,task.project_id):
                    raise WorkspaceError('callback_project_mismatch','task','回读项目身份不一致')
                self.host.session.document=doc;self.host.session.saved=doc;self.host.session.disk_hash=h
                self.host.session.state='readonly' if self.host.session.readonly else 'saved'
            except (ValueError,OSError) as error:self.host.report(error)
        self.host.session.notify(3,'transient_'+result.status,f'{result.application_task_id}：{STATES[result.status]}；'+(result.error_message or '完整工件已回读；仅元数据可浏览，不认可时序数值或工程质量'))
        self.host.refresh();self.poll()

    def show_task(self,index):
        super().show_task(index)
        if self.rows_context!=self.context() or index<0 or index>=len(self.rows):self.view.setEnabled(False);return
        _,state,error=self.rows[index]
        self.view.setEnabled(not error and state is not None and state.status=='succeeded' and state.result_reference is not None)

    def browse(self):
        index=self.tasks.currentRow()
        if self.rows_context!=self.context() or index<0 or index>=len(self.rows):return
        try:
            ref,_,_=self.rows[index];state=self.service().read(ref)
            if state.status!='succeeded':raise ValueError('动态任务尚无可验证工件')
            self.host.navigate(6)
            if self.host.current_page!=6:return
            browser=self.host.result_browser;browser.lane.setCurrentIndex(1)
            browser.search.setText(state.snapshot_id);browser.reload()
        except (ValueError,OSError) as error:self.host.report(error)

class P12BMainWindow(P12MainWindow):
    def __init__(self):
        super().__init__()
        old_browser=self.result_scroll.takeWidget()
        self.result_browser=TransientResultBrowser(self.session,self.refresh,self.report)
        self.result_scroll.setWidget(self.result_browser)
        old_browser.deleteLater()
        # The inherited 880 logical-pixel minimum exceeds a 1366-physical-pixel
        # desktop at 150% Qt scaling on a 125% Windows display. Scrolling, not
        # clipping or enlarged minimum geometry, keeps the narrow view usable.
        self.setMinimumSize(700,400)
        steady=self.stack.widget(3);self.stack.removeWidget(steady)
        tabs=QTabWidget();tabs.addTab(steady,'稳态高斯（P1-2A）')
        self.dynamic_runs=TransientRunPage(self)
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setWidget(self.dynamic_runs)
        tabs.addTab(scroll,'有限持续动态烟羽（P1-2B）')
        self.stack.insertWidget(3,tabs)
        self.limit.setText('P1-2B：稳态与有限持续动态烟羽受控运行；动态原生结果仅受限元数据。DEGADIS、M4～M6新计算未接通。')
        self.findChild(QLabel,'SidebarFootnote').setText('P1-2B · 动态烟羽受控运行\n不是整个P1-2完成')
        self.refresh()
    def refresh(self):
        super().refresh()
        if hasattr(self,'dynamic_runs'):
            self.status.setText('P1-2B | 快照与预算独立绑定 | 动态结果数值展示受限')
            self.dynamic_runs.update_selection()
    def navigate(self,index):
        super().navigate(index)
        if index==3 and self.current_page==3 and hasattr(self,'dynamic_runs'):self.dynamic_runs.reload()
    def reset_context(self):
        super().reset_context()
        if hasattr(self,'dynamic_runs'):self.dynamic_runs.reset_context()
    def closeEvent(self,event):
        if hasattr(self,'dynamic_runs') and any(w.isRunning() for w in self.dynamic_runs.workers):
            self.session.notify(self.current_page,'run_in_progress','动态后台任务运行中；无可靠取消能力，请等待完成');self.refresh();event.ignore();return
        super().closeEvent(event)
