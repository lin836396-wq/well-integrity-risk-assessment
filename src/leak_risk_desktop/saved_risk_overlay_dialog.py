"""Module 5: select original M5 tasks, aggregate and persist an immutable result."""
from time import perf_counter
import re
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QPushButton,
    QProgressBar, QLabel, QTableWidget, QTableWidgetItem, QHeaderView, QSplitter, QScrollArea, QApplication, QWidget)
from .saved_risk_overlay import candidates, overlay_catalogue
from .saved_risk_overlay_store import submit_overlay, load_overlay


def display_name(value, fallback='未命名场景'):
    text = re.sub(r'\[[^\]]*\]|【[^】]*】', '', str(value))
    text = re.sub(r'(?i)\b[0-9a-f]{8}-[0-9a-f-]{27,}\b|\b[0-9a-f]{8,}\b', '', text)
    text = re.sub(r'(?i)(?:task|uuid|hash|任务\s*ID)\s*[:：=]?\s*[\w-]+', '', text)
    return ' '.join(text.split()).strip(' ·—-/') or fallback


class OverlayReader(QThread):
    progress = Signal(object)
    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, runs, tasks=None):
        super().__init__()
        self.runs, self.tasks = runs, tasks

    def run(self):
        started = perf_counter()
        try:
            if self.tasks is None:
                result = candidates(self.runs)
            else:
                latest = {t for t, _, _ in overlay_catalogue(self.runs)}
                if not set(self.tasks) <= latest:
                    raise ValueError('风险任务已有更新，请刷新候选列表。')
                task = submit_overlay(self.runs, self.tasks, progress_callback=self.progress.emit)
                result = load_overlay(self.runs, task)
            self.elapsed = perf_counter() - started
            self.ready.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))


