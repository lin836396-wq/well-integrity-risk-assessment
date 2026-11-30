"""Integrated internal desktop v0.1; all physics delegated to existing modules."""
from __future__ import annotations
from common import feature_flags as features
from pathlib import Path
import sys
# Optional display libraries are isolated from the frozen Python environment.
# Append (never prepend): existing numerical libraries retain precedence.
if not getattr(sys, 'frozen', False):
    optional_dependencies = Path(__file__).resolve().parents[3]/'内测版交付'/'整套联动内测_V0.1'/'dependencies'
    if optional_dependencies.is_dir():
        sys.path.append(str(optional_dependencies))
import json
import math
import shutil
import tempfile
from datetime import datetime, timezone
from uuid import uuid4
from PySide6.QtCore import Qt,QThread,Signal,QTimer,QSize,Slot,QUrl
from PySide6.QtGui import QFont,QFontDatabase,QFontMetrics,QPixmap,QDesktopServices
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QGridLayout,QFormLayout,QLabel,QLineEdit,QPushButton,QFrame,QDialog,
    QComboBox,QCheckBox,QListWidget,QTableWidget,QTableWidgetItem,QScrollArea,QSizePolicy,QTabWidget,QFileDialog,QInputDialog,
    QPlainTextEdit,QHeaderView,QMessageBox,QSlider,QGroupBox,QApplication,QProgressBar)
from .m1_aggregate_window import M1AggregateMainWindow
from .trial_service import TrialRuns,raw,sha,loads,plain,STEADY,TRANSIENT,DEGADIS
from .trial_scenario_page import TrialScenarioPage
from .scenario_sources import ScenarioSourceCatalog
from .fire_controls import FireControls
from .fire_drafts import FireDrafts
from .fire_adapter import ABSOLUTE_TEMPERATURES, temperatures_to_display
from .scenario_workspace import dumps
from .m6_view_state import ViewPreferences
from .trial_risk import make_risk_request,population_sources,supports
from .window import PAGES,button,label,SYSTEM_NAME,apply_common_visuals
from .workspace import Message
from .visual_theme import (THEMES, apply_application_theme,
                           notify_theme_widgets, read_theme_preference,
                           style_matplotlib_figure, write_theme_preference)

VERSION='整套联动内测 V0.5.94 · 重气受点风险修订 · 2026-11-28'
NAMES={STEADY:'稳态高斯',TRANSIENT:'有限持续动态烟羽',DEGADIS:'重气扩散',
       'jet_fire':'喷射火','fireball':'火球','vce':'蒸气云爆炸','risk_v13':'风险筛查','risk_v14':'独立网格风险评价','steady_vce':'稳态可燃云—VCE'}
STATES={'queued':'等待计算','running':'正在计算','succeeded':'计算完成（内测）','partial':'部分结果可用（非完整成功）','failed':'计算失败',
        'cancelled':'已取消','interrupted':'上次未完成','unavailable':'结果不可用'}

def number(edit,name,integer=False,optional=False):
    text=edit.text().strip()
    if optional and not text:return None
    try:v=int(text) if integer else float(text)
    except ValueError:raise ValueError(f'请填写{name}的有效数值。')
    if not math.isfinite(v):raise ValueError(f'{name}必须为有限数值。')
    return v

def info(text):
    w=QLabel(text);w.setWordWrap(True);return w

class Worker(QThread):
    done=Signal(object)
    progress=Signal(object)
    request_ready=Signal(object)
    def __init__(self,runs,task,parent):super().__init__(parent);self.runs=runs;self.task=task
    def run(self):
        try:
            request=self.runs.request(self.task)
            self.request_ready.emit({k:request[k] for k in ('task_id','kind','model','metadata','created_at')})
            kwargs={'cancel_check':self.isInterruptionRequested} if request.get('kind') in ('link','cloud','m5') or request.get('model')==DEGADIS else {}
            result=self.runs.execute(self.task,progress_callback=self.progress.emit,**kwargs)
            if request.get('kind')=='link' and result[1].get('status')=='succeeded':
                from .tno_diagnostics import saved_result_notice
                try:self.completion_notice=saved_result_notice(self.runs,self.task)
                except (OSError,ValueError,KeyError,TypeError):
                    self.completion_notice='评价范围说明暂未读取，请在结果页核对已保存结果。'
            self.done.emit(result)
        except Exception as e:self.done.emit(e)


class ProjectLoadCancelled(Exception):
    pass


class ProjectExportWorker(QThread):
    progress = Signal(int, str)

    def __init__(self, project, destination, options, parent):
        super().__init__(parent)
        self.project = project
        self.destination = destination
        self.options = options
        self.error = None

    def run(self):
        from .project_transfer import export_project
        try:
            export_project(self.project, self.destination, **self.options,
                           progress_callback=lambda stage, value, total, text: self.progress.emit(value, text))
        except Exception as exc:
            self.error = exc


class ProjectExportDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle('导出完整项目包')
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        self.detail = info('核验工程资料及计算结果')
        self.bar = QProgressBar()
        self.bar.setValue(0)
        layout.addWidget(self.detail)
        layout.addWidget(self.bar)

    def reject(self):
        # The writer owns its partial file until publication or failure cleanup.
        pass

    @Slot(int, str)
    def update_progress(self, value, detail):
        self.detail.setText(detail)
        self.bar.setValue(value)


class ProjectLoadWorker(QThread):
    """Run existing project/package readers off the UI thread."""
    done=Signal(object)
    progress=Signal(object)
    def __init__(self,mode,source,destination=None,parent=None):
        super().__init__(parent);self.mode=mode;self.source=Path(source);self.destination=None if destination is None else Path(destination)
        self.current_step='检查项目文件' if mode=='project' else '检查项目包'
    def _emit(self,text,stage,completed=None,total=None):
        if self.isInterruptionRequested():raise ProjectLoadCancelled()
        self.current_step=text;self.progress.emit(dict(text=text,stage=stage,completed=completed,total=total))
    def _transfer_progress(self,stage,completed,total,detail):
        if stage=='check_archive':
            self._emit('检查项目包',1,completed,total)
        elif stage=='unpack':
            self._emit('解包',2,completed,total)
        elif stage=='inventory':
            self._emit('读取并核验基础资料、场景及结果',2 if self.mode=='project' else 3,completed,total)
    def run(self):
        try:
            from .project_transfer import import_project_to_root,inventory
            if self.mode=='project':
                self._emit('检查项目文件',1)
                if not self.source.is_file():raise ValueError('所选项目文件不存在或不是普通文件。')
                self.prepared_runs=TrialRuns(self.source)
                inventory(self.source,progress_callback=self._transfer_progress,runs=self.prepared_runs)
                path=self.source
            elif self.mode=='package':
                path=import_project_to_root(self.source,self.destination,progress_callback=self._transfer_progress)
            else:raise ValueError('不支持的项目加载方式。')
            self.done.emit(dict(ok=True,path=str(path),mode=self.mode,
                                import_directory=str(path.parent) if self.mode=='package' else None))
        except ProjectLoadCancelled:
            self.done.emit(dict(ok=False,cancelled=True,step=self.current_step,mode=self.mode))
        except Exception as exc:
            self.done.emit(dict(ok=False,error=str(exc),step=self.current_step,mode=self.mode))

