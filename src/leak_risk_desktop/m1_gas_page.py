"""User-facing natural-gas composition editor for Module 1."""
from __future__ import annotations

import math

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from modules.module1_basic_data.gas_composition import COMPONENT_CODES, PROPERTY_LIBRARY
from .m1_gas import GasCompositionManager
from .m1_region import M1UiError
from .gas_report_dialog import GasReportImportMixin


_PROPERTIES = {item.code: item for item in PROPERTY_LIBRARY}
_HYDROCARBONS = ("C1", "C2", "C3", "iC4", "nC4", "iC5", "nC5", "nC6", "C6+")
_OTHERS = ("H2S", "CO2", "N2", "O2", "H2", "He", "H2O")


class _ResponsiveComponentGrid(QWidget):
    """Keep each editor intact while adapting from 3 columns down to 1."""

    THREE_COLUMN_MIN_WIDTH = 870
    TWO_COLUMN_MIN_WIDTH = 580

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: list[QWidget] = []
        self._columns = 0
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(6, 6, 6, 6)
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(4)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    @property
    def column_count(self):
        return self._columns

    def add_component(self, widget):
        self._items.append(widget)
        self._reflow(self._wanted_columns())

    def _wanted_columns(self):
        if self.width() >= self.THREE_COLUMN_MIN_WIDTH:
            return 3
        if self.width() >= self.TWO_COLUMN_MIN_WIDTH:
            return 2
        return 1

    def _reflow(self, columns):
        if columns == self._columns and self.grid.count() == len(self._items):
            return
        while self.grid.count():
            self.grid.takeAt(0)
        self._columns = columns
        for index, widget in enumerate(self._items):
            self.grid.addWidget(widget, index // columns, index % columns)
        for column in range(3):
            self.grid.setColumnStretch(column, 1 if column < columns else 0)
        self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow(self._wanted_columns())


def _button(text, callback=None):
    result = QPushButton(text)
    if callback is not None:
        result.clicked.connect(callback)
    return result


class PropertyLibraryDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("组分物性说明")
        self.resize(980, 560)
        box = QVBoxLayout(self)
        note = QLabel(
            "表中普通组分摩尔质量来自NIST Chemistry WebBook；甲烷、硫化氢等同时保留现有冻结计算采用值的说明。"
            "C6+不是固定纯组分，必须使用样品资料。"
        )
        note.setWordWrap(True)
        box.addWidget(note)
        table = QTableWidget(len(PROPERTY_LIBRARY), 8)
        table.setHorizontalHeaderLabels((
            "代号", "名称", "分子式", "标准摩尔质量（g/mol）",
            "LFL（vol%）", "UFL（vol%）", "计算说明", "数据来源",
        ))
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        for row, entry in enumerate(PROPERTY_LIBRARY):
            values = (
                entry.code,
                entry.name_zh,
                entry.formula,
                "—" if entry.molar_mass_g_mol is None else f"{entry.molar_mass_g_mol:.8g}",
                "—" if entry.lfl_vol_percent is None else f"{entry.lfl_vol_percent:.8g}",
                "—" if entry.ufl_vol_percent is None else f"{entry.ufl_vol_percent:.8g}",
                entry.calculation_note,
                entry.source,
            )
            for column, value in enumerate(values):
                table.setItem(row, column, QTableWidgetItem(value))
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True)
        box.addWidget(table, 1)
        close = _button("关闭", self.accept)
        box.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)


