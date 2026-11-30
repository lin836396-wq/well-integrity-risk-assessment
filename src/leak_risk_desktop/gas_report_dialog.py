"""Explicit preview/confirmation; no persistent writes before the normal Save."""
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QCheckBox, QComboBox, QTextBrowser,
    QTabWidget, QFileDialog, QMessageBox, QAbstractItemView)
from modules.module1_basic_data.gas_composition import PROPERTY_LIBRARY
from .gas_report_pdf import read_report, station_key


class GasReportDialog(QDialog):
    RESELECT = 2

    def __init__(self, report, current, stations, selected, parent=None):
        super().__init__(parent)
        self.report = report
        self.stations = dict(stations)
        self.selected = tuple(selected)
        self.current = current
        self.setWindowTitle('气质报告解析预览')
        self.resize(1050, 660)
        root = QVBoxLayout(self)
        self.summary = QLabel(f'文件：{report.filename}\n报告编号：{report.metadata.get("报告编号") or "未识别"}　'
                             f'样品：{report.metadata.get("样品名称") or "未识别"}\n'
                             f'取样日期：{report.metadata.get("取样日期") or "未识别"}　'
                             f'井号：{report.metadata.get("井站或井号") or "未识别"}')
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.summary)
        tabs = QTabWidget()
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(('报告组分', '原始结果', '现有组分值', '准备填入', '单位', '识别状态', '变化'))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        present = {r.code for r in report.components}
        for row in report.components:
            before = current.get(row.code, '') if row.code else '无对应项'
            after = '不填入其他组分' if row.code is None else ('0（须确认）' if row.not_detected else f'{row.value:g}' if row.value is not None else '无法读取')
            state = '不支持；仅保留原文' if row.code is None else ('未检出；检出限 '+str(row.detection_limit_percent)+'%' if row.not_detected else '已识别')
            after_value = 0 if row.not_detected else row.value
            try:
                unchanged = bool(before.strip()) and float(before) == after_value
            except (ValueError, AttributeError):
                unchanged = False
            self.add_row((row.name, row.raw, before or '未填写', after, row.unit, state, '不变' if unchanged else '变化'),
                         error=row.code is None or row.value is None and not row.not_detected, changed=not unchanged)
        for prop in PROPERTY_LIBRARY:
            if prop.code not in present:
                before = current.get(prop.code, '')
                self.add_row((prop.name_zh, '报告未列出', before or '未填写', '留空', 'mol%', '不冒充实测为零', '清空原值' if before else '不变'), changed=bool(before))
        tabs.addTab(self.table, '组分核对（原值与填入值）')
        detail = QTextBrowser()
        lines = [k+'：'+('未识别' if v is None else str(v)) for k, v in report.metadata.items()]
        lines += ['\n报告辅助结果（仅供核对，不替代软件计算物性）：']
        lines += [k+'：'+v['raw']+' '+v['unit'] for k, v in report.properties.items()]
        lines += ['\n取样口压力仅作取样信息；参比条件不覆盖环境温度、泄漏温度或场景压力。',
                  '报告未列出的组分保持空白；计算仍遵循现有组分保存规则。']
        detail.setPlainText('\n'.join(lines))
        tabs.addTab(detail, '报告信息、物性及参比条件')
        root.addWidget(tabs, 1)
        totals = QLabel(f'归一化前合计：{report.detected_total:.2f}%　归一化后合计：{report.detected_total:.2f}%（本次无需归一化）　'
                        f'未检出：{report.nondetect_count}项；按0参与本次计算，PDF原文和检出限继续保留。\n'
                        f'硫化氢交叉核对：{report.h2s_check}')
        totals.setWordWrap(True)
        root.addWidget(totals)
        self.warning = QTextBrowser()
        self.warning.setMaximumHeight(82)
        warning_lines = list(report.errors + report.warnings)
        if report.unsupported_nondetect:
            warning_lines.append('软件不支持的组分：'+'、'.join(report.unsupported_nondetect)+'；均为未检出，本次忽略数值填入，原文保留，不并入其他组分。')
        else:
            warning_lines.append('软件不支持的组分：无。')
        self.warning.setPlainText('\n'.join(warning_lines) or '未发现解析冲突；仍请核对全部内容。')
        root.addWidget(self.warning)
        row = QHBoxLayout()
        row.addWidget(QLabel('确认填入的目标井站：'))
        self.target = QComboBox()
        if selected:
            self.target.addItem('当前选择：'+'、'.join(self.stations.get(s, s) for s in selected), tuple(selected))
        else:
            self.target.addItem('请选择目标井站（不会自动匹配）', ())
        for sid, name in stations:
            self.target.addItem(name, (sid,))
        row.addWidget(self.target, 1)
        root.addLayout(row)
        self.target_notice = QLabel()
        self.target_notice.setWordWrap(True)
        self.target_notice.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.target_notice)
        self.confirm_check = QCheckBox('我已核对识别结果和处理规则，确认填入所选井站')
        root.addWidget(self.confirm_check)
        self.confirm_check.toggled.connect(self.update_accept)
        buttons = QHBoxLayout()
        self.reselect = QPushButton('重新选择文件')
        self.reselect.clicked.connect(lambda: self.done(self.RESELECT))
        buttons.addWidget(self.reselect)
        buttons.addStretch()
        self.accept_button = QPushButton('确认填入')
        self.accept_button.clicked.connect(self.confirm)
        buttons.addWidget(self.accept_button)
        self.cancel_button = QPushButton('取消')
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)
        root.addLayout(buttons)
        self.target.currentIndexChanged.connect(self.target_changed)
        self.target_changed()

    def add_row(self, values, *, error=False, changed=False):
        row = self.table.rowCount()
        self.table.insertRow(row)
        for col, text in enumerate(values):
            item = QTableWidgetItem(str(text))
            if error:
                item.setForeground(QColor('#c62828'))
            if changed:
                font = item.font(); font.setBold(True); item.setFont(font)
            self.table.setItem(row, col, item)

    def target_changed(self, *_):
        self.confirm_check.setChecked(False)
        targets = self.target.currentData() or ()
        well = self.report.metadata.get('井站或井号')
        matched = bool(well and targets and all(station_key(self.stations[s]) == station_key(well) for s in targets))
        self.target_notice.setText(('井号核对一致。' if matched else '警告：样品名称与当前井站可能不一致，或井号无法确认。')+
            '\n报告对象：'+str(self.report.metadata.get('样品名称') or '未识别')+'；当前对象：'+('、'.join(self.stations[s] for s in targets) or '未选择'))
        self.update_accept()

    def update_accept(self, *_):
        self.accept_button.setEnabled(not self.report.errors and bool(self.target.currentData()) and self.confirm_check.isChecked())

    def confirm(self):
        self.update_accept()
        if self.accept_button.isEnabled():
            self.report.values(confirm_nondetect=True, confirm_unsupported=True)
            self.accept()