class TasksPage(QWidget):
    SCENARIO_ID_ROLE = int(Qt.ItemDataRole.UserRole) + 1
    RECORD_ROLE = int(Qt.ItemDataRole.UserRole) + 2

    def __init__(self,host):
        super().__init__();self.host=host;self.rows=[];self._task_progress_values={};self._loading_choices=False;box=QVBoxLayout(self)
        box.addWidget(label('扩散计算','PageTitle'))
        box.addWidget(info('仅供内测。选择已经保存并准备好的场景；各项适用性警告仍需逐条确认。计算固定本次采用值，修改场景不改变旧结果。'))
        self.choice=QComboBox();self.choice.currentIndexChanged.connect(self.update_selection);box.addWidget(self.choice)
        self.selection=info('当前未选择计算场景。');self.selection.setProperty('visualRole','secondary');box.addWidget(self.selection)
        row=QHBoxLayout();row.addWidget(button('刷新场景',self.reload));self.start=button('开始计算',lambda:host.safe(self.run_selected));row.addWidget(self.start)
        if features.WEATHER_BATCH:
            from .weather_batch_dialog import open_weather_batch
            row.addWidget(button('多气象批算',lambda:host.safe(lambda:open_weather_batch(host))))
        row.addWidget(button('查看结果',lambda:host.safe(self.view_result)));box.addLayout(row)
        self.tasks=QListWidget();box.addWidget(self.tasks)
        progress_row=QHBoxLayout();progress_row.setContentsMargins(0,2,0,2)
        progress_title=QLabel('计算进度');progress_title.setProperty('visualRole','secondary')
        self.progress=QProgressBar();self.progress.setObjectName('CalculationProgress')
        self.progress.setTextVisible(True);self.progress.setMinimumHeight(24);self.progress.setMaximumHeight(30)
        self.progress.setRange(0,100);self.progress.setValue(0);self.progress.setFormat('尚未开始')
        progress_row.addWidget(progress_title);progress_row.addWidget(self.progress,1);box.addLayout(progress_row)
        self.details=info('尚无任务');box.addWidget(self.details)
        self.process=QPlainTextEdit();self.process.setReadOnly(True);self.process.setMinimumHeight(150)
        self.process.setMaximumBlockCount(80);self.process.setPlainText('等待用户开始计算。')
        box.addWidget(self.process)
        self.tasks.currentRowChanged.connect(self.show_task)
        self.timer=QTimer(self);self.timer.timeout.connect(self.poll_visible_idle);self.timer.start(1000)

    def poll_visible_idle(self):
        # A full list verifies immutable snapshots and payload hashes. Hidden
        # pages must not repeatedly parse large linked M3 snapshots, and local
        # tasks already publish ordered real progress through Worker signals.
        if not self.isVisible() or any(w.isRunning() for w in getattr(self.host,'trial_workers',())):return
        try:stamp=self._records_stamp()
        except OSError:return  # explicit refresh retains the normal diagnostic
        if stamp==getattr(self,'_records_seen',None):return
        self.poll()

    def _records_stamp(self):
        if not self.host.session.path:return None
        root=self.host.trial_runs().root
        stamps=[]
        for p in root.glob('*/*'):
            if p.suffix=='.tmp':continue
            try:
                stat=p.stat()
                if p.is_file():stamps.append((str(p.relative_to(root)),stat.st_mtime_ns,stat.st_size))
            except FileNotFoundError:continue # atomic writer may retire a temporary file
        return (str(self.host.session.path),tuple(sorted(stamps)))

    def accept_completed(self,task,request,state):
        """Reuse the worker's verified completion; never rescan other results."""
        self.rows=[row for row in self.rows if row[0]!=task]
        self.rows.insert(0,(task,{k:request[k] for k in ('task_id','kind','model','metadata','created_at')},state))
        self._pending_task=task
        self._display_rows()
        self._records_seen=self._records_stamp()

    def _preferences(self):
        session=getattr(self.host,'session',None)
        if session is None or getattr(session,'document',None) is None:
            return None
        try:return ViewPreferences(session)
        except (OSError,ValueError,TypeError,AttributeError):return None

    def _selected_scenario_id(self):
        return self.choice.currentData(self.SCENARIO_ID_ROLE)

    def _running(self):
        return any(state.get('status') in ('queued','running') for _,_,state in self.rows)

    def _sync_start_enabled(self):
        record=self.choice.currentData(self.RECORD_ROLE)
        self.start.setEnabled(bool(record and record.snapshot_ref and not record.issue and not self._running()))

    def _choice_tooltip(self,record):
        prepared=(record.prepared_at.astimezone().strftime('%Y-%m-%d %H:%M:%S')
                  if record.prepared_at is not None else '历史记录未保存准备时间')
        snapshot=record.snapshot_id or '尚无可用快照'
        lines=[f'当前保存版本：第{record.current_version}次',f'准备时间：{prepared}',f'快照编号：{snapshot}']
        if record.registration_order is not None:
            lines.append(f'登记序号：{record.registration_order + 1}')
        if record.issue:lines.append('状态：'+record.issue)
        return '\n'.join(lines)

    def reload(self,preferred_ref=None):
        preferred_ref=preferred_ref or getattr(self.host,'_m3_preferred_snapshot',None)
        self.host._m3_preferred_snapshot=None
        selected_id=self._selected_scenario_id()
        if preferred_ref is not None and self.host.session.document:
            try:selected_id=self.host.scenarios.api.scenario_id_for_reference(preferred_ref)
            except (OSError,ValueError,TypeError):pass
        preferences=self._preferences()
        if selected_id is None and preferences is not None:
            selected_id=preferences.m3_selected_scenario_id
        self._loading_choices=True;self.choice.blockSignals(True);self.choice.clear()
        fallback_notice=''
        try:
            records=self.host.scenarios.api.current_calculation_inputs() if self.host.session.document else ()
            bases=[f'{record.scenario_name}｜{NAMES[record.calculation_mode]}' for record in records]
            duplicates={base for base in bases if bases.count(base)>1}
            for record,base in zip(records,bases):
                text=base+(f'｜{record.scenario_id[-8:]}' if base in duplicates else '')
                self.choice.addItem(text,record.snapshot_ref)
                index=self.choice.count()-1
                self.choice.setItemData(index,record.scenario_id,self.SCENARIO_ID_ROLE)
                self.choice.setItemData(index,record,self.RECORD_ROLE)
                self.choice.setItemData(index,self._choice_tooltip(record),Qt.ItemDataRole.ToolTipRole)
            restored=next((i for i in range(self.choice.count())
                           if self.choice.itemData(i,self.SCENARIO_ID_ROLE)==selected_id),-1)
            if restored>=0:
                self.choice.setCurrentIndex(restored)
            elif self.choice.count():
                ready=next((i for i in range(self.choice.count())
                            if self.choice.itemData(i) is not None),0)
                self.choice.setCurrentIndex(ready)
                if selected_id:
                    fallback_notice='原选择场景已不存在，已选择当前最近保存且已有输入的场景。'
        except (OSError,ValueError,TypeError) as exc:
            fallback_notice='场景历史无法安全归并：'+str(exc)
        finally:
            self.choice.blockSignals(False);self._loading_choices=False
        self.update_selection()
        if fallback_notice:self.selection.setText(fallback_notice+'\n'+self.selection.text())
        self.poll()

    def update_selection(self,*_):
        record=self.choice.currentData(self.RECORD_ROLE)
        if record is None:
            self.selection.setText('当前未选择计算场景。');self._sync_start_enabled();return
        if record.issue:
            self.selection.setText(
                f'{record.scenario_name}｜{NAMES[record.calculation_mode]}｜当前第{record.current_version}次保存\n'
                f'{record.issue}'
            )
        else:
            self.selection.setText(
                f'本次计算：{record.scenario_name}　｜　实际模型：{NAMES[record.calculation_mode]}　｜　'
                f'当前第{record.current_version}次保存的最新计算输入'
            )
        self._sync_start_enabled()
        if not self._loading_choices:
            preferences=self._preferences()
            if preferences is not None:
                preferences.set_m3_selected_scenario(record.scenario_id)
                preferences.save()

    def view_result(self):
        from .latest_results import daily_rows
        record = self.choice.currentData(self.RECORD_ROLE)
        if record is None:
            raise ValueError('请先选择本次计算场景。')
        row = next((row for row in daily_rows(self.host.trial_runs())
                    if row[1].get('metadata', {}).get('scenario_id') == record.scenario_id
                    and row[1].get('metadata', {}).get('scenario_version') == record.current_version
                    and row[1].get('model') == record.calculation_mode), None)
        if row is None:
            raise ValueError('当前场景已准备计算输入，尚未生成计算结果。请点击“开始计算”，完成后再查看结果。')
        task, request, state = row
        if state.get('status') != 'succeeded':
            raise ValueError('本次计算尚未成功完成：' + str(state.get('message', '请查看计算状态。')))
        if request['model'] == TRANSIENT:
            self.host._m6_preferred_dynamic_task = task
        else:
            self.host._m6_preferred_task = task
        self.host.navigate(6)
        self.host.results_framework.reload(
            preferred_task=task if request['model'] != TRANSIENT else None,
            preferred_dynamic_task=task if request['model'] == TRANSIENT else None)

    def run_selected(self):
        if self.host.scenarios.dirty:raise ValueError('场景有未保存修改，请先保存；旧计算仍可在结果页查看。')
        scenario_id=self._selected_scenario_id();ref=self.choice.currentData()
        if scenario_id is None:raise ValueError('请先到泄漏场景设置中保存场景、检查限制并准备计算输入。')
        current=next((record for record in self.host.scenarios.api.current_calculation_inputs()
                      if record.scenario_id==scenario_id),None)
        if current is None:raise ValueError('所选场景已不存在，请刷新场景后重新选择。')
        if current.issue or current.snapshot_ref is None:raise ValueError(current.issue or '当前场景尚无可用计算输入。')
        if ref != current.snapshot_ref:
            raise ValueError('场景计算输入已更新；为防止提交旧快照，请刷新场景后再计算。')
        item=self.host.scenarios.api.load(ref)
        scenario=item.document.scenario
        if (scenario.scenario_id!=scenario_id or scenario.scenario_version!=current.current_version or
                self.choice.currentText().find(NAMES[scenario.calculation_mode])<0):
            raise ValueError('计算页显示模型与所选采用值不一致，已阻止运行；请刷新后重试。')
        if scenario.calculation_mode==DEGADIS:
            from .model_advice_panel import confirm_before_run
            latest=self.host.scenarios._latest_saved_scenarios().get(scenario_id)
            advice_doc=latest[1].document if latest is not None else item.document
            if not confirm_before_run(self,advice_doc):return
        self.start.setEnabled(False)
        try:
            runs=self.host.trial_runs();task=runs.submit_scenario(ref)
            self._pending_task=task
            self._task_progress_values[task]=1
            self._set_progress_value(1,'正在准备输入')
            self.host.start_task(runs,task)
        except Exception:
            self.start.setEnabled(True)
            raise
        # The worker's persisted real events drive the bar.  The regular poll
        # remains a recovery path after page switches or process interruption;
        # an immediate poll could overtake queued worker signals on fast runs.

    def poll(self):
        if not self.host.session.path:return
        if any(w.isRunning() for w in getattr(self.host,'trial_workers',())):return
        try:
            selected=getattr(self,'_pending_task',None)
            if selected is None and self.tasks.currentItem():selected=self.tasks.currentItem().data(Qt.ItemDataRole.UserRole)
            self.rows=self.host.trial_runs().list()
            self._display_rows(selected)
            self._records_seen=self._records_stamp()
        except (ValueError,OSError) as e:self.details.setText(str(e))

    def _display_rows(self,selected=None):
        selected=selected or getattr(self,'_pending_task',None)
        self.tasks.blockSignals(True);self.tasks.clear()
        for task,r,s in self.rows:
            name=r.get('metadata',{}).get('name') or NAMES.get(r.get('model'),'无法读取')
            compatibility=''
            if r.get('kind')=='m3' and r.get('model')==STEADY and s.get('status')=='succeeded':
                from .gas_compatibility import request_compatibility
                try:comparison=request_compatibility(self.host.session,self.host.trial_runs().request(task))
                except (OSError,ValueError):comparison=None
                if comparison and comparison.status!='compatible':compatibility=' · '+comparison.label
            self.tasks.addItem(f'{name} — {STATES[s["status"]]}{compatibility}')
            item=self.tasks.item(self.tasks.count()-1);item.setData(Qt.ItemDataRole.UserRole,task)
            if task==selected:
                self.tasks.setCurrentItem(item)
                if getattr(self,'_pending_task',None)==task:self._pending_task=None
        if self.tasks.currentRow()<0 and self.tasks.count():self.tasks.setCurrentRow(0)
        self.tasks.blockSignals(False);self.show_task(self.tasks.currentRow())
        self._sync_start_enabled()

    def show_task(self,index):
        if index<0 or index>=len(self.rows):
            self.details.setText('当前项目尚无任务。');self.process.setPlainText('等待用户开始计算。')
            self._set_progress_idle();return
        task,r,s=self.rows[index]
        current_percent=self._state_percent(s)
        active_worker=any(getattr(worker,'task',None)==task and worker.isRunning()
                          for worker in getattr(self.host,'trial_workers',()))
        if current_percent is not None and not (active_worker and s.get('status')=='running'):
            self._task_progress_values[task]=max(current_percent,self._task_progress_values.get(task,-1))
        model=NAMES.get(r.get('model'),'未知模型');name=r.get('metadata',{}).get('name') or '未命名场景'
        elapsed=self._elapsed_text(s,r)
        self.details.setText(
            f'场景：{name}　｜　模型：{model}\n'
            f'状态：{STATES[s["status"]]}　｜　已运行：{elapsed}'
        )
        stage=s.get('stage') or s.get('message') or STATES[s['status']]
        message=s.get('message','')
        lines=[
            f'当前阶段：{stage}',
            f'场景名称：{name}',
            f'计算模型：{model}',
            f'已运行时间：{elapsed}',
        ]
        history=s.get('stage_history') or []
        if history:
            lines.append('实际过程：'+' → '.join(str(item) for item in history[-8:]))
        progress=s.get('progress')
        if isinstance(progress,dict):
            if progress.get('kind')=='grid':
                lines.append(
                    f'已生成网格：{progress.get("rows")} 行 × {progress.get("columns")} 列，'
                    f'共 {progress.get("nodes")} 个节点'
                )
            elif progress.get('kind')=='diagnostic_profile':
                lines.append(f"已读取沿程剖面：{progress['stations']} 站")
                lines.append(f"首站下风距离 {progress['distance_m']:g} m，中心线摩尔分数 "
                             f"{progress['mole_fraction']:g} mol/mol，质量浓度 "
                             f"{progress['mass_concentration_kg_m3']:g} kg/m³")
            elif progress.get('kind')=='frames':
                lines.append(f'已生成时间—高度结果帧：{progress.get("frames")} 帧')
        work=s.get('work_progress')
        if isinstance(work,dict):
            completed,total=work.get('completed'),work.get('total')
            if isinstance(completed,(int,float)) and isinstance(total,(int,float)) and total>0:
                lines.append(f'当前进度依据：{completed:g}/{total:g} {work.get("unit") or "工作单元"}')
        if message and message!=stage:lines.append('说明：'+message)
        if s['status']=='running':
            lines.append('模型未提供可核验的细粒度步数时，仅显示实际阶段和运行时间。')
        self.process.setPlainText('\n'.join(lines))
        # While a local worker is alive, its persisted-and-emitted events are
        # ordered.  A timer poll may observe a later state file before earlier
        # queued UI signals; do not let that recovery poll skip visible steps.
        if not (active_worker and s.get('status')=='running'):
            self._render_progress(s)

    @staticmethod
    def _stage_text(state):
        stage=state.get('stage') or state.get('message') or STATES.get(state.get('status'),'')
        return {'正在核对结果完整性':'正在校验结果','已完成':'计算完成'}.get(stage,stage)

    def _set_progress_idle(self,text='尚未开始'):
        self.progress.setRange(0,100);self.progress.setValue(0);self.progress.setFormat(text)
        self.progress.setToolTip(text)

    def _set_progress_busy(self,text):
        self.progress.setRange(0,0);self.progress.setFormat(text);self.progress.setToolTip(text)

    def _set_progress_value(self,value,text,tooltip=None):
        percent=max(0,min(99,int(value)))
        self.progress.setRange(0,100);self.progress.setValue(percent)
        self.progress.setFormat(f'{percent}% · {text}')
        self.progress.setToolTip(tooltip or text)

    def _render_progress(self,state):
        status=state.get('status')
        stage=self._stage_text(state)
        if status=='queued':
            # Submission has succeeded and the worker is scheduled; this is the
            # first real task stage visible before execute() writes state.json.
            self._set_progress_value(1,'正在准备输入');return
        if status=='running':
            work=state.get('work_progress')
            if isinstance(work,dict):
                completed,total=work.get('completed'),work.get('total')
                percent=work.get('percent')
                if not isinstance(percent,(int,float)) and isinstance(completed,(int,float)) and isinstance(total,(int,float)) and total>0:
                    percent=completed*100/total
                if isinstance(percent,(int,float)):
                    self._set_progress_value(percent,stage,str(state.get('message') or stage));return
            self._set_progress_busy(stage or '正在计算');return
        if status=='succeeded':
            self.progress.setRange(0,100);self.progress.setValue(100);self.progress.setFormat('100% · 计算完成')
            self.progress.setToolTip('结果已保存、完整性校验并登记成功。');return
        if status=='failed':
            detail=str(state.get('message') or '未知原因')
            summary=detail if len(detail)<=64 else detail[:61]+'…'
            self._set_progress_idle('计算失败 · '+summary);self.progress.setToolTip(detail);return
        if status=='cancelled':self._set_progress_idle('计算已取消');return
        if status=='partial':
            text=stage if stage and stage!='部分结果可用' else '任务结束 · 部分结果可用（非完整成功）'
            self.progress.setRange(0,100);self.progress.setValue(100);self.progress.setFormat('100% · '+text)
            self.progress.setToolTip(str(state.get('message') or text));return
        if status=='interrupted':self._set_progress_idle('上次运行未完成');return
        if status=='unavailable':self._set_progress_idle('结果不可用');return
        self._set_progress_idle(stage or '尚未开始')

    @staticmethod
    def _state_percent(state):
        if state.get('status')=='succeeded':return 100
        if state.get('status')=='queued':return 1
        work=state.get('work_progress')
        if isinstance(work,dict) and isinstance(work.get('percent'),(int,float)):
            return max(0,min(100,int(work['percent'])))
        return None

    def live_progress(self,task,state):
        linked=False
        for i,(row_task,request,old_state) in enumerate(self.rows):
            if row_task==task:
                linked=request.get('kind')=='link'
                self.rows[i]=(task,request,state)
                self.tasks.item(i).setText((request.get('metadata',{}).get('name') or NAMES.get(request.get('model'),'计算'))+' — '+STATES[state['status']])
                if self.tasks.currentRow()==i:self.show_task(i)
                break
        current=(self.tasks.currentItem().data(Qt.ItemDataRole.UserRole)
                 if self.tasks.currentItem() else None)
        if current not in (None,task) and getattr(self,'_pending_task',None)!=task:return
        percent=self._state_percent(state)
        previous=self._task_progress_values.get(task,-1)
        if not linked and percent is not None and percent<previous:return
        if percent is not None:self._task_progress_values[task]=percent
        self._render_progress(state)

    @staticmethod
    def _elapsed_text(state, request):
        start=state.get('started_at') or request.get('created_at')
        if not start:return '未知'
        try:
            beginning=datetime.fromisoformat(start)
            end=datetime.fromisoformat(state['finished_at']) if state.get('finished_at') else datetime.now(timezone.utc)
            seconds=max(0,int((end-beginning).total_seconds()))
        except (TypeError,ValueError):return '未知'
        return f'{seconds//60:02d}:{seconds%60:02d}'

    def reset(self):
        self._records_seen=None;self._pending_task=None
        self.rows=[];self._task_progress_values.clear();self.choice.clear();self.tasks.clear();self.details.setText('当前项目尚无任务。')
        self.selection.setText('当前未选择计算场景。')
        self.process.setPlainText('等待用户开始计算。');self.start.setEnabled(False);self._set_progress_idle()

M4_LABELS={
 'source_x_m':'泄漏点 X（m）','source_y_m':'泄漏点 Y（m）','source_z_m':'泄漏点高度（m）',
 'fuel_name':'燃料名称','fuel_source':'火球物料来源','fuel_property_basis':'物性来源与质量基准',
 'ch4_mole_percent':'CH₄（mol%）','h2s_mole_percent':'H₂S（mol%）',
 'mass_flow_rate_kg_s':'质量泄漏率（kg/s）','jet_direction':'喷射方向','nozzle_diameter_m':'喷口直径（m）',
 'heat_of_combustion_kj_kg':'燃烧热（kJ/kg）','radiative_fraction':'辐射分数（0～1）','air_molar_mass_g_mol':'空气摩尔质量（g/mol）',
 'jet_temperature_k':'喷出气体温度（℃）','flame_temperature_k':'火焰温度（℃）',
 'stoichiometric_parameter':'化学计量参数','ambient_temperature_k':'环境温度（℃）','relative_humidity_percent':'相对湿度（%）',
 'jet_azimuth_deg_clockwise_from_positive_y':'喷射方位角（从北顺时针，°）','max_calculation_distance_m':'最大评价距离（m）',
 'participating_mass_kg':'参与燃烧质量（kg）','source_absolute_pressure_pa_a':'源绝对压力（Pa）',
 'vaporization_heat_kj_kg':'汽化热（kJ/kg）','liquid_cp_kj_kg_k':'液相比热（kJ/(kg·℃)）','flame_ambient_delta_t_k':'火焰与环境温差（℃）',
 'r0':'爆炸强度（1～10）','ambient_pressure_pa_a':'环境绝对压力（Pa）','direct_vs_m3':'可燃云体积（m³）'}

from .vce_center_controls import VceCenterControls

from .fire_composition import FireComposition