class GasCompositionPage(GasReportImportMixin, QWidget):
    def __init__(self, host, region_page):
        super().__init__()
        self.host = host
        self.region_page = region_page
        self.manager = GasCompositionManager(host.session)
        self.current = None
        self._loading = False
        self._saving = False
        self._saved_signature = None
        self._normalization_source: dict[str, str] | None = None
        self._normalized = False
        self._context = None
        self._pending_pdf = None
        self.inputs = {}
        self.errors = {}
        self.component_code_labels = {}
        self.component_name_labels = {}
        self.component_unit_labels = {}

        root = QVBoxLayout(self)
        heading = QHBoxLayout()
        self.context_label = QLabel("请先选择已保存区域")
        self.dirty_label = QLabel("无未保存修改")
        self.dirty_label.setObjectName("SaveBadge")
        heading.addWidget(self.context_label, 1)
        heading.addWidget(self.dirty_label)
        root.addLayout(heading)

        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        left.setMinimumWidth(180)
        left.setMaximumWidth(250)
        left_box = QVBoxLayout(left)
        left_box.addWidget(QLabel("已保存的天然气组成"))
        self.list_widget = QListWidget()
        self.list_widget.currentRowChanged.connect(self._select_row)
        left_box.addWidget(self.list_widget, 1)
        row = QHBoxLayout()
        self.new_button = _button("新建组成", self.new_composition)
        self.copy_button = _button("复制组成", self.copy_composition)
        row.addWidget(self.new_button)
        row.addWidget(self.copy_button)
        left_box.addLayout(row)
        self.cleanup_button=_button('核查并清理重复组成',self.cleanup_duplicates)
        left_box.addWidget(self.cleanup_button)
        split.addWidget(left)

        right = QWidget()
        right_box = QVBoxLayout(right)
        right_box.setContentsMargins(0, 0, 0, 0)
        right_box.setSpacing(6)

        form_host = QWidget()
        form_host.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        form_box = QVBoxLayout(form_host)
        form_box.setContentsMargins(6, 6, 6, 6)
        form_box.setSpacing(6)
        basic = QGroupBox("基本信息")
        basic_form = QFormLayout(basic)
        self.name_edit = QLineEdit()
        self.period_edit = QLineEdit()
        self.source_edit = QLineEdit()
        self.notes_edit = QLineEdit()
        basic_form.addRow("组成名称", self.name_edit)
        basic_form.addRow("采样日期或代表时段（选填）", self.period_edit)
        basic_form.addRow("数据来源（选填）", self.source_edit)
        basic_form.addRow("备注（选填）", self.notes_edit)
        form_box.addWidget(basic)

        self.components_group = QGroupBox("组分输入（按代号、名称、含量和单位录入）")
        component_box = QVBoxLayout(self.components_group)
        component_box.setContentsMargins(4, 4, 4, 4)
        self.component_grid_widget = _ResponsiveComponentGrid()
        component_box.addWidget(self.component_grid_widget)
        self._build_component_grid()
        form_box.addWidget(self.components_group)

        self.c6_group = QGroupBox("C6+样品资料")
        c6_form = QFormLayout(self.c6_group)
        self.c6_mass = QLineEdit()
        self.c6_source = QLineEdit()
        c6_form.addRow("平均摩尔质量（g/mol）", self.c6_mass)
        c6_form.addRow("数据来源或说明", self.c6_source)
        self.c6_group.setVisible(False)
        form_box.addWidget(self.c6_group)

        self.total_group = QGroupBox("合计与归一化")
        total_box = QVBoxLayout(self.total_group)
        total_box.setContentsMargins(8, 5, 8, 6)
        total_box.setSpacing(4)
        self.total_label = QLabel("当前合计：0.0000 mol%")
        self.difference_label = QLabel("与100%的差值：-100.0000%")
        self.total_state = QLabel("尚未输入组成")
        self.total_state.setObjectName("Notice")
        total_summary = QHBoxLayout()
        total_summary.setSpacing(16)
        total_summary.addWidget(self.total_label)
        total_summary.addWidget(self.difference_label)
        total_summary.addWidget(self.total_state, 1)
        total_box.addLayout(total_summary)
        normalize_row = QHBoxLayout()
        self.normalize_button = _button("归一化", self.normalize)
        self.undo_button = _button("撤销归一化", self.undo_normalization)
        self.clear_button = _button("清空", self.clear_components)
        self.properties_button = _button("查看物性", self.show_properties)
        self.import_report_button = _button("导入气质报告", self.import_gas_report)
        self.report_trace_button = _button("查看报告依据", self.show_gas_report_trace)
        normalize_row.addWidget(self.normalize_button)
        normalize_row.addWidget(self.undo_button)
        normalize_row.addWidget(self.clear_button)
        normalize_row.addWidget(self.import_report_button)
        normalize_row.addWidget(self.report_trace_button)
        normalize_row.addStretch()
        normalize_row.addWidget(self.properties_button)
        total_box.addLayout(normalize_row)
        stations = QGroupBox("适用井站")
        station_box = QVBoxLayout(stations)
        self.all_stations = QCheckBox("当前区域全部井站")
        self.all_stations.toggled.connect(self._all_stations_changed)
        self.station_list = QListWidget()
        self.station_list.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        self.station_list.itemSelectionChanged.connect(self._mark_dirty)
        station_box.addWidget(self.all_stations)
        station_box.addWidget(self.station_list)
        form_box.addWidget(stations)

        actions = QHBoxLayout()
        self.save_button = _button("保存组成", self.save)
        self.cancel_button = _button("取消", self.cancel)
        actions.addWidget(self.save_button)
        actions.addWidget(self.cancel_button)
        actions.addStretch()
        form_box.addStretch()

        self.content_scroll = QScrollArea()
        self.content_scroll.setWidgetResizable(True)
        self.content_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content_scroll.setWidget(form_host)
        right_box.addWidget(self.content_scroll, 1)
        right_box.addWidget(self.total_group)
        right_box.addLayout(actions)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 4)
        split.setSizes((190, 760))
        root.addWidget(split, 1)

        for edit in (self.name_edit, self.period_edit, self.source_edit, self.notes_edit, self.c6_mass, self.c6_source):
            edit.textChanged.connect(self._mark_dirty)
        self.refresh_context(force=True)

    def _build_component_grid(self):
        metrics = QFontMetrics(self.font())
        # All editor units use the same logical columns.  Derive the two text
        # columns once from the longest library values so that a long name can
        # never move the editor in only one row.
        self.component_code_column_width = max(
            36, max(metrics.horizontalAdvance(code) for code in COMPONENT_CODES) + 10
        )
        self.component_name_column_width = max(
            72, max(metrics.horizontalAdvance(_PROPERTIES[code].name_zh) for code in COMPONENT_CODES) + 12
        )
        self.component_input_column_width = 110
        self.component_unit_column_width = max(36, metrics.horizontalAdvance("mol%") + 8)
        previous_edit = None
        for code in COMPONENT_CODES:
            entry = _PROPERTIES[code]
            unit = QWidget()
            unit.setObjectName("CompositionInputUnit")
            unit.setMinimumHeight(48)
            unit.setMinimumWidth(self.component_code_column_width+self.component_name_column_width+
                                 self.component_input_column_width+self.component_unit_column_width+22)
            unit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            unit_grid = QGridLayout(unit)
            unit_grid.setContentsMargins(2, 4, 2, 4)
            unit_grid.setHorizontalSpacing(6)
            unit_grid.setVerticalSpacing(2)
            unit_grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            code_label = QLabel(code)
            code_label.setFixedWidth(self.component_code_column_width)
            code_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            name_label = QLabel(entry.name_zh)
            name_label.setFixedWidth(self.component_name_column_width)
            name_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            edit = QLineEdit()
            edit.setFixedWidth(self.component_input_column_width)
            error = QLabel("")
            error.setObjectName("FieldError")
            error.setWordWrap(True)
            error.setVisible(False)
            edit.textChanged.connect(lambda _=None, c=code: self._component_changed(c))
            unit_label = QLabel("mol%")
            unit_label.setFixedWidth(self.component_unit_column_width)
            unit_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            unit_grid.addWidget(code_label, 0, 0)
            unit_grid.addWidget(name_label, 0, 1)
            unit_grid.addWidget(edit, 0, 2)
            unit_grid.addWidget(unit_label, 0, 3)
            unit_grid.addWidget(error, 1, 0, 1, 4)
            for column, width in enumerate((
                self.component_code_column_width,
                self.component_name_column_width,
                self.component_input_column_width,
                self.component_unit_column_width,
            )):
                unit_grid.setColumnMinimumWidth(column, width)
                unit_grid.setColumnStretch(column, 0)
            self.inputs[code] = edit
            self.errors[code] = error
            self.component_code_labels[code] = code_label
            self.component_name_labels[code] = name_label
            self.component_unit_labels[code] = unit_label
            self.component_grid_widget.add_component(unit)
            if previous_edit is not None:
                QWidget.setTabOrder(previous_edit, edit)
            previous_edit = edit

    def _set_component_error(self, code, text):
        label = self.errors[code]
        label.setText(text)
        label.setVisible(bool(text))

    @property
    def dirty(self):
        return self._saved_signature is not None and self._signature() != self._saved_signature

    def _signature(self):
        return (
            self.name_edit.text(), self.period_edit.text(), self.source_edit.text(), self.notes_edit.text(),
            tuple((code, self.inputs[code].text()) for code in COMPONENT_CODES),
            self.c6_mass.text(), self.c6_source.text(), self._normalized,
            self.all_stations.isChecked(), tuple(sorted(
                item.data(Qt.ItemDataRole.UserRole) for item in self.station_list.selectedItems()
            )), self._context, repr(self._pending_pdf),
        )

    def _set_saved(self):
        self._saved_signature = self._signature()
        self._refresh_dirty()

    def _refresh_dirty(self):
        dirty = self.dirty
        self.dirty_label.setText("有未保存修改" if dirty else "无未保存修改")
        self.save_button.setEnabled(bool(self._context) and dirty and not self._saving)
        self.save_button.setText("保存修改" if self.current is not None else "保存组成")

    def _mark_dirty(self, *_):
        if self._loading:
            return
        self._refresh_dirty()
        self.region_page._refresh_header()
        self.host.refresh()

    def _parse_value(self, code, *, show_error=True):
        raw = self.inputs[code].text().strip()
        if not raw:
            if show_error:
                self._set_component_error(code, "")
            return None
        try:
            value = float(raw)
        except ValueError:
            if show_error:
                self._set_component_error(code, "请输入0到100之间的数值。")
            return "invalid"
        if not (0.0 <= value <= 100.0) or value != value or abs(value) == float("inf"):
            if show_error:
                self._set_component_error(code, "请输入0到100之间的有限数值。")
            return "invalid"
        if show_error:
            self._set_component_error(code, "")
        return value

    def _component_changed(self, code):
        if self._loading:
            return
        if self._normalized:
            # Any manual edit ends the prior normalization action; the currently
            # visible values become ordinary user input.
            self._normalized = False
            self._normalization_source = None
        self._parse_value(code)
        if code == "C6+":
            value = self._parse_value(code, show_error=False)
            self.c6_group.setVisible(isinstance(value, float) and value > 0.0)
        self._update_total()
        self._mark_dirty()

    def _values(self):
        result = {}
        invalid = []
        for code in COMPONENT_CODES:
            value = self._parse_value(code)
            if value == "invalid":
                invalid.append(code)
            else:
                result[code] = value
        if invalid:
            raise M1UiError("composition_invalid", "组分输入", "请检查标红的组分数值", "输入0到100之间的数值。")
        return result

    def _update_total(self):
        values = [self._parse_value(code, show_error=False) for code in COMPONENT_CODES]
        if any(value == "invalid" for value in values):
            self.total_state.setText("请检查组分输入")
            self.normalize_button.setEnabled(self.name_edit.isEnabled() and not self.host.session.readonly)
            self.undo_button.setEnabled(self._normalization_source is not None)
            return
        total = sum(value or 0.0 for value in values)
        self.total_label.setText(f"当前合计：{total:.4f} mol%")
        self.difference_label.setText(f"与100%的差值：{total - 100.0:+.4f}%")
        if total == 0.0:
            state = "尚未输入组成"
        elif abs(total - 100.0) <= 1.0e-8:
            state = "合计为100%"
        elif 98.0 <= total <= 102.0:
            state = "合计接近100%，可以归一化"
        else:
            state = "合计偏差较大，请检查是否漏填组分"
        self.total_state.setText(state)
        self.normalize_button.setEnabled(self.name_edit.isEnabled() and not self.host.session.readonly)
        self.undo_button.setEnabled(self._normalization_source is not None)

    def normalize(self, *, confirm=True):
        try:
            values = self._values()
        except M1UiError as error:
            self._notify(error.message, error.code)
            return False
        total = sum(value or 0.0 for value in values.values())
        if total == 0.0:
            self._notify("组分全空或合计为0，无法归一化；请填写有效组分。", "normalization_range")
            return False
        if confirm:
            reply = QMessageBox.question(
                self, "归一化", f"当前合计为{total:.4f}%，归一化后各组分将按比例调整至100%。",
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if reply != QMessageBox.StandardButton.Ok:
                return False
        self._normalization_source = {code: self.inputs[code].text() for code in COMPONENT_CODES}
        self._loading = True
        try:
            for code in COMPONENT_CODES:
                value = (values[code] or 0.0) * 100.0 / total
                self.inputs[code].setText(f"{value:.12g}" if value else "")
        finally:
            self._loading = False
        self._normalized = True
        self._update_total()
        self._mark_dirty()
        return True

    def undo_normalization(self):
        if self._normalization_source is None:
            return False
        source = self._normalization_source
        self._loading = True
        try:
            for code, value in source.items():
                self.inputs[code].setText(value)
        finally:
            self._loading = False
        self._normalization_source = None
        self._normalized = False
        self._update_total()
        self._mark_dirty()
        return True

    def clear_components(self):
        self._loading = True
        try:
            for edit in self.inputs.values():
                edit.clear()
            self.c6_mass.clear()
            self.c6_source.clear()
        finally:
            self._loading = False
        self._normalization_source = None
        self._normalized = False
        self.c6_group.setVisible(False)
        self._update_total()
        self._mark_dirty()

    def show_properties(self):
        PropertyLibraryDialog(self).exec()

    def _region_context(self):
        region = self.region_page.region
        if region is None or self.host.session.document is None:
            return None
        aggregate = self.region_page.manager.loaded.get((self.host.session.document.workspace_id, region.project.ref))
        if aggregate is None:
            return None
        return (self.host.session.document.workspace_id, aggregate.aggregate_id, aggregate.version)

    def refresh_context(self, *, force=False):
        context = self._region_context()
        if not force and context == self._context:
            return
        if not force and self.dirty and not self._confirm_discard():
            return
        self._context = context
        self.current = None
        self.list_widget.clear()
        self.station_list.clear()
        if context is None:
            self.context_label.setText("请先在“区域与地图”中保存并选择区域")
            self._clear_form()
            self._set_enabled(False)
            return
        _, region_id, region_version = context
        self.context_label.setText("当前区域：" + self.region_page.region.project.payload()["project_name"])
        try:
            stations = self.manager.stations(region_id, region_version)
            for station_id, station_name in stations:
                item = QListWidgetItem(station_name)
                item.setData(Qt.ItemDataRole.UserRole, station_id)
                self.station_list.addItem(item)
            for record in self.manager.list(region_id, region_version):
                text = record.name + (f" · {record.sample_period}" if record.sample_period else "")
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, (record.composition_id, record.version))
                self.list_widget.addItem(item)
            self._set_enabled(bool(stations))
            self._clear_form()
            if not stations:
                self._notify("当前区域尚无井站，请先在“井站管理”中添加井站。", "stations_missing")
        except (OSError, ValueError) as error:
            self._notify("天然气组成暂时无法读取，请检查当前项目资料。", getattr(error, "code", "composition_read_failed"))
            self._clear_form()
            self._set_enabled(False)

    def _set_enabled(self, enabled):
        self.import_report_button.setEnabled(enabled and not self.host.session.readonly)
        self.report_trace_button.setEnabled(enabled)
        self.new_button.setEnabled(enabled)
        self.copy_button.setEnabled(enabled and self.current is not None)
        for widget in (self.name_edit, self.period_edit, self.source_edit, self.notes_edit, self.c6_mass, self.c6_source,
                       self.station_list, self.all_stations, self.clear_button):
            widget.setEnabled(enabled)
        for edit in self.inputs.values():
            edit.setEnabled(enabled)
        self.normalize_button.setEnabled(enabled and not self.host.session.readonly)
        self._refresh_dirty()

    def _clear_form(self):
        self._pending_pdf = None
        self._loading = True
        try:
            for edit in (self.name_edit, self.period_edit, self.source_edit, self.notes_edit, self.c6_mass, self.c6_source):
                edit.clear()
            for edit in self.inputs.values():
                edit.clear()
            for label in self.errors.values():
                label.clear()
            self.all_stations.setChecked(False)
            self.station_list.clearSelection()
        finally:
            self._loading = False
        self.current = None
        self._normalization_source = None
        self._normalized = False
        self.c6_group.setVisible(False)
        self._saved_signature = self._signature()
        self._update_total()
        self._refresh_dirty()

    def new_composition(self):
        if self.dirty and not self._confirm_discard():
            return False
        self.list_widget.clearSelection()
        self._clear_form()
        self.name_edit.setFocus()
        return True

    def copy_composition(self):
        if self.current is None:
            return False
        if self.dirty and not self._confirm_discard():
            return False
        name = self.name_edit.text().strip() + "（副本）"
        self.current = None
        self.list_widget.clearSelection()
        self.name_edit.setText(name)
        self._saved_signature = None
        # A new copied form starts dirty against an empty identity.
        self._saved_signature = ("__new__",)
        self._refresh_dirty()
        return True

    def _select_row(self, row):
        if self._loading or row < 0:
            return
        if self.dirty and not self._confirm_discard():
            self._loading = True
            try:
                for index in range(self.list_widget.count()):
                    data = self.list_widget.item(index).data(Qt.ItemDataRole.UserRole)
                    if self.current and data == (self.current.composition_id, self.current.version):
                        self.list_widget.setCurrentRow(index)
                        break
            finally:
                self._loading = False
            return
        composition_id, version = self.list_widget.item(row).data(Qt.ItemDataRole.UserRole)
        try:
            self._load(self.manager.get(composition_id, version))
        except (OSError, ValueError):
            self._notify("天然气组成无法打开，请检查当前项目资料。", "composition_open_failed")

    def _load(self, record):
        self._pending_pdf = None
        self._loading = True
        self.current = record
        try:
            self.name_edit.setText(record.name)
            self.period_edit.setText(record.sample_period or "")
            self.source_edit.setText(record.data_source or "")
            self.notes_edit.setText(record.notes or "")
            for code in COMPONENT_CODES:
                raw = record.raw_mol_percent[code]
                adopted = record.adopted_mol_percent[code]
                value = adopted if record.normalized else raw
                self.inputs[code].setText("" if value in (None, 0.0) else f"{value:.12g}")
            self.c6_mass.setText("" if record.c6_plus_molar_mass_g_mol is None else f"{record.c6_plus_molar_mass_g_mol:.12g}")
            self.c6_source.setText(record.c6_plus_source or "")
            self.all_stations.setChecked(record.station_scope == "all_region")
            for index in range(self.station_list.count()):
                item = self.station_list.item(index)
                item.setSelected(item.data(Qt.ItemDataRole.UserRole) in record.station_ids)
            self._normalized = record.normalized
            self._normalization_source = {
                code: "" if record.raw_mol_percent[code] in (None, 0.0) else f"{record.raw_mol_percent[code]:.12g}"
                for code in COMPONENT_CODES
            } if record.normalized else None
            self.c6_group.setVisible(record.adopted_mol_percent["C6+"] > 0.0)
        finally:
            self._loading = False
        self._update_total()
        self._set_saved()
        self.copy_button.setEnabled(True)

    def _all_stations_changed(self, checked):
        if self._loading:
            return
        self.station_list.setEnabled(not checked)
        if checked:
            self._loading = True
            try:
                for index in range(self.station_list.count()):
                    self.station_list.item(index).setSelected(True)
            finally:
                self._loading = False
        self._mark_dirty()

    def _confirm_discard(self):
        detail = self.change_details()
        box = QMessageBox(self)
        box.setWindowTitle("未保存修改")
        box.setText("天然气组成尚未保存：\n" + detail["subject"] + "：" + "、".join(detail["fields"]))
        save = box.addButton("保存并继续", QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton("放弃修改", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is save:
            return self.save() in {"saved", "no_change"}
        if box.clickedButton() is discard:
            self.cancel()
            return True
        return False

    def change_details(self):
        current = self._signature()
        saved = self._saved_signature
        comparable = saved is not None and len(saved)==len(current)
        fields = []
        if not comparable or current[0] != saved[0]: fields.append("组成名称")
        if not comparable or current[1] != saved[1]: fields.append("采样日期或代表时段")
        if not comparable or current[2] != saved[2]: fields.append("数据来源")
        if not comparable or current[3] != saved[3]: fields.append("备注")
        if not comparable or current[4:8] != saved[4:8]: fields.append("天然气组成")
        if not comparable or current[8:10] != saved[8:10]: fields.append("适用井站")
        subject = self.name_edit.text().strip() or (self.current.name if self.current is not None else "新建组成")
        return {"section": "天然气组成", "subject": subject, "fields": fields or ["组成内容"]}

    def guard(self):
        return not self.dirty or self._confirm_discard()

    def cancel(self):
        if self.current is not None:
            self._load(self.current)
        else:
            self._clear_form()

    def save(self):
        if self._saving:
            return "busy"
        if not self.dirty:
            self._notify("内容没有变化，无需保存。", "no_change")
            return "no_change"
        if self._context is None:
            self._notify("请先选择已保存区域。", "region_missing")
            return "failed"
        if not self.name_edit.text().strip():
            self._notify("请填写组成名称。", "name_missing")
            self.name_edit.setFocus()
            return "failed"
        try:
            visible = self._values()
            adopted = {code: visible[code] or 0.0 for code in COMPONENT_CODES}
            if self._normalized and self._normalization_source is not None:
                raw = {}
                for code in COMPONENT_CODES:
                    text = self._normalization_source[code].strip()
                    raw[code] = None if not text else float(text)
            else:
                raw = {code: visible[code] for code in COMPONENT_CODES}
            total = sum(adopted.values())
            if abs(total - 100.0) > 1.0e-8:
                raise M1UiError("sum_invalid", "当前合计", "当前合计必须为100%，请检查或主动归一化", "检查组分。")
            c6_mass = None
            if adopted["C6+"] > 0.0:
                try:
                    c6_mass = float(self.c6_mass.text().strip())
                except ValueError as error:
                    raise M1UiError("c6_mass_missing", "C6+平均摩尔质量", "请填写C6+平均摩尔质量。", "填写样品数据。") from error
                if not math.isfinite(c6_mass) or c6_mass <= 0.0:
                    raise M1UiError("c6_mass_invalid", "C6+平均摩尔质量", "C6+平均摩尔质量必须为正数。", "填写样品数据。")
                if not self.c6_source.text().strip():
                    raise M1UiError("c6_source_missing", "C6+数据来源", "请填写C6+数据来源或说明。", "填写样品数据。")
            selected = tuple(item.data(Qt.ItemDataRole.UserRole) for item in self.station_list.selectedItems())
            if not selected:
                raise M1UiError("station_missing", "适用井站", "请选择至少一个适用井站。", "选择井站。")
            if self.current is not None and self.current.state == "used":
                box = QMessageBox(self)
                box.setWindowTitle("保存天然气组成")
                box.setText("该组成已经用于计算，本次修改将另存，不影响原有计算结果。")
                proceed = box.addButton("继续保存", QMessageBox.ButtonRole.AcceptRole)
                box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
                box.exec()
                if box.clickedButton() is not proceed:
                    return "cancelled"
            _, region_id, region_version = self._context
            values = dict(
                region_id=region_id, region_version=region_version, name=self.name_edit.text(),
                sample_period=self.period_edit.text(), data_source=self.source_edit.text(), notes=self.notes_edit.text(),
                raw_mol_percent=raw, adopted_mol_percent=adopted, normalized=self._normalized,
                c6_plus_molar_mass_g_mol=c6_mass, c6_plus_source=self.c6_source.text(),
                station_scope="all_region" if self.all_stations.isChecked() else "selected", station_ids=selected,
            )
            if self.current is not None:
                values.update(composition_id=self.current.composition_id, version=self.current.version, expected_etag=self.current.etag)
            report_evidence = self.report_save_evidence(selected, adopted)
            if report_evidence is not None:
                values['report_evidence'] = report_evidence
            self._saving = True
            self._refresh_dirty()
            # Compare adopted physical contents, never dates, record order or names.
            previous = {sid: self.manager.current(region_id, region_version, sid)
                        for sid in selected}
            saved = self.manager.save(**values)
        except (OSError, ValueError) as error:
            self._notify(getattr(error, "message", str(error)) or "天然气组成保存失败，请检查后重试。", getattr(error, "code", "composition_save_failed"))
            return "failed"
        finally:
            self._saving = False
            self._refresh_dirty()
        self.current = saved
        self._load(saved)
        self._reload_list(select=(saved.composition_id, saved.version))
        self._notify("天然气组成已保存。" + ("报告原文状态与参比条件已保留；相同组分复用已有记录。若组分改变，原扩散、火灾爆炸及风险结果仅供历史追溯，需按当前气质重新计算；不会自动计算。" if report_evidence is not None else ""), "composition_saved", level=1)
        self._show_composition_recommendation(saved, previous)
        return "saved"

    def _show_composition_recommendation(self, saved, previous):
        from .model_advice import composition_advice, composition_changed, composition_notice
        # Only called after the existing save/read-back has succeeded.
        result = composition_advice(saved)
        if result['heavy'] and any(composition_changed(previous.get(sid), saved)
                                   for sid in saved.station_ids):
            dialog = QMessageBox(self)
            dialog.setWindowTitle('天然气组成提示')
            dialog.setIcon(QMessageBox.Icon.Information)
            dialog.setText(composition_notice(result))
            dialog.addButton('知道了', QMessageBox.ButtonRole.AcceptRole)
            dialog.exec()

    def cleanup_duplicates(self):
        if self.dirty:
            self._notify('请先保存或取消当前编辑，再核查重复组成。','composition_cleanup',level=1)
            return
        try:report=self.manager.clean_duplicates()
        except (ValueError,OSError) as error:
            self._notify(str(error),'composition_cleanup',level=1);return
        self._reload_list()
        self._notify(f"已清理{len(report['candidates'])}条无引用重复组成；保留{len(report['protected_records'])}条当前或历史引用记录。清理前内容已写入项目审计文件。",'composition_cleanup',level=1)

    def _reload_list(self, *, select=None):
        if self._context is None:
            return
        _, region_id, region_version = self._context
        self._loading = True
        try:
            self.list_widget.clear()
            selected_row = -1
            for row, record in enumerate(self.manager.list(region_id, region_version)):
                item = QListWidgetItem(record.name + (f" · {record.sample_period}" if record.sample_period else ""))
                identity = (record.composition_id, record.version)
                item.setData(Qt.ItemDataRole.UserRole, identity)
                self.list_widget.addItem(item)
                if identity == select:
                    selected_row = row
            if selected_row >= 0:
                self.list_widget.setCurrentRow(selected_row)
        finally:
            self._loading = False

    def _notify(self, text, code, *, level=2):
        self.host.session.notify(level, code, text)
        self.host.refresh()


__all__ = ["GasCompositionPage", "PropertyLibraryDialog"]