class GasReportImportMixin:
    def import_gas_report(self):
        if self._context is None or self.host.session.readonly:
            self._notify('请先打开可编辑项目并保存区域和井站。', 'report_target_missing')
            return
        while True:
            path, _ = QFileDialog.getOpenFileName(self, '选择电子版气质报告', '', 'PDF文件 (*.pdf)')
            if not path:
                return
            try:
                report = read_report(path)
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, '气质报告未读取', str(error))
                return
            stations = [(self.station_list.item(i).data(Qt.ItemDataRole.UserRole), self.station_list.item(i).text()) for i in range(self.station_list.count())]
            selected = [i.data(Qt.ItemDataRole.UserRole) for i in self.station_list.selectedItems()]
            dialog = GasReportDialog(report, {k: e.text() for k, e in self.inputs.items()}, stations, selected, self)
            outcome = dialog.exec()
            if outcome == GasReportDialog.RESELECT:
                continue
            if outcome == QDialog.DialogCode.Accepted:
                self.fill_gas_report(report, dialog.target.currentData(),
                    confirm_target=dialog.confirm_check.isChecked(), confirm_nondetect=True,
                    confirm_unsupported=True)
            return

    def fill_gas_report(self, report, targets, *, confirm_target, confirm_nondetect, confirm_unsupported):
        # Validate everything before mutating any widget. No Save is called here.
        if self.host.session.readonly or self._context is None:
            raise ValueError('当前项目不可编辑。')
        targets = tuple(sorted(targets))
        available = {self.station_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.station_list.count())}
        if not confirm_target or not targets or not set(targets) <= available:
            raise ValueError('目标井站没有确认，未填入任何数据。')
        values = report.values(confirm_nondetect=confirm_nondetect, confirm_unsupported=confirm_unsupported)
        evidence = report.evidence()
        evidence['confirmed_targets'] = list(targets)
        evidence['confirmed_target_names'] = [self.station_list.item(i).text() for i in range(self.station_list.count()) if self.station_list.item(i).data(Qt.ItemDataRole.UserRole) in targets]
        evidence['nondetect_policy'] = '用户确认计算取0；原始未检出状态及检出限保留'
        evidence['unsupported_nondetect_policy'] = '用户确认不填入其他组分，仅保留报告原文' if report.unsupported_nondetect else None
        evidence['filled_values'] = values
        self._loading = True
        try:
            for code, edit in self.inputs.items():
                edit.setText('' if code not in values else f'{values[code]:.12g}')
            self.all_stations.setChecked(False)
            for i in range(self.station_list.count()):
                item = self.station_list.item(i)
                item.setSelected(item.data(Qt.ItemDataRole.UserRole) in targets)
            if not self.name_edit.text().strip():
                self.name_edit.setText(report.metadata.get('样品名称') or '导入气质报告')
            self.period_edit.setText(report.metadata.get('取样日期') or '')
            self.source_edit.setText('气质报告 '+str(report.metadata.get('报告编号') or report.filename))
            self._pending_pdf = evidence
            self._normalized = False
            self._normalization_source = None
            # A new report cannot silently inherit an old C6+ sample property.
            self.c6_mass.clear(); self.c6_source.clear()
            self.c6_group.setVisible(bool(values.get('C6+', 0)))
        finally:
            self._loading = False
        self._update_total(); self._mark_dirty()
        self._notify('报告已填入编辑框，尚未保存；请核对并点击原有保存按钮。若组分变化，需重新计算相关扩散、火灾爆炸及风险结果。', 'report_filled', level=1)

    def report_save_evidence(self, selected, adopted):
        if not self._pending_pdf:
            return None
        if tuple(sorted(selected)) != tuple(self._pending_pdf['confirmed_targets']):
            raise ValueError('填入后目标井站已变化，请重新导入并确认目标井站。')
        evidence = deepcopy(self._pending_pdf)
        evidence['saved_values'] = adopted
        evidence['edited_after_import'] = any(adopted.get(k, 0) != evidence['filled_values'].get(k, 0) for k in adopted)
        return evidence

    def show_gas_report_trace(self):
        reports = list(self.manager.reports(self.current)) if self.current else []
        if self._pending_pdf:
            reports.append(self._pending_pdf)
        dialog = QDialog(self); dialog.setWindowTitle('气质报告依据（只读）'); dialog.resize(800, 600)
        box = QVBoxLayout(dialog); text = QTextBrowser()
        lines = []
        for index, report in enumerate(reports, 1):
            lines += [f'报告 {index}：'+report['filename']]
            lines += [k+'：'+str(v if v is not None else '未识别') for k, v in report['metadata'].items()]
            lines += [r['name']+'：'+r['raw']+' '+r['unit']+('；检出限 '+str(r['detection_limit_percent'])+'%' if r['not_detected'] else '') for r in report['components']]
            lines += [k+'：'+v['raw']+' '+v['unit'] for k, v in report['properties'].items()]
            lines += ['硫化氢：'+report['h2s_check'], report['nondetect_policy'],
                      '保存前手工调整：'+('是（当前采用值以组成页面为准）' if report.get('edited_after_import') else '否'), '']
        text.setPlainText('\n'.join(lines) or '该组成没有PDF导入记录；手工录入和旧项目仍可正常使用。')
        box.addWidget(text); close = QPushButton('关闭'); close.clicked.connect(dialog.accept); box.addWidget(close)
        dialog.exec()