class FirePage(FireComposition,VceCenterControls,FireDrafts,FireControls,QWidget):
    GROUP_TITLES=(('location','泄漏位置'),('fuel','燃料与组成'),('release','泄漏与喷射参数'),('other','其他参数'))
    LOCATION_FIELDS={'source_x_m','source_y_m','source_z_m'}
    FUEL_FIELDS={'fuel_name','fuel_source','fuel_property_basis','ch4_mole_percent','h2s_mole_percent','heat_of_combustion_kj_kg'}
    RELEASE_FIELDS={'mass_flow_rate_kg_s','jet_direction','nozzle_diameter_m','jet_temperature_k',
                    'jet_azimuth_deg_clockwise_from_positive_y','max_calculation_distance_m','participating_mass_kg'}

    def __init__(self,host):
        super().__init__();self.host=host;self._scene_check_passed=False;self._jet_horizontal_azimuth='';self._drafts={};self._built_mode=None
        root=QVBoxLayout(self);root.setContentsMargins(0,0,0,0);root.setSpacing(6)
        self._form_scroll=QScrollArea();self._form_scroll.setWidgetResizable(True)
        self._form_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._form_scroll.setFrameShape(QFrame.Shape.NoFrame)
        content=QWidget();box=QVBoxLayout(content);box.setContentsMargins(0,0,0,0);box.setSpacing(10)
        self._form_scroll.setWidget(content);root.addWidget(self._form_scroll,1)
        self.progress_footer=QFrame();self.progress_footer.setObjectName('CalculationFooter')
        self.progress_layout=QVBoxLayout(self.progress_footer)
        self.progress_layout.setContentsMargins(8,5,8,5);self.progress_layout.setSpacing(4)
        root.addWidget(self.progress_footer,0)
        box.addWidget(label('火灾爆炸后果','PageTitle'));box.addWidget(info('喷射火、火球独立输入；VCE可输入可燃云体积或选择稳态结果联动。热效应发布仅支持零高源、地面点、垂直喷射火；不推断水平喷射二维场。'))
        self.region=QComboBox();self.mode=QComboBox()
        for key in ('jet_fire','fireball','vce','steady_vce'):self.mode.addItem(NAMES[key],key)
        self.name=QLineEdit();self.name.setMaximumWidth(520);self.region.setMaximumWidth(520);self.mode.setMaximumWidth(360)
        f=QFormLayout();f.setHorizontalSpacing(12);f.setVerticalSpacing(8)
        type_row=QHBoxLayout();type_row.setContentsMargins(0,0,0,0);type_row.addWidget(self.mode)
        self.inherited_type=QLabel('蒸汽云爆炸（由稳态可燃云—VCE场景继承）');type_row.addWidget(self.inherited_type)
        self.independent_button=button('独立事故输入',lambda:self.mode.setCurrentIndex(self.mode.findData('vce')))
        type_row.addWidget(self.independent_button);type_row.addStretch()
        f.addRow('事故名称',self.name);f.addRow('所属区域',self.region);f.addRow('后果类型',type_row);box.addLayout(f)
        self.form_widget=QWidget();self.form=QVBoxLayout(self.form_widget)
        self.form.setContentsMargins(0,0,0,0);self.form.setSpacing(10);box.addWidget(self.form_widget)
        self.steady=QComboBox();self.steady.setAccessibleName('继承的稳态计算结果')
        self.steady.setPlaceholderText('请选择具体稳态计算记录（不是模型类别）');box.addWidget(self.steady);self.setup_vce_advanced(box)
        self.evaluation_note=info('地面效应评价点：手工添加或选入已保存监测点；至少一个有效点。当前仅支持地面0 m评价点，监测高度不会自动改写。')
        box.addWidget(self.evaluation_note)
        self.points=QTableWidget(0,3);self.points.setHorizontalHeaderLabels(['X（m）','Y（m）','地面评价高度（m）']);self.points.setMinimumHeight(160);box.addWidget(self.points)
        row=QGridLayout();self.action_layout=row;self.add_button=button('添加评价点',lambda:self.add_point())
        self.monitor_button=button('从监测点选择',lambda:host.safe(self.choose_monitors))
        self.delete_button=button('删除选中评价点',self.delete_points)
        self.refresh_button=button('刷新资料',self.reload)
        self.save_button=button('保存场景',lambda:host.safe(self.save_linked))
        self.check_button=button('检查场景',lambda:host.safe(self.check_scene))
        self.start_button=button('开始计算',lambda:host.safe(self.run))
        self.action_controls=(self.add_button,self.monitor_button,self.delete_button,self.refresh_button,self.save_button,self.check_button,self.start_button)
        for i,b in enumerate(self.action_controls):row.addWidget(b,0,i)
        box.addLayout(row)
        self.note=info('请根据资料填写；不预置工程参数。');box.addWidget(self.note);self.mode.currentIndexChanged.connect(self.build);self.build()
        self._number=number;self.setup_linked(box,f);self.setup_center_controls()
        self.name.textChanged.connect(self._invalidate_scene_check)
        self.region.currentIndexChanged.connect(self._invalidate_scene_check)
        self.steady.currentIndexChanged.connect(self._invalidate_scene_check)
        self.steady.currentIndexChanged.connect(self.steady_selection_changed)
        self.points.itemChanged.connect(lambda _item:self._invalidate_scene_check())
        self.linked_cell_limit_edit.textChanged.connect(self._invalidate_scene_check)
        self._layout_action_buttons()

    def build(self):
        switching=not getattr(self,'_loading',False)
        if switching:
            self.stash_editor()
            if hasattr(self.host,'clear_current_error'):self.host.clear_current_error(4)
            if hasattr(self,'failure_detail'):
                self.failure_detail.clear();self.failure_detail.setVisible(False)
                self.gas_actions.hide();self._gas_comparison=None
            if hasattr(self,'note'):self.note.setText('请根据资料填写；不预置工程参数。')
            if hasattr(self,'stage') and not self._active_task:self._set_progress('尚未开始',0)
        if hasattr(self,'note'):self._invalidate_scene_check()
        while self.form.count():
            item=self.form.takeAt(0)
            if item.widget():
                # Hide synchronously: DeferredDelete may not run until the next
                # event-loop turn, otherwise old mode fields briefly overlap.
                item.widget().hide();item.widget().deleteLater()
        from modules.module4_fire_explosion import JetFireInputSnapshot,FireballInputSnapshot,VceInputSnapshot
        mode=self.mode.currentData();self.editors={};self.field_labels={};self.group_fields={key:[] for key,_ in self.GROUP_TITLES}
        self.group_layouts={};self.group_widgets={};self.cls={'jet_fire':JetFireInputSnapshot,'fireball':FireballInputSnapshot,'vce':VceInputSnapshot}.get(mode,VceInputSnapshot)
        for k,field in self.cls.model_fields.items():
            if k not in M4_LABELS:continue
            if mode=='steady_vce' and k not in ('source_x_m','source_y_m','source_z_m','r0'):continue
            if k=='jet_direction':
                edit=QComboBox();edit.addItem('请选择',None);edit.addItem('垂直','vertical');edit.addItem('水平','horizontal')
            elif k=='fuel_source':
                edit=QComboBox();edit.addItem('独立物料（不采用井站气质）','independent_material');edit.addItem('采用当前井站气质','station_gas')
            else:
                edit=QLineEdit()
                if field.default is not None and isinstance(field.default,(str,float,int)):
                    default=temperatures_to_display({k:field.default}).get(k);edit.setText(str(default))
            edit.setMinimumWidth(160)
            edit.setMaximumWidth(420 if k in ('fuel_name','fuel_property_basis','fuel_source') else 220)
            edit.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Fixed)
            self.editors[k]=edit;self.field_labels[k]=QLabel(M4_LABELS[k])
            if mode=='jet_fire' and k in ('ch4_mole_percent','h2s_mole_percent'):
                edit.setReadOnly(True)
                edit.setPlaceholderText('继承井站天然气组成')
                edit.setToolTip('采用基础数据中已保存的井站天然气组成；CT由完整组成自动计算，检查场景后可在消息中查看依据。')
            group=('location' if k in self.LOCATION_FIELDS else 'fuel' if k in self.FUEL_FIELDS
                   else 'release' if k in self.RELEASE_FIELDS else 'other')
            self.group_fields[group].append(k)
        for key,title in self.GROUP_TITLES:
            if not self.group_fields[key]:continue
            group=QGroupBox(title);layout=QGridLayout(group)
            layout.setContentsMargins(12,10,12,10);layout.setHorizontalSpacing(10);layout.setVerticalSpacing(7)
            self.group_widgets[key]=group;self.group_layouts[key]=layout;self.form.addWidget(group)
        self._layout_parameter_fields(force=True)
        self.setup_composition()
        self.fuel_summary=QLabel();self.fuel_summary.setWordWrap(True)
        self.fuel_summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.form.addWidget(self.fuel_summary)
        self.fuel_summary.setVisible(mode in ('jet_fire','fireball'))
        fields=list(self.editors.values())
        for before,after in zip(fields,fields[1:]):QWidget.setTabOrder(before,after)
        for editor in fields:
            signal=editor.currentIndexChanged if isinstance(editor,QComboBox) else editor.textChanged
            signal.connect(self._invalidate_scene_check)
        if mode=='jet_fire':
            self.editors['jet_direction'].currentIndexChanged.connect(self._sync_jet_azimuth)
            self._sync_jet_azimuth()
        # Source mode is owned by the common composition selector.
        self.steady.setVisible(mode=='steady_vce');self.points.setEnabled(True)
        if hasattr(self,'link_advanced_toggle'):
            linked=mode=='steady_vce'
            self.link_advanced_toggle.setVisible(linked)
            self.link_advanced_panel.setVisible(linked and self.link_advanced_toggle.isChecked())
            if linked:self.update_linked_grid_count()
        if hasattr(self,'save_button'):
            for control in (self.add_button,self.monitor_button,self.delete_button):control.setEnabled(True)
            self.save_button.setEnabled(True);self.check_button.setEnabled(True)
            if mode=='steady_vce':self.note.setText('采用所选稳态可燃云结果计算VCE；地面评价点使用现有VCE逐点能力计算，不改写扩散结果。')
        if hasattr(self,'points'):self.sync_evaluation_height_mode()
        if hasattr(self,'well'):self.sync_source_height_mode()
        if hasattr(self,'well'):
            self._wire_coordinate_edits()
            if not self._loading:
                self._native_extra={};self.scene_id=uuid4().hex;self.scene_revision=0;self.select_well()
        self._built_mode=mode
        if switching and hasattr(self,'scene_id'):
            if mode in self._drafts:self.restore_editor(self._drafts[mode])
            else:
                self.name.clear();self.points.setRowCount(0)
                self.restore_center()
        self.sync_center_controls()
        if switching and hasattr(self,'history') and self.host.session.document and self.host.session.path:self.refresh_history(self.host.trial_runs())
        if switching and mode=='steady_vce' and self.isVisible():QTimer.singleShot(0,self.enter_linked_scene)

    def _two_column_form(self):
        # The value is in Qt logical pixels, so high-DPI scaling retains the
        # same readable physical arrangement without introducing a h-scrollbar.
        return self.width()>=980

    def _layout_parameter_fields(self,force=False):
        columns=2 if self._two_column_form() else 1
        if not force and getattr(self,'_form_columns',None)==columns:return
        self._form_columns=columns
        for key,layout in self.group_layouts.items():
            while layout.count():layout.takeAt(0)
            for index,name in enumerate(self.group_fields[key]):
                row=index//columns;column=(index%columns)*2
                layout.addWidget(self.field_labels[name],row,column,Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
                layout.addWidget(self.editors[name],row,column+1)
            for pair in range(columns):
                layout.setColumnStretch(pair*2,0);layout.setColumnStretch(pair*2+1,1)
            group=self.group_widgets[key]
            group.setMinimumHeight(0);layout.invalidate();layout.activate()
            group.setMinimumHeight(group.sizeHint().height());group.updateGeometry()
        self.form.invalidate();self.form.activate()
        margins=self.form.contentsMargins();groups=list(self.group_widgets.values())
        required=(margins.top()+margins.bottom()+sum(group.minimumHeight() for group in groups)
                  +max(0,len(groups)-1)*self.form.spacing())
        self.form_widget.setMinimumHeight(required)
        self.form_widget.updateGeometry();self.updateGeometry()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'group_layouts'):self._layout_parameter_fields()
        self._layout_action_buttons()

    def _layout_action_buttons(self):
        if hasattr(self,'action_layout'):
            columns=7 if self.width()>=1060 else 3 if self.width()>=520 else 2
            if getattr(self,'_action_columns',None)!=columns:
                self._action_columns=columns
                while self.action_layout.count():self.action_layout.takeAt(0)
                for i,control in enumerate(self.action_controls):self.action_layout.addWidget(control,i//columns,i%columns)

    def _sync_jet_azimuth(self,*_):
        if self.mode.currentData()!='jet_fire' or 'jet_azimuth_deg_clockwise_from_positive_y' not in self.editors:return
        direction=self.editors['jet_direction'].currentData();azimuth=self.editors['jet_azimuth_deg_clockwise_from_positive_y']
        label_widget=self.field_labels['jet_azimuth_deg_clockwise_from_positive_y']
        if direction=='vertical':
            if azimuth.text().strip():self._jet_horizontal_azimuth=azimuth.text().strip()
            azimuth.blockSignals(True);azimuth.clear();azimuth.blockSignals(False)
            azimuth.setEnabled(False);azimuth.setPlaceholderText('仅水平喷射适用')
            azimuth.setToolTip('仅水平喷射适用；竖直喷射不会使用残留方位角。')
            label_widget.setText('喷射方位角（仅水平喷射适用）')
        else:
            azimuth.setEnabled(True);azimuth.setPlaceholderText('从北顺时针，°')
            azimuth.setToolTip('仅水平喷射适用；0°为北，顺时针增加。')
            label_widget.setText(M4_LABELS['jet_azimuth_deg_clockwise_from_positive_y'])
            if direction=='horizontal' and not azimuth.text().strip() and self._jet_horizontal_azimuth:
                azimuth.setText(self._jet_horizontal_azimuth)

    def _invalidate_scene_check(self,*_):
        if not getattr(self,'_loading',True):
            self.host.clear_current_error(4)
            if hasattr(self,'failure_detail') and not self._active_task:
                if self.failure_detail.text() or self.progress.value()==100:
                    self.failure_detail.clear();self.failure_detail.setVisible(False)
                    self._set_progress('输入已修改，尚未重新计算',0)
                    self.note.setText('输入已修改；下次计算将自动保存并采用当前输入。')
        if self._scene_check_passed and not self._loading:
            self._scene_check_passed=False;self.note.setText('输入已修改，请重新检查场景。')

    def check_scene(self):
        self.host.clear_current_error(4)
        try:
            reference=None;point_notice=''
            if self.mode.currentData()=='steady_vce':
                _,request=self.prepare_legacy_link()
                reference=self.show_threshold_reference(request,linked=True)
                self._publish_check_detail('vce_link_check',
                    f'原域网格 {request["metadata"]["linked_cell_count"]:,} 个单元；'
                    f'先筛选候选区域，再按本次精细积分上限 {request["metadata"]["linked_cell_limit"]:,} 执行。')
            else:
                body=self.prepare_body()
                if body['model']=='jet_fire':
                    from .jet_fuel import coefficient_basis
                    self._publish_check_detail('jet_fuel_coefficient',coefficient_basis(body['metadata']['jet_fuel_stoichiometry']))
                if body['model']=='vce':
                    reference=self.show_threshold_reference(body,linked=False)
                    from .tno_diagnostics import input_point_notice
                    point_notice=input_point_notice(body['inputs'],body['metadata']['evaluation_points']) or ''
                    if point_notice:self._publish_check_detail('vce_evaluation_points',point_notice)
        except Exception as error:
            from .gas_compatibility import GasCompatibilityError
            self._scene_check_passed=False
            if isinstance(error,GasCompatibilityError):self.show_gas_compatibility(error.comparison)
            else:self.note.setText('场景检查未通过，请查看顶部提示。')
            raise
        message='场景检查通过。'
        if reference is not None:
            level=int(self.editors['r0'].text())
            if not reference['levels'][level-1]['all_valid']:
                message='场景检查通过；当前等级无法求出部分伤害半径，等级参考见消息。'
            elif point_notice:
                message='场景检查通过；评价点适用性说明见消息。'
        self._scene_check_passed=True;self.note.setText(message);return True

    def _publish_check_detail(self,kind,text):
        document=self.host.session.document
        project='未打开项目' if document is None else document.name
        scene=self.name.text().strip() or '未命名场景'
        code={
            'vce_threshold_reference':'伤害阈值计算适用等级参考',
            'vce_evaluation_points':'评价点适用性说明',
            'vce_link_check':'可燃云联动检查详情',
        }.get(kind,'场景检查详情')
        body=f'项目：{project}\n场景：{scene}\n检查内容：\n{text}'
        self.host.publish_detail_message(4,code,body)

    def show_threshold_reference(self,body,*,linked):
        from services.vce_applicability import threshold_reference,reference_text
        source=body['inputs']['snapshot'] if linked else body['inputs']
        options=body['options'] if linked else source
        ref=threshold_reference(source['ambient_pressure_pa'] if linked else source['ambient_pressure_pa_a'],options.get('overpressure_thresholds'))
        self._publish_check_detail('vce_threshold_reference',reference_text(ref,options['r0']))
        return ref

    def reload(self):
        self.reload_linked()

    def run(self):
        return self.run_linked()

    def prepare_legacy_link(self):
        if not self.name.text().strip():raise ValueError('请填写事故名称。')
        region=self.region.currentData()
        if region is None:raise ValueError('请先在基础数据管理中保存并选择区域。')
        mode=self.mode.currentData();runs=self.host.trial_runs();values={}
        if mode!='steady_vce':raise ValueError('该入口仅用于稳态可燃云联动，请使用当前火灾场景计算入口。')
        for k,e in self.editors.items():
            if isinstance(e,QComboBox):values[k]=e.currentData()
            elif k=='fuel_name':values[k]=e.text().strip()
            else:
                field=self.cls.model_fields[k];values[k]=number(e,self.field_labels[k].text(),integer=k=='r0',optional=not field.is_required() and field.default is None)
        meta=dict(name=self.name.text().strip(),region_id=region.aggregate_id,region_version=region.version,crs=dumps(region.coordinate_system),
                  scene_id=self.scene_id,scene_revision=self.scene_revision)
        meta['equivalent_center']=self.center_metadata([values[k] for k in ('source_x_m','source_y_m','source_z_m')])
        from .fire_adapter import well_trace
        meta['well_adoption']=well_trace(self.well.currentData(),region,
            [values[k] for k in ('source_x_m','source_y_m','source_z_m')],self.host.session.document.workspace_id)
        if mode=='steady_vce':
            task=self.steady.currentData()
            if task is None:raise ValueError(getattr(self,'_steady_source_reason','请在“继承的稳态计算结果”中选择同区域已完成记录。'))
            from .vce_source import resolve_source
            r,payload=resolve_source(self.host.session,runs,region,self.well.currentData(),task)
            from .fire_adapter import point_grid
            grid,points=point_grid(self.point_rows(),region,self.host.session.document.workspace_id)
            meta['evaluation_points']=points
            options=dict(explosion_source_id=uuid4().hex,explosion_source_x_m=values['source_x_m'],explosion_source_y_m=values['source_y_m'],explosion_source_z_m=values['source_z_m'],r0=values['r0'],grid=grid.model_dump(mode='json'))
            if self._native_extra.get('overpressure_thresholds') is not None:
                options['overpressure_thresholds']=self._native_extra['overpressure_thresholds']
            if values['source_z_m']!=0:
                raise ValueError('等效爆炸中心 → 高度：当前二维地面效应模式仅支持0 m；历史值不会自动归零。')
            snapshot=r['inputs']
            from contracts.m3_input import M3InputSnapshot
            from services.mixture_flammability import mixture_trace
            meta['flammability']=mixture_trace(M3InputSnapshot.model_validate(snapshot))
            cell_count=self.linked_grid_cell_count(snapshot)
            cell_limit=self.vce_link_cell_limit()
            from services.optimized_vce_link import MAX_SCREEN_CELLS
            if cell_count>MAX_SCREEN_CELLS:
                raise ValueError(f'原域 {cell_count:,} 个单元，超过候选筛选预算 {MAX_SCREEN_CELLS:,}；请核对原域和网格设置。')
            meta['linked_cell_count']=cell_count
            meta['linked_cell_limit']=cell_limit
            meta['linked_task_id']=task
            meta['composition_source']=self.effective_composition()
            request=dict(inputs=dict(snapshot=snapshot,result=payload),options=options,metadata=meta)
            from .vce_center_state import find_integral
            integral=meta['equivalent_center'].get('integral_task') or find_integral(runs,request)
            if integral:meta['integral_task']=integral
            return runs,request

    def run_legacy_link(self):
        """Backward-compatible entry with the same safe task ordering."""
        runs,request=self.prepare_legacy_link()
        task=runs.submit('link','steady_vce',request['inputs'],request['options'],request['metadata'])
        self._active_task=task;self._active_owner=(str(self.host.session.path),self.host.session.document.workspace_id)
        self._set_running(True);self.host.start_task(runs,task)
        self.note.setText('正在计算；采用本次输入和地面评价点，可切换页面。')
        return task

class RiskPage(QWidget):
    def __init__(self,host):
        super().__init__();self.host=host;box=QVBoxLayout(self);box.setContentsMargins(16,12,16,14);box.setSpacing(8)
        box.addWidget(label('风险评价 · 内测筛查','PageTitle'))
        box.addWidget(info('使用已有后果。每次选择一个事故分支，保留未纳入的概率，不累加同一事故的模型变体。未知后果和未录人口均不补零；当前仅支持地面风险。'))
        self.result=QComboBox();self.population=QComboBox();self.fields={}

        source_group=QGroupBox('采用资料');source=QGridLayout(source_group)
        source.setContentsMargins(12,10,12,10);source.setHorizontalSpacing(10);source.setVerticalSpacing(8)
        source.addWidget(QLabel('已有后果'),0,0,Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
        source.addWidget(self.result,0,1)
        source.addWidget(QLabel('人口范围或敏感目标'),1,0,Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
        source.addWidget(self.population,1,1);source.setColumnStretch(1,1);box.addWidget(source_group)

        self.parameter_group=QGroupBox('风险参数');parameter_box=QVBoxLayout(self.parameter_group)
        parameter_box.setContentsMargins(12,10,12,10);parameter_box.setSpacing(8)
        self.compact_host=QWidget();self.compact_host.setMinimumSize(0,0);self.compact_host.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
        self.compact_grid=QGridLayout(self.compact_host)
        self.compact_grid.setContentsMargins(0,0,0,0);self.compact_grid.setHorizontalSpacing(12);self.compact_grid.setVerticalSpacing(8)
        self.compact_fields=[];self.compact_column_count=0;self._compact_item_min_width=405
        for key,title,unit in (
            ('frequency','事故年频率','1/a'),
            ('probability','本分支联合概率（0～1）',''),
            ('residual','未计入分支概率（0～1）',''),
            ('exposure','H₂S暴露时间','s'),
            ('cmin','H₂S参数适用浓度下限','mg/m³'),
            ('cmax','H₂S参数适用浓度上限','mg/m³'),
        ):
            item=QWidget();item.setProperty('riskCompactField',True);item.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
            row=QHBoxLayout(item);row.setContentsMargins(0,0,0,0);row.setSpacing(8)
            field_label=QLabel(title);field_label.setFixedWidth(180);field_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
            edit=QLineEdit();edit.setFixedWidth(150);edit.setAccessibleName(title)
            unit_label=QLabel(unit);unit_label.setFixedWidth(48);unit_label.setAlignment(Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(field_label);row.addWidget(edit);row.addWidget(unit_label);row.addStretch(1)
            self.fields[key]=edit;self.compact_fields.append(item)
        parameter_box.addWidget(self.compact_host)
        basis_row=QHBoxLayout();basis_row.setSpacing(8)
        basis_label=QLabel('频率与概率依据');basis_label.setFixedWidth(180);basis_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
        self.fields['basis']=QLineEdit();self.fields['basis'].setAccessibleName('频率与概率依据')
        basis_row.addWidget(basis_label);basis_row.addWidget(self.fields['basis'],1);basis_row.addSpacing(56)
        parameter_box.addLayout(basis_row);box.addWidget(self.parameter_group)
        self.confirm=QCheckBox('我确认上述频率、概率、暴露与人数分配仅用于本次内测，不能视为工程批准');box.addWidget(self.confirm)
        self.table=QTableWidget(0,4);self.table.setHorizontalHeaderLabels(['X（m）','Y（m）','高度（m）','分配人数']);box.addWidget(self.table,1)
        box.addWidget(info('仅本选定人口范围参与社会风险。选择范围内计算点并填写人数；合计必须与资料人数一致。未知范围仍是未知；多个范围重叠不得重复计人。'))
        row=QHBoxLayout();row.addWidget(button('刷新结果',self.reload));row.addWidget(button('均分到选中点',lambda:host.safe(self.distribute)))
        row.addWidget(button('计算风险',lambda:host.safe(self.run)));row.addStretch(1);box.addLayout(row);self.note=info('选择真实计算结果后填写。');box.addWidget(self.note)
        self.result.currentIndexChanged.connect(self.select);self.population.currentIndexChanged.connect(self.show_points);self.dataset=None
        QTimer.singleShot(0,self._reflow_compact_fields)

    def _reflow_compact_fields(self):
        available=max(1,self.compact_host.contentsRect().width())
        spacing=self.compact_grid.horizontalSpacing()
        columns=max(1,min(3,(available+spacing)//(self._compact_item_min_width+spacing)))
        if columns==self.compact_column_count:return
        for item in self.compact_fields:self.compact_grid.removeWidget(item)
        for column in range(3):self.compact_grid.setColumnStretch(column,1 if column<columns else 0)
        for index,item in enumerate(self.compact_fields):self.compact_grid.addWidget(item,index//columns,index%columns)
        rows=math.ceil(len(self.compact_fields)/columns)
        row_height=max(item.sizeHint().height() for item in self.compact_fields)
        self.compact_host.setFixedHeight(rows*row_height+max(0,rows-1)*self.compact_grid.verticalSpacing())
        self.parameter_group.setMinimumHeight(0);self.parameter_group.setMaximumHeight(16777215)
        self.parameter_group.layout().invalidate();self.parameter_group.layout().activate()
        self.parameter_group.setFixedHeight(self.parameter_group.sizeHint().height())
        self.parameter_group.updateGeometry();self.updateGeometry()
        self.compact_column_count=columns

    def resizeEvent(self,event):
        super().resizeEvent(event);QTimer.singleShot(0,self._reflow_compact_fields)

    def minimumSizeHint(self):
        hint=super().minimumSizeHint();return QSize(0,hint.height())

    def reload(self):
        self.result.clear();self.population.clear();self.table.setRowCount(0);self.dataset=None
        if not self.host.session.path:return
        for task,r,s in self.host.trial_runs().list():
            if s['status']=='succeeded' and (self.host.trial_runs().root/task/'dataset.json').exists():
                self.result.addItem(r['metadata'].get('name',NAMES[r['model']]),task)

    def select(self):
        self.dataset=None;self.population.clear();self.population.addItem('不计算社会风险（只计算个人风险）',None)
        task=self.result.currentData()
        if not task:return
        try:
            runs=self.host.trial_runs();r,_=runs.read(task);self.dataset=runs.dataset(task);meta=r['metadata']
            rid,rv=meta.get('region_id'),meta.get('region_version')
            for item in meta.get('source_records',[]):
                if item.get('source_type')=='m1_region_selection':rid,rv=item['record_id'],int(item['version'])
            if rid:
                for rec in population_sources(self.host.session,rid,rv):self.population.addItem(rec.name,rec)
            toxic=self.dataset.consequence_type=='toxic_dispersion'
            for k in ('exposure','cmin','cmax'):self.fields[k].setEnabled(False)
            self.show_points()
            if toxic:self.note.setText('H₂S分布可查看；风险计算缺少经过实际审核的暴露依据和参数适用范围，当前不开放。界面确认不能替代审核。')
        except (OSError,ValueError) as e:self.note.setText(str(e))

    def show_points(self):
        self.table.setRowCount(0);self.point_ids=[]
        if self.dataset is None:return
        rec=self.population.currentData()
        for p in self.dataset.grid.points:
            if rec is not None and not supports(rec,p):continue
            row=self.table.rowCount();self.table.insertRow(row);self.point_ids.append(p.point_id)
            for c,v in enumerate((p.global_x_m,p.global_y_m,p.evaluation_height_m)):
                item=QTableWidgetItem(f'{v:g}');item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable);self.table.setItem(row,c,item)
            self.table.setItem(row,3,QTableWidgetItem(''))
        count=getattr(rec,'maximum_people',getattr(rec,'capacity_people',None)) if rec is not None else None
        self.note.setText('所选资料人数：'+('未提供' if count is None else str(count))+'；仅显示范围内、同高度的实际计算点。')

    def distribute(self):
        rec=self.population.currentData();count=getattr(rec,'maximum_people',getattr(rec,'capacity_people',None))
        rows=sorted({i.row() for i in self.table.selectedIndexes()})
        if count is None or not rows:raise ValueError('请选择人口资料和用于分配的计算点。')
        for i in range(self.table.rowCount()):self.table.item(i,3).setText('')
        for i in rows:self.table.item(i,3).setText(repr(count/len(rows)))
        self.note.setText('已按你的选择均分；请核对该离散分配是否能代表人口范围。本次仅作筛查。')

    def run(self):
        task=self.result.currentData()
        if task is None:raise ValueError('请先选择已有后果结果。')
        names={'frequency':'事故年频率','probability':'本分支联合概率','residual':'未计入分支概率'}
        values={k:number(self.fields[k],names[k]) for k in names}
        allocations={pid:float(self.table.item(i,3).text()) for i,pid in enumerate(self.point_ids) if self.table.item(i,3).text().strip()}
        q=make_risk_request(self.host.trial_runs(),task,**values,basis=self.fields['basis'].text(),population_record=self.population.currentData(),
            allocations=allocations,exposure_s=number(self.fields['exposure'],'暴露时间',optional=True),
            concentration_min=number(self.fields['cmin'],'浓度下限',optional=True),concentration_max=number(self.fields['cmax'],'浓度上限',optional=True),confirm_test=self.confirm.isChecked())
        r,_=self.host.trial_runs().read(task);meta={**r['metadata'],'name':'风险筛查：'+r['metadata'].get('name','已有后果'),'parent_task':task}
        new=self.host.trial_runs().submit('m5','risk_v13',q.model_dump(mode='json'),metadata=meta);self.host.start_task(self.host.trial_runs(),new)

class ResultImagePane(QWidget):
    """Always scale from the original render; never enlarge a thumbnail."""
    def __init__(self):
        super().__init__(); self.source=QPixmap(); self.mode='fit'; self.zoom=1.0
        box=QVBoxLayout(self); controls=QHBoxLayout()
        controls.addWidget(button('适应窗口',self.fit)); controls.addWidget(button('原始大小',self.original))
        controls.addWidget(button('放大',lambda:self.change_zoom(1.25))); controls.addWidget(button('缩小',lambda:self.change_zoom(.8))); controls.addStretch()
        self.scale_label=QLabel(''); controls.addWidget(self.scale_label); box.addLayout(controls)
        self.label=QLabel(); self.label.setAlignment(Qt.AlignmentFlag.AlignTop|Qt.AlignmentFlag.AlignLeft)
        self.scroll=QScrollArea(); self.scroll.setWidgetResizable(False); self.scroll.setWidget(self.label); box.addWidget(self.scroll,1)
    def clear(self): self.source=QPixmap(); self.label.clear(); self.scale_label.clear()
    def set_source(self,pixmap):
        self.source=QPixmap(pixmap); self.mode='fit'; self._render()
    def fit(self): self.mode='fit'; self._render()
    def original(self): self.mode='zoom'; self.zoom=1.0; self._render()
    def change_zoom(self,factor):
        if self.source.isNull(): return
        if self.mode=='fit':
            self.zoom=min(self.scroll.viewport().width()/self.source.width(),self.scroll.viewport().height()/self.source.height())
        self.mode='zoom'; self.zoom=max(.1,min(8.,self.zoom*factor)); self._render()
    def _render(self):
        if self.source.isNull(): return
        if self.mode=='fit':
            width=max(1,self.scroll.viewport().width()-4); height=max(1,self.scroll.viewport().height()-4)
            factor=min(width/self.source.width(),height/self.source.height(),1.0)
        else: factor=self.zoom
        target=self.source.size()*factor
        pixmap=self.source if abs(factor-1.)<1e-9 else self.source.scaled(target,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
        self.label.setPixmap(pixmap); self.label.resize(pixmap.size()); self.scale_label.setText(f'{factor*100:.0f}% · 原图 {self.source.width()}×{self.source.height()}')
    def resizeEvent(self,event):
        super().resizeEvent(event)
        if self.mode=='fit': self._render()

class ResultsPage(QWidget):
    category=None
    LAYERS=(
        ('base_map','卫星/区域底图',80),('boundary','区域边界',100),('wells','井站位置',100),
        ('source','泄漏点/监测点',100),('wind','风向',100),('result','结果采样',72),
        ('contours','登记阈值等值线',100),('population','人口区域',45),('targets','敏感目标',90),
    )
    def __init__(self,host):
        super().__init__();self.host=host;self.current_task=None;box=QVBoxLayout(self)
        box.addWidget(label('结果查看与导出','PageTitle'));box.addWidget(info('只读查看实际计算结果。所有结果仅供内测；未知值保持未知，筛查结果不是工程批准。'))
        self.list=QListWidget();self.list.setMaximumHeight(110);box.addWidget(self.list);self.list.currentRowChanged.connect(self.select)
        self.views=QComboBox();self.views.currentIndexChanged.connect(self.show_view);box.addWidget(self.views)
        row=QHBoxLayout();row.addWidget(button('刷新结果',self.reload));row.addWidget(button('导出图表数据',lambda:host.safe(self.export_dialog)));box.addLayout(row)
        self.note=info('尚无结果');box.addWidget(self.note)
        self.tabs=QTabWidget();self.tabs.setMinimumHeight(500);box.addWidget(self.tabs,1)
        self.image_view=ResultImagePane();self.image=self.image_view.label;self.tabs.addTab(self.image_view,'图件')
        self.data=QTableWidget();self.tabs.addTab(self.data,'数值表')
        from matplotlib.figure import Figure
        from matplotlib.font_manager import FontProperties
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg,NavigationToolbar2QT
        font_path=Path('C:/Windows/Fonts/msyh.ttc')
        self.plot_font=FontProperties(fname=str(font_path)) if font_path.is_file() else FontProperties(family=['Microsoft YaHei','SimHei','sans-serif'])
        self.fig=Figure(figsize=(8,5),dpi=110);style_matplotlib_figure(self.fig);self.canvas=FigureCanvasQTAgg(self.fig);mapbox=QWidget();map_row=QHBoxLayout(mapbox)
        map_canvas=QWidget();ml=QVBoxLayout(map_canvas);ml.addWidget(NavigationToolbar2QT(self.canvas,self));ml.addWidget(self.canvas,1)
        self.map_cursor=info('移动、缩放并单击图面可查询最近的原始采样点。');ml.addWidget(self.map_cursor);map_row.addWidget(map_canvas,1)
        controls=QGroupBox('图层控制');cl=QVBoxLayout(controls);self.layer_controls={};self.layer_labels={}
        for key,title,opacity in self.LAYERS:
            check=QCheckBox(title);check.setChecked(True);slider=QSlider(Qt.Orientation.Horizontal);slider.setRange(10,100);slider.setValue(opacity)
            slider.setToolTip('透明度');check.toggled.connect(self._redraw_map);slider.valueChanged.connect(self._redraw_map)
            layer_row=QHBoxLayout();layer_row.addWidget(check,1);layer_row.addWidget(slider,1);cl.addLayout(layer_row)
            self.layer_controls[key]=(check,slider);self.layer_labels[key]=title
        cl.addStretch();controls.setMaximumWidth(230);map_row.addWidget(controls)
        self.canvas.mpl_connect('button_press_event',self._query_map)
        self.tabs.addTab(mapbox,'区域定位');self.rows=[]
        self._map_state=None
    def reset(self):
        self.current_task=None;self.rows=[];self.list.clear();self.views.clear();self.image_view.clear();self.data.clear();self._map_state=None;self.fig.clear();style_matplotlib_figure(self.fig);self.canvas.draw_idle();self.note.setText('当前项目尚无结果。');self.map_cursor.setText('移动、缩放并单击图面可查询最近的原始采样点。')

    def on_visual_theme_changed(self, _theme):
        self._redraw_map()
    def reload(self):
        self.reset()
        if not self.host.session.path:return
        from .latest_results import daily_rows
        self.rows=daily_rows(self.host.trial_runs())
        if self.category is not None:self.rows=[row for row in self.rows if row[1].get('kind') in self.category]
        for task,r,s in self.rows:self.list.addItem(f'{r.get("metadata",{}).get("name",NAMES.get(r.get("model"),"无法读取"))} — {STATES[s["status"]]}')
        if self.list.count():self.list.setCurrentRow(0)
    def select(self,index):
        self.views.clear();self.image_view.clear();self.data.setRowCount(0);self.current_task=None;self._map_state=None;self.fig.clear();self.canvas.draw_idle()
        if not 0<=index<len(self.rows):return
        task,r,s=self.rows[index]
        try:
            r,s=self.host.trial_runs().read(task);self.note.setText(s['message'])
            if s['status']!='succeeded':return
            self.current_task=task
            for v in self.host.trial_runs().views(task):
                details=('' if v.time_s is None else f' · {v.time_s:g} s')+('' if v.height_m is None else f' · 高度{v.height_m:g} m')
                self.views.addItem(v.title+details,v)
            if not self.views.count():self.note.setText('计算已完成；本类型只提供原始诊断结果，尚无可靠图件。可导出原始数据。')
        except (OSError,ValueError) as e:self.note.setText(str(e))
    def show_view(self):
        v=self.views.currentData()
        if v is None or self.current_task is None:return
        try:
            runs=self.host.trial_runs();r,s=runs.read(self.current_task)
            if s['status']!='succeeded':raise ValueError(s['message'])
            from modules.module6_visualization import render_view
            from modules.module6_visualization.display_analysis import display_diagnostics
            # Frozen renderer is write-once. Browse via a private ephemeral preview,
            # never overwrite cached/native output or require a writable result folder.
            with tempfile.TemporaryDirectory(prefix='risk-view-') as preview:
                p=Path(preview)/'view.png';render_view(v,p,pixel_scale=2,presentation='screen')
                pixmap=QPixmap(str(p))
            self.image_view.set_source(pixmap)
            diagnostics=display_diagnostics(v)
            details=tuple(dict.fromkeys((*v.reasons,*diagnostics['notes'])))
            self.note.setText(f'{v.title} · {v.unit} · '+{'available':'可查看','partial':'有使用限制','unavailable':'不可展示'}[v.capability]+'\n'+'；'.join(details))
            if v.samples:headers=['X（m）','Y（m）','高度（m）',v.unit,'状态'];data=[(p.x_m,p.y_m,p.z_m,p.value,p.status) for p in v.samples]
            elif v.series:headers=['时刻（s）',v.unit,'状态'];data=[(p.time_s,p.value,p.status) for p in v.series]
            elif v.fn_points:headers=['人数N','频率（1/a）'];data=list(v.fn_points)
            else:headers=['指标','数值','单位','说明'];data=[(p.label,p.value,p.unit,p.meaning) for p in v.table]
            self.data.setColumnCount(len(headers));self.data.setHorizontalHeaderLabels(headers);self.data.setRowCount(len(data))
            for i,row in enumerate(data):
                for j,val in enumerate(row):
                    item=QTableWidgetItem('未知' if val is None else str(val));item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable);self.data.setItem(i,j,item)
            try:self.map_view(r,v)
            except (OSError,ValueError) as map_error:
                self._map_state=None;self._redraw_map()
                self.map_cursor.setText('空间叠加不可用：'+str(map_error)+' 原始结果图件仍可查看。')
                self.note.setText(self.note.text()+'\n空间叠加不可用：'+str(map_error))
        except (OSError,ValueError) as e:
            self.image_view.clear();self.note.setText('结果不能查看：'+('请检查文件是否可读，原计算数据不会被覆盖。' if isinstance(e,OSError) else str(e)))
    @staticmethod
    def _region_identity(request):
        rid,rv=request.get('metadata',{}).get('region_id'),request.get('metadata',{}).get('region_version')
        for source in request.get('metadata',{}).get('source_records',[]):
            if source.get('source_type')=='m1_region_selection':rid,rv=source.get('record_id'),int(source.get('version'))
        return rid,rv
    def _m1_spatial_context(self,request):
        rid,rv=self._region_identity(request)
        result=dict(region_crs=None,wells=(),populations=(),targets=())
        if not rid or not rv or not self.host.session.document or not self.host.session.document.m1_database:return result
        from modules.module1_basic_data.region_repository import RegionRepository
        from modules.module1_basic_data.contracts import WellRecord
        repo=RegionRepository(self.host.session.document.m1_database,readonly=True)
        try:aggregate=repo.aggregate(self.host.session.document.workspace_id,rid,rv)
        finally:repo.close()
        coordinate=next(item.payload() for item in aggregate.members if item.ref.kind=='coordinate_system')
        wells=tuple(WellRecord.model_validate(item.payload()) for item in aggregate.members if item.ref.kind=='well_record')
        from .m1_population import PopulationTargetManager
        manager=PopulationTargetManager(self.host.session)
        return dict(region_crs=coordinate,wells=wells,populations=manager.list_population(rid,rv),targets=manager.list_targets(rid,rv))
    def map_view(self,r,v):
        from matplotlib.image import imread
        from .m6_spatial import frame_from_binding,wind_vector,result_layer
        binding=r.get('metadata',{}).get('map_binding');image=None;frame=None;context=self._m1_spatial_context(r)
        if binding:
            from .project_paths import historical_map_path
            image=historical_map_path(self.host.session, r)
            if sha(image.read_bytes())!=binding['sha256']:raise ValueError('原计算底图已改变，不能对齐显示。')
            if 'pixel_width' not in binding or 'pixel_height' not in binding:
                raster=imread(image);binding={**binding,'pixel_width':int(raster.shape[1]),'pixel_height':int(raster.shape[0])}
            frame=frame_from_binding(binding,view_crs=v.trace.crs_definition,region_crs=context['region_crs'])
        self._map_state=dict(request=r,view=v,binding=binding,image=image,frame=frame,context=context,wind=wind_vector(r.get('inputs')),result_layer=result_layer(v.display_id,v.metric))
        available={
            'base_map':image is not None,'boundary':frame is not None,'wells':bool(context['wells']),
            'source':bool(v.markers or v.receptor_xyz_m or v.m4_distance_reference),'wind':self._map_state['wind'] is not None,
            'result':bool(v.samples),'contours':bool(v.samples and v.thresholds),
            'population':bool(context['populations']),'targets':bool(context['targets']),
        }
        self.layer_controls['result'][0].setText(self._map_state['result_layer'][0])
        for key,(check,slider) in self.layer_controls.items():check.setEnabled(available[key]);slider.setEnabled(available[key])
        self._redraw_map()
    def _enabled(self,key):
        check,slider=self.layer_controls[key]
        return check.isEnabled() and check.isChecked(),slider.value()/100
    def _geometry(self,ax,record,color,alpha,label):
        from matplotlib.patches import Circle,Polygon
        geometry=record.geometry;points=[(p.x_m,p.y_m) for p in geometry.points]
        if geometry.shape=='circle':patch=Circle(points[0],geometry.radius_m,facecolor=color,edgecolor=color,alpha=alpha,label=label,zorder=5)
        elif geometry.shape=='point':
            ax.scatter([points[0][0]],[points[0][1]],marker='D',s=48,color=color,alpha=alpha,label=label,zorder=6);return
        else:patch=Polygon(points,closed=True,facecolor=color,edgecolor=color,alpha=alpha,label=label,zorder=5)
        ax.add_patch(patch)
    def _redraw_map(self,*_):
        self.fig.clear();ax=self.fig.add_subplot(111);state=self._map_state;font=self.plot_font
        if not state:
            ax.text(.5,.5,'尚未选择可展示结果',ha='center',transform=ax.transAxes,fontproperties=font);style_matplotlib_figure(self.fig);self.canvas.draw_idle();return
        v=state['view'];frame=state['frame'];context=state['context'];drawn=False
        enabled,alpha=self._enabled('base_map')
        if enabled:
            from matplotlib.image import imread
            ax.imshow(imread(state['image']),extent=state['frame'].extent,origin='upper',alpha=alpha,zorder=0);drawn=True
        enabled,alpha=self._enabled('boundary')
        if enabled:
            from matplotlib.patches import Rectangle
            ax.add_patch(Rectangle((frame.xmin,frame.ymin),frame.xmax-frame.xmin,frame.ymax-frame.ymin,fill=False,edgecolor='#18a999',linewidth=1.8,alpha=alpha,label='区域边界',zorder=9));drawn=True
        enabled,alpha=self._enabled('population')
        if enabled:
            for i,item in enumerate(context['populations']):self._geometry(ax,item,'#f4a261',alpha,item.name if i==0 else '_nolegend_')
            drawn=True
        enabled,alpha=self._enabled('targets')
        if enabled:
            for i,item in enumerate(context['targets']):self._geometry(ax,item,'#9b5de5',alpha,item.name if i==0 else '_nolegend_')
            drawn=True
        enabled,alpha=self._enabled('wells')
        if enabled:
            wells=context['wells'];ax.scatter([p.x_m for p in wells],[p.y_m for p in wells],marker='o',s=46,facecolor='#1d3557',edgecolor='white',alpha=alpha,label='井站',zorder=6)
            for item in wells:ax.annotate(item.well_name,(item.x_m,item.y_m),xytext=(5,5),textcoords='offset points',fontproperties=font,fontsize=8)
            drawn=True
        enabled,alpha=self._enabled('source')
        if enabled:
            points=[(p.x_m,p.y_m,p.label) for p in v.markers]
            if v.receptor_xyz_m:points.append((v.receptor_xyz_m[0],v.receptor_xyz_m[1],v.receptor_id or '监测点'))
            if v.m4_distance_reference and not points:points.append((*v.m4_distance_reference.source_xyz_m[:2],'事故源'))
            if points:
                ax.scatter([p[0] for p in points],[p[1] for p in points],marker='*',s=120,color='#d62828',edgecolor='white',alpha=alpha,label='泄漏点/监测点',zorder=7)
                for x,y,name in points:ax.annotate(name,(x,y),xytext=(6,-12),textcoords='offset points',fontproperties=font,fontsize=8)
                drawn=True
        enabled,alpha=self._enabled('wind')
        if enabled:
            x,y,speed=state['wind'];extent=frame.extent if frame else (min(p.x_m for p in v.samples),max(p.x_m for p in v.samples),min(p.y_m for p in v.samples),max(p.y_m for p in v.samples))
            width=max(extent[1]-extent[0],extent[3]-extent[2]);length=.13*width;scale=length/speed;ox=extent[0]+.09*(extent[1]-extent[0]);oy=extent[2]+.10*(extent[3]-extent[2])
            ax.arrow(ox,oy,x*scale,y*scale,width=max(width*.002,0.1),head_width=max(width*.025,1),color='#0077b6',alpha=alpha,length_includes_head=True,label=f'风矢量 {speed:g} m/s',zorder=8);drawn=True
        enabled,alpha=self._enabled('result')
        if enabled:
            from modules.module6_visualization.presentation import plane_grid
            import numpy as np
            known=[p for p in v.samples if p.value is not None];unknown=[p for p in v.samples if p.value is None];artist=None
            grid=plane_grid(v);cmap=state['result_layer'][1]
            if grid is not None and len(grid[0])>1 and len(grid[1])>1:
                xs,ys,values=grid;artist=ax.pcolormesh(xs,ys,np.ma.masked_invalid(values),shading='nearest',cmap=cmap,alpha=alpha,zorder=2)
            elif known:artist=ax.scatter([p.x_m for p in known],[p.y_m for p in known],c=[p.value for p in known],s=24,cmap=cmap,alpha=alpha,label=state['result_layer'][0],zorder=3)
            if artist is not None:
                colorbar=self.fig.colorbar(artist,ax=ax,pad=.02);colorbar.set_label(v.unit,fontproperties=font)
            if unknown:ax.scatter([p.x_m for p in unknown],[p.y_m for p in unknown],marker='x',color='gray',s=18,alpha=alpha,label='未知值',zorder=4)
            drawn=drawn or bool(v.samples)
        enabled,alpha=self._enabled('contours')
        if enabled:
            from modules.module6_visualization.presentation import contour_segments
            colors=('#fee440','#00f5d4','#f15bb5','#4361ee')
            for i,threshold in enumerate(v.thresholds):
                for j,segment in enumerate(contour_segments(v,threshold.value)):
                    ax.plot([segment[0][0],segment[1][0]],[segment[0][1],segment[1][1]],color=colors[i%len(colors)],linewidth=1.6,alpha=alpha,label=(threshold.label+'（登记阈值）') if j==0 else '_nolegend_',zorder=4)
            drawn=True
        if not drawn:ax.text(.5,.5,'当前结果没有可可靠叠加的空间数据',ha='center',transform=ax.transAxes,fontproperties=font)
        if frame:ax.set_xlim(frame.xmin,frame.xmax);ax.set_ylim(frame.ymin,frame.ymax)
        ax.set_aspect('equal',adjustable='box');plot_title=(v.title+' · 局部工程坐标叠加').replace('H₂S',r'H$_2$S')
        ax.set_title(plot_title,fontproperties=font,fontsize=14)
        ax.set_xlabel('局部 X（m，向东）',fontproperties=font);ax.set_ylabel('局部 Y（m，向北）',fontproperties=font)
        for item in (*ax.get_xticklabels(),*ax.get_yticklabels()):item.set_fontproperties(font)
        handles,labels=ax.get_legend_handles_labels()
        if handles:
            unique=dict(zip(labels,handles));legend=ax.legend(unique.values(),unique.keys(),prop=font,loc='best',fontsize=8)
            for item in legend.get_texts():item.set_fontproperties(font)
        style_matplotlib_figure(self.fig);self.fig.tight_layout();self.canvas.draw_idle()
    def _query_map(self,event):
        if not self._map_state or event.inaxes is None or event.xdata is None or event.ydata is None:return
        from .m6_spatial import nearest_sample
        nearest=nearest_sample(self._map_state['view'].samples,event.xdata,event.ydata)
        if nearest is None:self.map_cursor.setText(f'局部坐标：X={event.xdata:.3f} m，Y={event.ydata:.3f} m；当前图件无平面采样点。');return
        point,distance=nearest;value='未知' if point.value is None else f'{point.value:.8g} {self._map_state["view"].unit}'
        self.map_cursor.setText(f'查询坐标 X={event.xdata:.3f} m，Y={event.ydata:.3f} m；最近原始点 {point.point_id}：X={point.x_m:.3f} m，Y={point.y_m:.3f} m，值={value}，状态={point.status}，平面距离={distance:.3f} m。')
    def export_to(self,destination):
        if not self.current_task:raise ValueError('请先选择完整计算结果。')
        runs=self.host.trial_runs();r,s=runs.read(self.current_task)
        if s['status']!='succeeded':raise ValueError(s['message'])
        destination=Path(destination);destination.mkdir(parents=True,exist_ok=False)
        for name in s['files']:
            src=runs.root/self.current_task/name;target=destination/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,target)
            if sha(target.read_bytes())!=s['files'][name]:raise ValueError('导出回读失败。')
        from modules.module6_visualization import export_view
        for i,v in enumerate(runs.views(self.current_task)):export_view(v,destination/f'图表{i+1}',render_scale=2)
        return destination
    def export_dialog(self):
        folder=QFileDialog.getExistingDirectory(self,'选择导出位置')
        if folder:
            self.export_to(Path(folder)/('内测结果_'+uuid4().hex[:8]));self.note.setText('图表及原始数据已导出；仅供内测。')

class TrialMainWindow(M1AggregateMainWindow):
    def __init__(self):
        font_id=QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
        families=QFontDatabase.applicationFontFamilies(font_id) if font_id>=0 else []
        if QApplication.instance() is not None:QApplication.instance().setFont(QFont(families[0] if families else 'Microsoft YaHei',10))
        self.trial_ready=False;self.trial_workers=[];self._project_load_worker=None;self._project_load_outcome=None;self._project_load_previous=None
        self._last_import_directory=None
        self._m3_preferred_snapshot=None;self._m6_preferred_task=None;self._m6_preferred_dynamic_task=None
        self._module_reload_stamps={};self._trial_runs_cache=None;self._trial_runs_cache_key=None
        super().__init__()
        self.setWindowTitle(SYSTEM_NAME+' — '+VERSION)
        old=self.scenario_scroll.takeWidget();self.scenarios=TrialScenarioPage(self);self.scenario_scroll.setWidget(self.scenarios);old.deleteLater()
        from .risk_page import RiskEvaluationPage
        self.trial_tasks=TasksPage(self);self.fire_page=FirePage(self);self.risk_page=RiskEvaluationPage(self);self.trial_results=ResultsPage(self)
        from .m6_framework import ResultsFramework
        self.results_framework=ResultsFramework(self,self.trial_results)
        self._legacy_pages=[]
        for index,page in ((3,self.trial_tasks),(4,self.fire_page),(5,self.risk_page),(6,self.results_framework)):
            old=self.stack.widget(index);self.stack.removeWidget(old);old.hide()
            self._legacy_pages.append(old)
            if index in (4,5,6):self.stack.insertWidget(index,page)
            else:
                scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setWidget(page);self.stack.insertWidget(index,scroll)
        self.trial_ready=True;self._simplify_workbench();apply_common_visuals(self);self.refresh()
    def _simplify_workbench(self):
        self._active_notices={};self._notice_cursor=0
        message_layout=self.message.parentWidget().layout()
        self.dismiss_message=button('关闭提示',self.dismiss_current_error)
        position=message_layout.indexOf(self.message);message_layout.removeWidget(self.message)
        notice_row=QHBoxLayout();notice_row.addWidget(self.message,1)
        self.dismiss_message.setMaximumWidth(100)
        notice_row.addWidget(self.dismiss_message,0,Qt.AlignmentFlag.AlignTop)
        message_layout.insertLayout(position,notice_row)
        self.dismiss_message.hide()
        self.new_button.setText('新建项目');self.open_button.setText('打开项目');self.save_button.setText('保存项目')
        self.db_edit.hide();self.asset_edit.hide();self.path_label.hide();self.refs_label.hide();self.result_summary.hide()
        page=self.stack.widget(0)
        for w in page.findChildren(QLabel):
            if w is self.name_edit:continue
            if any(t in w.text() for t in ('数据库','引用','索引','工作区保存','发布','资产根目录')):w.hide()
            if w.text()=='工作区名称':w.setText('项目名称')
        for w in page.findChildren(QPushButton):
            if w.text()=='选择…':w.hide()
        self.findChild(QLabel,'SidebarFootnote').setText('整套联动内测 V0.5.94\n工程操作测试版')
        transfer_row=QHBoxLayout()
        self.export_package_button=button('导出完整项目包',self.export_project_package)
        self.import_package_button=button('导入项目包',self.import_project_package)
        self.recover_project_button=button('定位原项目配套目录',self.recover_project_folder)
        transfer_row.addWidget(self.export_package_button)
        transfer_row.addWidget(self.import_package_button)
        transfer_row.addWidget(self.recover_project_button)
        transfer_row.addStretch()
        page.widget().layout().insertLayout(2,transfer_row)
        import_row=QHBoxLayout();import_row.setContentsMargins(0,0,0,0);import_row.setSpacing(8)
        self.import_location_label=QLabel();self.import_location_label.setObjectName('ImportLocationLabel')
        self.import_location_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.change_import_location_button=button('更改位置',self.change_import_location)
        self.open_import_location_button=button('打开所在文件夹',self.open_import_location)
        import_row.addWidget(self.import_location_label,1)
        import_row.addWidget(self.change_import_location_button)
        import_row.addWidget(self.open_import_location_button)
        page.widget().layout().insertLayout(3,import_row)
        self._refresh_import_location()
        self.project_load_panel=QFrame();self.project_load_panel.setObjectName('ProjectLoadPanel')
        load_row=QHBoxLayout(self.project_load_panel);load_row.setContentsMargins(0,2,0,2)
        load_row.setSpacing(8)
        self.project_load_step=QLabel('尚未加载项目');self.project_load_step.setWordWrap(True)
        self.project_load_step.setMinimumWidth(0)
        self.project_load_progress=QProgressBar();self.project_load_progress.setRange(0,4)
        self.project_load_progress.setMinimumWidth(160)
        self.project_load_progress.setMinimumHeight(self.project_load_progress.fontMetrics().height()+12)
        self.project_load_progress.setValue(0);self.project_load_progress.setTextVisible(True);self.project_load_progress.setFormat('尚未开始')
        self.cancel_load_button=button('取消加载',self.cancel_project_load)
        load_row.addWidget(self.project_load_step,1);load_row.addWidget(self.project_load_progress,2);load_row.addWidget(self.cancel_load_button)
        # Locate the existing name card, not a brittle numeric button-row index.
        workbench_layout=page.widget().layout();name_card=self.name_edit
        while workbench_layout.indexOf(name_card)<0:name_card=name_card.parentWidget()
        self.project_load_panel.hide();workbench_layout.insertWidget(workbench_layout.indexOf(name_card)+1,self.project_load_panel)
        self._project_load_stage=0;self._project_load_cancel_requested=False
        sidebar = self.findChild(QFrame, 'Sidebar')
        sidebar_scroll = self.findChild(QScrollArea, 'SidebarScroll')
        if sidebar is not None: sidebar.setFixedWidth(220)
        if sidebar_scroll is not None: sidebar_scroll.setFixedWidth(220)
        self.date.hide()
        for widget in (self.title, self.project, self.version, self.save_badge):
            widget.setWordWrap(False)
            widget.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self.app_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.version.setText('内测')
        self.version.setMaximumWidth(52)
        self.version.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_bar = self.title.parentWidget()
        if isinstance(title_bar, QFrame):
            self.compact_header = title_bar
            title_bar.setMinimumHeight(0)
            title_bar.setMaximumHeight(16777215)
            title_bar.layout().setContentsMargins(16, 5, 16, 5)
            title_bar.layout().setSpacing(2)
            title_bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
            meta_layout = title_bar.layout().itemAt(1).layout()
            self.theme_switch = QComboBox(title_bar)
            self.theme_switch.setObjectName('ThemeSwitch')
            self.theme_switch.setAccessibleName('界面主题')
            self.theme_switch.setToolTip('切换浅色或深色界面；只保存用户显示偏好。')
            for text, value in THEMES:
                self.theme_switch.addItem(text, value)
            wanted_theme = read_theme_preference()
            wanted_index = self.theme_switch.findData(wanted_theme)
            self.theme_switch.setCurrentIndex(max(0, wanted_index))
            meta_layout.insertWidget(max(0, meta_layout.count()-1), self.theme_switch)
            self.theme_switch.currentIndexChanged.connect(self._theme_selected)
        self.project.setMinimumWidth(0)
        self.project.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.limit.hide()
        self.message.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
        self.message.setWordWrap(True)
        self.message.setMaximumHeight(16777215)
        host_layout = self.stack.parentWidget().layout()
        host_layout.removeWidget(self.messages_button)
        outer = self.centralWidget().layout()
        outer.removeWidget(self.status)
        bottom = QFrame()
        bottom.setObjectName('StatusBar')
        bottom_row = QHBoxLayout(bottom)
        bottom_row.setContentsMargins(12, 3, 12, 3)
        bottom_row.addWidget(self.status, 1)
        self.project_info_button = button('项目信息', self.show_project_info)
        self.project_info_button.setMaximumWidth(90)
        self.messages_button.setText('消息（0）')
        self.messages_button.setMaximumWidth(100)
        bottom_row.addWidget(self.project_info_button)
        bottom_row.addWidget(self.messages_button)
        outer.addWidget(bottom)
        self._refresh_compact_header()

    def _theme_selected(self, _index):
        theme = self.theme_switch.currentData() or 'light'
        apply_application_theme(theme)
        write_theme_preference(theme)
        notify_theme_widgets(self, theme)
        self._refresh_compact_header()

    def _refresh_compact_header(self):
        header = getattr(self, 'compact_header', None)
        if header is None:
            return
        document = self.session.document
        full_project = '当前项目：' + ('未打开' if document is None else document.name)
        full_status = self.save_badge.text()
        # Derive state from the models, never from translated display text:
        # “无未保存修改” also contains “未保存”.
        base_data = getattr(self, 'm1_data', None)
        pending = bool(
            self.session.dirty or getattr(self, 'form_dirty', False)
            or getattr(self, 'reference_dirty', False)
            or getattr(getattr(self, 'scenarios', None), 'dirty', False)
            or (base_data is not None and base_data.unsaved_summary())
        )
        if self.session.state == 'save_failed':
            compact_status = '保存失败'
        elif document is None:
            compact_status = '未打开'
        elif self.session.readonly:
            compact_status = '只读'
        elif pending:
            compact_status = '有未保存修改'
        else:
            compact_status = '已保存'
        self.save_badge.setText(compact_status)
        self.save_badge.setToolTip(full_status)

        layout = header.layout()
        margins = layout.contentsMargins()
        measured = {}
        theme_switch = getattr(self, 'theme_switch', None)
        measured_widgets = tuple(widget for widget in (
            self.app_icon, self.title, self.project, self.version, theme_switch, self.save_badge
        ) if widget is not None)
        for widget in measured_widgets:
            measured[widget] = max(widget.sizeHint().height(), QFontMetrics(widget.font()).lineSpacing())
            widget.setMinimumHeight(measured[widget])
        title_height = max(measured[self.app_icon], measured[self.title])
        meta_height = max(measured[widget] for widget in measured_widgets if widget not in (self.app_icon,self.title))
        required_height = margins.top() + title_height + layout.spacing() + meta_height + margins.bottom() + 2
        header.setMinimumHeight(required_height)

        available = max(160, header.contentsRect().width() - margins.left() - margins.right())
        reserved = self.version.sizeHint().width() + self.save_badge.sizeHint().width() + 36
        if theme_switch is not None:
            reserved += theme_switch.sizeHint().width() + 8
        project_width = max(120, available - reserved)
        self.project.setText(QFontMetrics(self.project.font()).elidedText(
            full_project, Qt.TextElideMode.ElideRight, project_width
        ))
        self.project.setToolTip(full_project)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, 'trial_ready', False):
            self._refresh_compact_header()

    def show_project_info(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('项目信息 / 关于软件')
        dialog.resize(520, 260)
        box = QVBoxLayout(dialog)
        document = self.session.document
        box.addWidget(label(SYSTEM_NAME, 'PageTitle'))
        box.addWidget(label(
            f"当前项目：{document.name if document else '未打开'}\n"
            f"版本：{VERSION}\n"
            "用途：内部测试与工程筛查；历史计算输入和结果独立保留。\n"
            f"项目文件：{self.session.path if self.session.path else '尚未保存'}"
        ))
        close = button('关闭', dialog.accept)
        box.addStretch(1); box.addWidget(close)
        dialog.exec()
    def safe(self,fn):
        try:return fn()
        except Exception as e:
            self.report(e);return None
    def clear_current_error(self,page=None):
        if not hasattr(self,'_active_notices'):return
        self._active_notices.pop(self.current_page if page is None else page,None)
        # Historical messages have already been presented; do not resurrect them.
        self._notice_cursor=len(self.session.messages)
        self.message.hide()
        if hasattr(self,'dismiss_message'):self.dismiss_message.hide()
    def publish_detail_message(self,page,code,text):
        """Upsert user-requested detail without opening the message dialog."""
        workspace_id=None if self.session.document is None else self.session.document.workspace_id
        item=Message(workspace_id,page,code,text)
        for index in range(len(self.session.messages)-1,-1,-1):
            old=self.session.messages[index]
            if (old.workspace_id,old.page,old.code)==(workspace_id,page,code):
                if old.text==text:return False
                self.session.messages[index]=item
                self.messages_button.setText(f'消息（{len(self.session.messages)}）')
                return True
        self.session.messages.append(item)
        self.messages_button.setText(f'消息（{len(self.session.messages)}）')
        return True
    def dismiss_current_error(self):
        self.clear_current_error()
        if self.current_page==4:
            self.fire_page.note.setText('提示已关闭；输入有效性仍需通过检查。')
        self.refresh()
    def report(self,error):
        import logging
        logging.getLogger(__name__).error('Internal trial operation failed',exc_info=error)
        from .gas_compatibility import GasCompatibilityError
        if isinstance(error,GasCompatibilityError) and self.current_page==4:
            self.clear_current_error(4);self.fire_page.show_gas_compatibility(error.comparison)
            self.publish_detail_message(4,'gas_compatibility',str(error));return
        if self.current_page==4 and self.fire_page.failure_detail.text() and not self.fire_page.failure_detail.isHidden():
            self.clear_current_error(4);self.publish_detail_message(4,'m4_validation',str(error));return
        from pydantic import ValidationError
        if isinstance(error,ValidationError):
            text='；'.join(M4_LABELS.get(str(e['loc'][-1]),'参数')+'：'+e['msg'] for e in error.errors())
        elif isinstance(error,OSError):text='文件无法读写，请检查保存位置或原资料是否存在。没有完成的操作不会显示为成功。'
        else:text=str(error)
        for token in ('JSON','schema','snapshot','Manifest','claim','execution_options'):text=text.replace(token,'资料')
        message='操作未完成：'+text
        self._active_notices[self.current_page]=message
        previous=self.session.messages[-1] if self.session.messages else None
        if previous is None or (previous.page,previous.code,previous.text)!=(self.current_page,'trial_error',message):
            self.session.notify(self.current_page,'trial_error',message)
        self.refresh()
    def trial_runs(self):
        if not self.session.path:raise ValueError('请先在项目工作台保存当前项目。')
        owner=self.session.document.workspace_id if self.session.document else None
        key=(str(self.session.path.resolve()),owner)
        if self._trial_runs_cache is None or self._trial_runs_cache_key!=key:
            self._trial_runs_cache=TrialRuns(self.session.path);self._trial_runs_cache_key=key
        return self._trial_runs_cache
    @staticmethod
    def _path_stamp(path):
        path=Path(path)
        try:
            if not path.exists():return (str(path),'missing')
            if path.is_file():
                stat=path.stat();return (str(path),1,stat.st_size,stat.st_mtime_ns)
            count=0;size=0;latest=path.stat().st_mtime_ns
            for child in path.rglob('*'):
                if not child.is_file():continue
                stat=child.stat();count+=1;size+=stat.st_size;latest=max(latest,stat.st_mtime_ns)
            return (str(path),count,size,latest)
        except OSError as error:
            return (str(path),'unreadable',getattr(error,'winerror',None),str(error))
    def _module_stamp(self,index):
        if not self.session.path or not self.session.document:return None
        base=self.session.path.parent;doc=self.session.document
        def local(value):
            if not value:return None
            path=Path(value);return path if path.is_absolute() else base/path
        paths=[self.session.path]
        database=local(doc.m1_database);assets=local(doc.asset_root)
        scenarios=base/(self.session.path.stem+'.scenarios')
        runs=base/(self.session.path.stem+'.internal_runs')
        if index in (1,2,3,4,5,6):
            paths.extend(path for path in (database,assets) if path is not None)
            if database is not None:paths.append(Path(str(database)+'-wal'))
        if index in (2,3):paths.append(scenarios)
        if index in (3,4,5,6):paths.append(runs)
        return tuple(self._path_stamp(path) for path in paths)
    def _reload_needed(self,index,*,force=False):
        stamp=self._module_stamp(index)
        return force or self._module_reload_stamps.get(index)!=stamp
    def _reload_module(self,index,action,*,force=False):
        if not self._reload_needed(index,force=force):return False
        action()
        self._module_reload_stamps[index]=self._module_stamp(index)
        return True
    def open_calculation_for(self,ref):
        item=self.scenarios.api.load(ref)
        if item.kind!='snapshot':raise ValueError('所选记录不是已准备的计算输入。')
        self._m3_preferred_snapshot=ref
        self.navigate(3)
    def start_task(self,runs,task):
        worker=Worker(runs,task,self);self.trial_workers.append(worker)
        worker.request_ready.connect(self.worker_request_ready,Qt.ConnectionType.QueuedConnection)
        worker.progress.connect(self.worker_progress,Qt.ConnectionType.QueuedConnection)
        worker.done.connect(self.worker_done,Qt.ConnectionType.QueuedConnection);worker.start()
        self.session.notify(self.current_page,'trial_running','正在计算，输入已固定；可切换页面查看其他资料。');self.refresh()
    @Slot(object)
    def worker_request_ready(self,request):
        self.task_request_ready(self.sender(),request)
    @Slot(object)
    def worker_progress(self,state):
        worker=self.sender()
        self.task_progress(worker,state);self.fire_page.live_progress(worker,state);self.risk_page.live_progress(worker,state)
    @Slot(object)
    def worker_done(self,result):
        self.task_done(self.sender(),result)
    def owns_worker(self,worker):
        return (self.session.path==worker.runs.path and self.session.document is not None
                and self.session.document.workspace_id==worker.runs.owner)
    def task_request_ready(self,worker,request):
        if self.owns_worker(worker):
            self.trial_tasks.accept_completed(worker.task,request,dict(status='queued',message='正在准备输入'))
    def task_progress(self,worker,state):
        if self.owns_worker(worker):self.trial_tasks.live_progress(worker.task,state)
    def task_done(self,worker,result):
        if self.session.path!=worker.runs.path or not self.session.document or self.session.document.workspace_id!=worker.runs.owner:return
        self.fire_page.finish_task(worker,result)
        self.risk_page.finish_task(worker,result)
        if isinstance(result,Exception):self.report(result)
        else:
            request, state = result
            owner_page=5 if request.get('kind')=='m5' else 4 if request.get('kind') in ('m4','link','cloud') else 3
            code={'failed':'trial_failed','partial':'trial_partial','cancelled':'trial_cancelled','succeeded':'trial_succeeded'}.get(state['status'],'trial_ended')
            self.clear_current_error(owner_page)
            if state['status'] in ('failed','partial') and not (owner_page==4 and state['status']=='failed'):self._active_notices[owner_page]=state['message']
            self.session.notify(owner_page,code,state['message'])
            if owner_page==4 and state['status']=='failed':self._notice_cursor=len(self.session.messages)
            if self.current_page==6 and request.get('kind') in ('m4','link','cloud','m5'):
                # A completed task changes the visible result catalogue even
                # while the user stays inside M6.  Reuse pages only until their
                # bound project/task data actually changes.
                self.results_framework._dirty_pages.update(('jet','fireball','vce','risk','browser'))
                self.results_framework.select_page(self.results_framework.tabs.currentIndex())
            if (state.get('status') == 'succeeded' and request.get('kind') == 'm3' and
                    request.get('model') in (STEADY, DEGADIS)):
                self._m6_preferred_task = request.get('task_id')
                if request.get('model') == STEADY and not self.fire_page._active_task:self.fire_page.refresh_steady_sources()
                if self.current_page == 6:
                    self.results_framework.reload(preferred_task=self._m6_preferred_task)
                    self._module_reload_stamps[6]=self._module_stamp(6)
                    self._m6_preferred_task = None
            if (state.get('status') == 'succeeded' and request.get('kind') == 'm3' and
                    request.get('model') == TRANSIENT):
                self._m6_preferred_dynamic_task = request.get('task_id')
                if self.current_page == 6:
                    self.results_framework.reload(preferred_dynamic_task=self._m6_preferred_dynamic_task)
                    self._module_reload_stamps[6]=self._module_stamp(6)
                    self._m6_preferred_dynamic_task = None
            if request.get('kind') in ('m3','m4','link') and self.current_page==5:
                # Capture the editable per-scene parameters before replacing
                # only the consequence association with the current catalogue.
                self.risk_page.reload()
                self._module_reload_stamps[5]=self._module_stamp(5)
            self.refresh()
        if not isinstance(result,Exception):self.trial_tasks.accept_completed(worker.task,*result)
    def navigate(self,index):
        if not getattr(self,'trial_ready',False):return super().navigate(index)
        if index==self.current_page:self.refresh();return
        if self.current_page==5 and not self.risk_page.population_page.guard():return
        if index!=self.current_page and not self.guard_leave():
            self.refresh()
            return
        if self.current_page == 6 and index != 6:
            self.results_framework.dynamic_page.deactivate()
        self.current_page=index;self.stack.setCurrentIndex(index)
        force_m3=self._m3_preferred_snapshot is not None
        force_m6=self._m6_preferred_task is not None or self._m6_preferred_dynamic_task is not None
        if index==1:self._reload_module(1,self.m1_data.reload)
        if index==2:self._reload_module(2,self.scenarios.reload_history)
        if index==3:self._reload_module(3,lambda:self.trial_tasks.reload(preferred_ref=self._m3_preferred_snapshot),force=force_m3)
        if index==4:
            self._reload_module(4,self.fire_page.reload)
            QTimer.singleShot(0,self.fire_page.enter_linked_scene)
        if index==5:self._reload_module(5,self.risk_page.reload)
        if index==6:
            self._reload_module(6,lambda:self.results_framework.reload(
                preferred_task=self._m6_preferred_task,
                preferred_dynamic_task=self._m6_preferred_dynamic_task),force=force_m6)
            self._m6_preferred_task = None; self._m6_preferred_dynamic_task = None
        self.refresh()
    def reset_context(self):
        self._active_notices={};self._notice_cursor=len(self.session.messages)
        self._module_reload_stamps.clear();self._trial_runs_cache=None;self._trial_runs_cache_key=None
        prepared=getattr(getattr(self,'_project_load_worker',None),'prepared_runs',None)
        if (prepared is not None and self.session.path is not None
                and prepared.path==self.session.path.resolve()
                and prepared.owner==self.session.document.workspace_id):
            # Reuse only fully checked catalogue entries; TrialRuns invalidates
            # each one whenever any bound file stamp changes.
            self._trial_runs_cache=prepared
            self._trial_runs_cache_key=(str(prepared.path),prepared.owner)
        super().reset_context()
        if getattr(self,'trial_ready',False):
            self.trial_tasks.reset();self.results_framework.reset()
            self.fire_page.reset_linked();self.fire_page.name.clear();self.fire_page.points.setRowCount(0);self.fire_page.build();self.fire_page.reload()
            self.fire_page.restore_project_editor()
            self.risk_page.reset();self.risk_page.reload()
    def refresh(self):
        super().refresh()
        if getattr(self,'trial_ready',False):
            self.date.hide(); self.limit.hide()
            self.version.setText('内测')
            messages = self.session.messages
            self.messages_button.setText(f'消息（{len(messages)}）')
            for item in messages[self._notice_cursor:]:
                if any(token in item.code.lower() for token in ('error','failed','missing','invalid','blocked','mismatch')):
                    self._active_notices[item.page]=item.text
            self._notice_cursor=len(messages)
            current=self._active_notices.get(self.current_page,'')
            self.message.setText(current);self.message.setToolTip(current);self.message.setVisible(bool(current))
            self.dismiss_message.setVisible(bool(current))
            self.status.setText(f'{PAGES[self.current_page]}｜{VERSION}')
            self.title.setText(SYSTEM_NAME)
            self._refresh_compact_header()
    def export_project_package(self):
        if not self.session.path:
            QMessageBox.information(self,'导出项目包','请先打开并保存项目。'); return
        if self.form_dirty or self.session.dirty or self.scenarios.dirty:
            QMessageBox.information(self,'导出项目包','请先保存当前表单和场景修改，再导出项目包。'); return
        name,_=QFileDialog.getSaveFileName(self,'导出完整项目包',str(self.session.path.with_suffix('.wsrproject')),'完整项目包 (*.wsrproject)',options=QFileDialog.Option.DontConfirmOverwrite)
        if not name:return
        overwrite=Path(name).exists()
        if overwrite and QMessageBox.question(self,'覆盖项目包','同名项目包已存在，是否确认覆盖？新包完整校验成功后才替换原包。',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        try:
            options = dict(overwrite=overwrite, editor_state=self.fire_page.export_editor(),
                           risk_editor_state=self.risk_page.export_editor())
            dialog = ProjectExportDialog(self)
            worker = ProjectExportWorker(self.session.path, name, options, dialog)
            worker.progress.connect(dialog.update_progress)
            worker.finished.connect(dialog.accept)
            QTimer.singleShot(0, worker.start)
            dialog.exec()
            worker.wait()
            dialog.deleteLater()
            if worker.error is not None:
                raise ValueError(str(worker.error))
            QMessageBox.information(self,'导出完成','完整项目包已校验并导出，包含基础资料、地图、场景输入及已有结果。\n在另一台电脑使用“导入项目包”打开。')
        except (OSError,ValueError) as exc:
            QMessageBox.warning(self,'项目包未导出',str(exc))

    def import_project_package(self):
        from .project_locations import resolve_import_root
        resolution=resolve_import_root(self.session.path)
        self._set_import_location_display(resolution.path,resolution.notice)
        package,_=QFileDialog.getOpenFileName(self,'选择完整项目包',str(resolution.path),'完整项目包 (*.wsrproject)')
        if not package:return
        self._begin_project_load('package',package,resolution.path)

    def _refresh_import_location(self):
        from .project_locations import resolve_import_root
        resolution=resolve_import_root(self.session.path)
        self._set_import_location_display(resolution.path,resolution.notice)

    def _set_import_location_display(self,root,notice=None):
        root=Path(root)
        suffix='（原保存位置不可用，已回退）' if notice else ''
        self.import_location_label.setText('导入位置：'+str(root)+suffix)
        self.import_location_label.setToolTip((notice+'\n' if notice else '')+str(root))
        self.import_location_label.setProperty('locationFallback',bool(notice))
        self.open_import_location_button.setToolTip('打开：'+str(root))
        if notice:
            if hasattr(self,'project_load_panel'):
                self.project_load_panel.show()
            if hasattr(self,'project_load_step'):
                self.project_load_step.setText(notice+' 可点击“更改位置”重新选择。')

    def change_import_location(self):
        from .project_locations import read_import_root,write_import_root
        current=read_import_root(self.session.path)
        folder=QFileDialog.getExistingDirectory(self,'更改项目包默认导入位置',str(current))
        if not folder:return
        try:
            root=Path(folder).resolve()
            if not root.is_dir():raise OSError('所选位置不是有效文件夹。')
            probe=root/('.wellstation-write-test-'+uuid4().hex)
            try:probe.write_bytes(b'')
            finally:probe.unlink(missing_ok=True)
            write_import_root(root);self._last_import_directory=None;self._set_import_location_display(root)
        except OSError as exc:
            QMessageBox.warning(self,'无法使用导入位置',f'{exc}\n请选择可写且空间充足的项目工作目录。')

    def open_import_location(self):
        from .project_locations import resolve_import_root
        resolution=resolve_import_root(self.session.path)
        target=resolution.path;self._set_import_location_display(target,resolution.notice)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(target))):
            QMessageBox.warning(self,'无法打开所在文件夹','系统未能打开：'+str(target))

    def recover_project_folder(self):
        from .project_transfer import recover_from_folder
        project,_=QFileDialog.getOpenFileName(self,'选择需要恢复的项目主文件','','项目文件 (*.json)')
        if not project:return
        folder=QFileDialog.getExistingDirectory(self,'定位原项目完整配套目录（含同名主文件、场景、基础资料和结果）')
        if not folder:return
        parent=QFileDialog.getExistingDirectory(self,'选择恢复副本保存位置')
        if not parent:return
        if not self.guard_leave():return
        try:
            target=Path(parent)/(Path(project).stem+'_迁移_'+datetime.now().strftime('%Y%m%d_%H%M%S'))
            path=recover_from_folder(project,folder,target)
            self.open_project(str(path))
            QMessageBox.information(self,'项目恢复完成','已验证身份及文件完整性，并生成独立迁移副本；原项目已保留。')
        except (OSError,ValueError) as exc:
            QMessageBox.warning(self,'无法恢复项目',str(exc))

    def new_project(self):
        if not self.guard_risk_project():return
        if not self.guard_leave():return
        name,ok=QInputDialog.getText(self,'新建项目','项目名称')
        if ok and name.strip():
            self.session.create(name.strip());self.reset_context();self.project_load_panel.hide()
    def open_dialog(self):
        path,_=QFileDialog.getOpenFileName(self,'打开项目','','项目文件 (*.json)')
        if path:self._begin_project_load('project',path)

    def _set_project_load_busy(self,busy):
        for widget in (self.new_button,self.open_button,self.save_button,self.export_package_button,
                       self.import_package_button,self.recover_project_button,
                       self.change_import_location_button,self.open_import_location_button):
            widget.setEnabled(not busy)
        self.name_edit.setEnabled(not busy);self.readonly_open.setEnabled(not busy)
        self.cancel_load_button.setVisible(busy);self.cancel_load_button.setEnabled(busy)

    def _update_project_load_progress(self,state):
        if self._project_load_cancel_requested:return
        stage=max(1,min(4,int(state['stage'])))
        if stage<self._project_load_stage:return
        self._project_load_stage=stage
        self.project_load_panel.show();self.project_load_step.setText(state['text'])
        self.project_load_progress.setRange(0,4)
        self.project_load_progress.setValue(4 if state.get('complete') else stage-1)
        self.project_load_progress.setFormat('100%' if state.get('complete') else f'阶段 {stage}/4')
        detail='阶段进度，不代表耗时百分比；当前阶段耗时取决于项目资料规模。'
        if state.get('total') and state.get('completed') is not None:
            detail+=f' 当前阶段实际工作量：{state["completed"]:,}/{state["total"]:,}。'
        self.project_load_progress.setToolTip(detail)
        self.project_load_panel.repaint();self.project_load_progress.repaint()

    def cancel_project_load(self):
        worker=self._project_load_worker
        if worker is None:return
        self._project_load_cancel_requested=True;worker.requestInterruption()
        self.cancel_load_button.setEnabled(False)
        self.project_load_step.setText('正在取消：当前文件核验结束后停止')
        self.project_load_progress.setFormat('正在取消')

    def _receive_project_load_progress(self,worker,state):
        if worker is self._project_load_worker:self._update_project_load_progress(state)

    def _begin_project_load(self,mode,source,destination=None):
        if self._project_load_worker is not None:
            QMessageBox.information(self,'正在加载','已有项目正在加载，请等待完成。');return False
        if not self.guard_risk_project():return False
        # Resolve unsaved changes before a worker reads or extracts anything.
        if not self.guard_leave():return False
        self._project_load_outcome=None
        self._project_load_stage=0;self._project_load_cancel_requested=False
        self._project_load_previous=(self.session.document,self.session.path,self.session.saved,self.session.disk_hash,
                                     self.session.readonly,self.session.state,list(self.session.messages))
        self._set_project_load_busy(True)
        self._update_project_load_progress(dict(text='检查项目文件' if mode=='project' else '检查项目包',stage=1))
        worker=ProjectLoadWorker(mode,source,destination,self);self._project_load_worker=worker
        worker.progress.connect(lambda state,w=worker:self._receive_project_load_progress(w,state))
        worker.done.connect(lambda outcome,w=worker:self._project_load_done(outcome,w))
        worker.finished.connect(lambda w=worker:self._project_load_finished(w))
        worker.start();return True

    def _project_load_done(self,outcome,worker=None):
        if worker is None or worker is self._project_load_worker:self._project_load_outcome=outcome

    def _project_load_finished(self,worker=None):
        if worker is not None and worker is not self._project_load_worker:return
        outcome=self._project_load_outcome or dict(ok=False,error='加载任务未返回结果。',step='读取项目')
        try:
            previous=self._project_load_previous
            previous_id=getattr(previous[0],'workspace_id',None) if previous else None
            changed=previous is not None and (self.session.path!=previous[1] or getattr(self.session.document,'workspace_id',None)!=previous_id)
            if outcome.get('cancelled') or self._project_load_cancel_requested or changed:
                self.project_load_step.setText('已取消加载；当前项目保持不变')
                self.project_load_progress.setFormat('已取消')
                self.project_load_progress.setToolTip('未切换项目；如项目包已完成解包，完整导入目录保留。')
                return
            if not outcome.get('ok'):
                step=outcome.get('step','读取项目');reason=outcome.get('error','未知错误')
                self.project_load_step.setText(f'加载失败：{step}')
                self.project_load_progress.setValue(0);self.project_load_progress.setFormat('失败');self.project_load_progress.setToolTip(reason)
                if outcome.get('mode')=='project':
                    message=QMessageBox(self);message.setWindowTitle('项目加载失败')
                    message.setText(f'失败步骤：{step}\n{reason}\n\n可定位原项目配套目录，或改用完整项目包。原项目保持不变。')
                    locate=message.addButton('定位原项目配套目录',QMessageBox.ButtonRole.ActionRole)
                    import_button=message.addButton('导入项目包',QMessageBox.ButtonRole.ActionRole)
                    message.addButton('取消',QMessageBox.ButtonRole.RejectRole);message.exec()
                    if message.clickedButton() is locate:QTimer.singleShot(0,self.recover_project_folder)
                    elif message.clickedButton() is import_button:QTimer.singleShot(0,self.import_project_package)
                else:QMessageBox.warning(self,'项目包未导入',f'失败步骤：{step}\n{reason}\n原项目和原始项目包保持不变。可点击“更改位置”后重试。')
                return
            self._update_project_load_progress(dict(text='恢复项目数据' if outcome['mode']=='project' else '恢复项目数据及准备界面',stage=3 if outcome['mode']=='project' else 4))
            # WorkspaceSession.open reads before replacing the live context, so
            # a late failure leaves the current project intact.
            self.session.open(outcome['path'], readonly=self.readonly_open.isChecked())
            self._update_project_load_progress(dict(text='准备地图和界面',stage=4))
            self.reset_context();self.check_references();self.revalidate_selected();self.refresh()
            self._update_project_load_progress(dict(text='加载完成',stage=4,complete=True))
            if outcome['mode']=='package':
                self._last_import_directory=Path(outcome['import_directory'])
                self.project_load_step.setText('导入完成并已打开：'+str(self._last_import_directory))
                self._refresh_import_location()
        except Exception as exc:
            previous=self._project_load_previous
            if previous is not None:
                document,path,saved,disk_hash,readonly,state,messages=previous
                self.session._replace(document,path,saved,disk_hash,readonly);self.session.state=state;self.session.messages[:]=messages
                try:self.reset_context()
                except Exception:pass
            self.project_load_step.setText('加载失败：准备地图和界面')
            self.project_load_progress.setValue(0);self.project_load_progress.setFormat('失败');self.project_load_progress.setToolTip(str(exc))
            QMessageBox.warning(self,'项目未打开',f'失败步骤：准备地图和界面\n{exc}\n原项目保持不变。')
        finally:
            self._set_project_load_busy(False);self._project_load_worker=None;self._project_load_outcome=None;self._project_load_previous=None;self.refresh()
            if worker is not None:worker.deleteLater()
    def save_project(self):
        try:
            self.apply_form();path=self.session.path
            if path is None:
                p,_=QFileDialog.getSaveFileName(self,'保存项目','','项目文件 (*.json)')
                if not p:return False
                path=Path(p)
            self.session.save(path)
            from .fire_drafts import save_drafts
            save_drafts(self.session,self.fire_page.export_editor())
            from .risk_workspace import save_editor
            save_editor(self.session,self.risk_page.export_editor())
            self.risk_page.dirty=False
            self.load_form();self.refresh();return True
        except Exception as e:self.report(e);return False
    def closeEvent(self,event):
        if self._project_load_worker is not None and self._project_load_worker.isRunning():
            QMessageBox.information(self,'正在加载','项目加载尚未完成，请等待后再关闭。');event.ignore();return
        if any(w.isRunning() for w in self.trial_workers):
            self.session.notify(self.current_page,'running','计算尚未完成，请稍候关闭。');self.refresh();event.ignore();return
        if not self.guard_risk_project():event.ignore();return
        super().closeEvent(event)

    def guard_risk_project(self):
        page=getattr(self,'risk_page',None)
        if page is not None and not page.population_page.guard():return False
        if page is None or not page.dirty:return True
        answer=QMessageBox.question(self,'风险设置尚未保存','是否保存当前独立风险网格、人口、目标和场景选择？',QMessageBox.StandardButton.Save|QMessageBox.StandardButton.Discard|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Save)
        if answer==QMessageBox.StandardButton.Cancel:return False
        if answer==QMessageBox.StandardButton.Save:
            try:page.save()
            except Exception as e:self.report(e);return False
        return True