class SavedRiskOverlayDialog(QDialog):
    def __init__(self, host, embedded=False):
        super().__init__(host if isinstance(host, QWidget) else None)
        if embedded:
            self.setWindowFlags(Qt.WindowType.Widget)
        self.embedded = embedded
        self.host = host
        self.worker = None
        self.rows = []
        self.output = None
        self.loaded_key = None
        self.read_key = None
        self.setWindowTitle('所选场景叠加风险')
        self.resize(1120, 800)
        box = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.buttons = {}
        for title, action in [('刷新结果', self.reload), ('全选', lambda: self.choose(False)),
                              ('反选', lambda: self.choose(True)), ('叠加计算', self.calculate)]:
            button = QPushButton(title)
            button.clicked.connect(action)
            bar.addWidget(button)
            self.buttons[title] = button
        box.addLayout(bar)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(['勾选结果／场景名称', '来源泄漏', '后果类型', '天气分支数', '个人风险可用', '社会风险可用'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for column, width in enumerate((240, 180, 100, 100, 180, 170)):
            self.table.setColumnWidth(column, width)
        self.table.verticalHeader().setDefaultSectionSize(58)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setMinimumHeight(160)
        self.table.setMaximumHeight(250)
        box.addWidget(self.table)
        self.table.itemChanged.connect(self.selection_changed)
        self.note = QLabel('请选择已完成的风险结果。')
        self.note.setWordWrap(True)
        self.note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        notes = QScrollArea()
        notes.setWidgetResizable(True)
        notes.setWidget(self.note)
        notes.setMinimumHeight(70)
        notes.setMaximumHeight(130)
        box.addWidget(notes)
        self.progress = QProgressBar()
        self.progress.setObjectName('CalculationProgress')
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFormat('尚未开始')
        box.addWidget(self.progress)
        self.table.setMaximumHeight(16777215)
        self.open_results = QPushButton('到模块6查看叠加结果')
        self.open_results.setEnabled(False)
        self.open_results.clicked.connect(self.show_results)
        box.addWidget(self.open_results)
        QApplication.instance().aboutToQuit.connect(self.shutdown)
        self.selection_changed()

    def project_key(self):
        session = self.host.session
        return (getattr(session, 'path', None), getattr(getattr(session, 'document', None), 'workspace_id', None))

    def shutdown(self):
        if self.worker is not None:
            self.worker.wait()

    def reset(self):
        self.loaded_key = None
        self.read_key = None
        self.clear_output()
        self.rows = []
        self.table.setRowCount(0)
        self.note.setText('请选择当前项目已完成的风险结果。')
        self.selection_changed()

    def showEvent(self, event):
        super().showEvent(event)
        # The inner tab can stay selected while its project or outer page changes.
        self.activate()

    def activate(self):
        if self.worker is None and self.loaded_key != self.project_key():
            self.reload()

    def closeEvent(self, event):
        if self.worker is not None:
            self.note.setText('正在读取并核验保存结果，请完成后关闭。')
            event.ignore()
        else:
            super().closeEvent(event)

    def reject(self):
        if not self.embedded and self.worker is None:
            super().reject()

    def selected(self):
        return [r.task for i, r in enumerate(self.rows)
                if self.table.item(i, 0).checkState() == Qt.CheckState.Checked]

    def selection_changed(self, *args):
        if self.output is not None and set(self.selected()) != {r.task for r in self.output['rows']}:
            self.clear_output()
            self.note.setText('勾选已改变，点击叠加计算可保存新的结果；已保存任务保持不变。')
        for title in ('全选', '反选'):
            self.buttons[title].setEnabled(self.worker is None and bool(self.rows))
        self.buttons['叠加计算'].setEnabled(self.worker is None and bool(self.selected()) and not getattr(self.host.session, 'readonly', False))

    def choose(self, invert):
        for i, row in enumerate(self.rows):
            item = self.table.item(i, 0)
            if not row.issue:
                checked = not invert or item.checkState() != Qt.CheckState.Checked
                item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)

    def start(self, tasks=None):
        if self.worker is not None:
            return
        try:
            runs = self.host.trial_runs()
        except (ValueError, OSError) as exc:
            self.note.setText(str(exc))
            return
        self.worker = OverlayReader(runs, tasks)
        self.read_key = self.project_key()
        for b in self.buttons.values():
            b.setEnabled(False)
        self.table.setEnabled(False)
        self.note.setText('正在核验已保存任务、来源与结果文件……')
        self.progress.setValue(0)
        self.progress.setFormat('读取已保存结果')
        self.worker.progress.connect(self.update_progress)
        self.worker.ready.connect(self.received)
        self.worker.failed.connect(self.read_failed)
        self.worker.finished.connect(self.finished_read)
        self.worker.start()

    def update_progress(self, state):
        if self.read_key != self.project_key():
            return
        value = state.get('work_progress', {}).get('percent', self.progress.value())
        self.progress.setValue(min(99, value))
        self.progress.setFormat('%p% · ' + display_name(state.get('stage') or state.get('message', '正在保存结果'), '正在保存结果'))

    def received(self, result):
        if self.read_key != self.project_key():
            self.reset()
            self.note.setText('当前项目已改变，请刷新结果。')
            return
        self.loaded_key = self.read_key
        if self.worker.tasks is None:
            self.fill(result)
        else:
            self.display(result)

    def read_failed(self, message):
        if self.read_key == self.project_key():
            self.note.setText(display_name(message))
            self.progress.setFormat("失败")

    def finished_read(self):
        self.worker.deleteLater()
        self.worker = None
        self.table.setEnabled(True)
        for b in self.buttons.values():
            b.setEnabled(True)
        self.selection_changed()

    def reload(self):
        if self.worker is not None:
            return
        if self.loaded_key != self.project_key():
            self.reset()
        self.clear_output()
        self.start()

    def fill(self, rows):
        selected = set(self.selected()) if self.loaded_key == self.project_key() else set()
        self.rows = rows
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        names = {'toxic_dispersion': '有毒扩散', 'jet_fire': '喷射火', 'fireball': '火球', 'vce': 'VCE'}
        for i, row in enumerate(rows):
            values = [display_name(row.name),
                      '，'.join(sorted({display_name(s.get('parent_name', ''), '来源名称未记录') for s in row.leaves})),
                      ', '.join(names.get(k, k) for k in row.kinds),
                      str(row.weather_count or len(row.leaves)),
                      display_name(row.issue or row.ir_issue or '可用'),
                      display_name(row.issue or row.social_issue or '可用')]
            for j, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                item.setToolTip(value)
                if j == 0:
                    if not row.issue:
                        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(Qt.CheckState.Checked if row.task in selected and not row.issue else Qt.CheckState.Unchecked)
                self.table.setItem(i, j, item)
        self.table.blockSignals(False)
        elapsed = getattr(self.worker, 'elapsed', 0.)
        self.note.setText(f'最新可用风险任务 {len(rows)} 项；读取核验用时 {elapsed:.2f} 秒。勾选后点击叠加计算，数值结果自动保存至当前项目。'
                          if rows else '当前项目暂无可用于叠加的风险结果')
        self.selection_changed()

    def clear_output(self):
        self.output = None
        self.open_results.setEnabled(False)

    def show_results(self):
        framework = self.host.results_framework
        if framework.risk_results_page is None:
            from .m6_risk import RiskResultsPage
            framework.risk_results_page = RiskResultsPage(self.host)
            framework.pages[3].layout().addWidget(framework.risk_results_page)
        page = framework.risk_results_page
        # Select the saved-result view before navigation reloads the M6 page.
        # Otherwise a large, unrelated single-scenario result is opened first.
        page.tabs.setCurrentWidget(page.saved_overlay)
        framework.tabs.blockSignals(True)
        framework.tabs.setCurrentIndex(3)
        framework.tabs.blockSignals(False)
        self.host.navigate(6)
        page.saved_overlay.reload()

    def calculate(self):
        if getattr(self.host.session, 'readonly', False):
            self.note.setText('当前项目以只读方式打开，不能计算或保存叠加任务。')
            return
        if self.loaded_key != self.project_key():
            self.reset()
            self.note.setText('当前项目已改变，请刷新结果。')
            return
        tasks = self.selected()
        if not tasks:
            self.note.setText('请至少勾选一项风险结果。')
            return
        self.clear_output()
        self.start(tasks)

    def display(self, output):
        self.progress.setValue(100)
        self.progress.setFormat('100% · 完成' if output['values'] is not None and output['fn'] is not None else '部分完成，请查看提示')
        self.output = output
        self.host._overlay_preferred_task = output['calculation_run_id']
        self.open_results.setEnabled(True)
        messages = [f"所选场景叠加风险已保存 · {len(output['rows'])} 项任务 · {output['branches']} 个事故分支 · 读取、叠加及保存 {getattr(self.worker, 'elapsed', 0.):.2f} 秒",
            '所选结果：' + '，'.join(display_name(r.name) for r in output['rows']),
            '个人风险：' + ('数值已保存' if output['values'] is not None else '无法生成：' + '；'.join(output['ir_issues'])),
            '社会风险：' + ('F–N 数值已保存' if output['fn'] is not None else '无法生成：' + '；'.join(output['social_issues'])),
            '请切换模块6查看图形与参数。重新打开项目后仍可查看本次结果。']
        self.note.setText('\n'.join(messages))
