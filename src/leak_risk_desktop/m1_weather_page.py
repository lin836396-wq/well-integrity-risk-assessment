"""User-facing weather and joint wind-condition editor."""
from __future__ import annotations

from pathlib import Path
import csv
import io
import math
import zipfile
import xml.etree.ElementTree as ET

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QFileDialog,
    QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QScrollArea,
    QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from modules.module1_basic_data.weather_data import (
    COMPASS_16, STABILITIES, JointWindCondition, RepresentativeWind,
)
from .m1_region import M1UiError
from .m1_weather import WeatherManager
from .visual_theme import theme_colors


TABLE_HEADERS = (
    "风况名称", "来风方向或扇区", "来风方向角（°）", "风速下限（m/s）",
    "风速上限（m/s）", "代表风速（m/s）", "大气稳定度", "发生频率（%）",
    "静风", "备注",
)
IMPORT_HEADERS = TABLE_HEADERS[1:]
STABILITY_TEXT = {
    "A": "A：强不稳定", "B": "B：不稳定", "C": "C：弱不稳定",
    "D": "D：中性", "E": "E：稳定", "F": "F：强稳定",
}


def _button(text, callback=None):
    result = QPushButton(text)
    if callback is not None:
        result.clicked.connect(callback)
    return result


def _xlsx_rows(path: Path, *, percent_text=False) -> list[list[str]]:
    """Read visible values from the first XLSX worksheet without a new dependency."""
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    with zipfile.ZipFile(path) as archive:
        percent_styles = set()
        if percent_text and 'xl/styles.xml' in archive.namelist():
            styles = ET.fromstring(archive.read('xl/styles.xml'))
            formats = {int(n.attrib['numFmtId']): n.attrib['formatCode']
                       for n in styles.findall(ns+'numFmts/'+ns+'numFmt')}
            for index, style in enumerate(styles.findall(ns+'cellXfs/'+ns+'xf')):
                number_format = int(style.attrib.get('numFmtId', '0'))
                if number_format in (9, 10) or '%' in formats.get(number_format, ''):
                    percent_styles.add(index)
        shared = []
        if "xl/sharedStrings.xml" in archive.namelist():
            root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            for node in root.findall(ns + "si"):
                shared.append("".join(text.text or "" for text in node.iter(ns + "t")))
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        first = workbook.find(ns + "sheets")[0]
        rid = first.attrib[rel_ns + "id"]
        rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        target = next(item.attrib["Target"] for item in rels if item.attrib["Id"] == rid)
        sheet_path = "xl/" + target.lstrip("/").removeprefix("xl/")
        sheet = ET.fromstring(archive.read(sheet_path))
        rows = []
        for row in sheet.iter(ns + "row"):
            values = []
            for cell in row.findall(ns + "c"):
                ref = cell.attrib.get("r", "A1")
                letters = "".join(char for char in ref if char.isalpha())
                column = 0
                for char in letters:
                    column = column * 26 + ord(char.upper()) - 64
                while len(values) < column - 1:
                    values.append("")
                value_node = cell.find(ns + "v")
                value = "" if value_node is None else value_node.text or ""
                if cell.attrib.get("t") == "s" and value:
                    value = shared[int(value)]
                elif cell.attrib.get("t") == "inlineStr":
                    inline = cell.find(ns + "is")
                    value = "" if inline is None else "".join(item.text or "" for item in inline.iter(ns + "t"))
                elif value and int(cell.attrib.get('s', '0')) in percent_styles:
                    value = f'{float(value)*100:.15g}%'
                values.append(value)
            rows.append(values)
        return rows


def read_import_rows(path: str | Path) -> list[list[str]]:
    path = Path(path)
    if path.suffix.lower() == ".csv":
        text = path.read_text(encoding="utf-8-sig")
        return list(csv.reader(io.StringIO(text)))
    if path.suffix.lower() == ".xlsx":
        return _xlsx_rows(path)
    raise ValueError("仅支持CSV或Excel（.xlsx）表格。")


class WindRoseWidget(QWidget):
    """Small Qt-only meteorological wind-rose preview."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(330, 330)
        self.rows: tuple[JointWindCondition, ...] = ()

    def set_rows(self, rows):
        self.rows = tuple(rows)
        self.update()

    def on_visual_theme_changed(self, _theme):
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        theme = theme_colors()
        painter.fillRect(self.rect(), QColor(theme["panel"]))
        side = min(self.width() - 120, self.height() - 36)
        radius = max(40.0, side / 2.0)
        center_x, center_y = radius + 20.0, self.height() / 2.0
        painter.setPen(QPen(QColor(theme["border"]), 1))
        for fraction in (0.25, 0.5, 0.75, 1.0):
            r = radius * fraction
            painter.drawEllipse(QRectF(center_x-r, center_y-r, 2*r, 2*r))
        for angle in range(0, 360, 45):
            rad = math.radians(angle)
            painter.drawLine(int(center_x), int(center_y), int(center_x+radius*math.sin(rad)), int(center_y-radius*math.cos(rad)))
        painter.setPen(QColor(theme["text"]))
        for text, dx, dy in (("北", 0, -radius-7), ("东", radius+8, 4), ("南", 0, radius+18), ("西", -radius-18, 4)):
            painter.drawText(int(center_x+dx-6), int(center_y+dy), text)
        maximum = max((row.frequency_percent for row in self.rows), default=0.0) or 1.0
        colors = (QColor("#2a9d8f"), QColor("#e9c46a"), QColor("#f4a261"), QColor("#e76f51"))
        for row in self.rows:
            color = colors[min(int(row.representative_speed_m_s // 2), len(colors)-1)]
            painter.setBrush(color)
            painter.setPen(QPen(color.darker(120), 1))
            if row.calm or row.direction_deg is None:
                r = max(4.0, radius * row.frequency_percent / maximum * 0.15)
                painter.drawEllipse(QRectF(center_x-r, center_y-r, 2*r, 2*r))
            else:
                r = radius * row.frequency_percent / maximum
                rect = QRectF(center_x-r, center_y-r, 2*r, 2*r)
                qt_center = 90.0 - row.direction_deg
                painter.drawPie(rect, int((qt_center-9.0)*16), int(18.0*16))
        painter.setPen(QColor(theme["text"]))
        x = center_x + radius + 25
        painter.drawText(int(x), 35, "代表风速")
        for index, text in enumerate(("0–<2 m/s", "2–<4 m/s", "4–<6 m/s", "≥6 m/s")):
            y = 58 + index * 25
            painter.fillRect(int(x), y-11, 15, 15, colors[index])
            painter.drawText(int(x+21), y+1, text)
        if not self.rows:
            painter.setPen(QColor(theme["muted"]))
            painter.drawText(QRectF(10, 10, self.width()-20, self.height()-20), Qt.AlignmentFlag.AlignCenter, "录入风况后显示风玫瑰")


class WeatherPage(QWidget):
    def __init__(self, host, region_page):
        super().__init__()
        self.host = host
        self.region_page = region_page
        self.manager = WeatherManager(host.session)
        self.current = None
        self._context = None
        self._loading = False
        self._saving = False
        self._saved_signature = None
        self._angle_sync = False

        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.context_label = QLabel("请先保存至少一个区域")
        self.dirty_label = QLabel("无未保存修改")
        self.dirty_label.setObjectName("SaveBadge")
        top.addWidget(self.context_label, 1)
        top.addWidget(self.dirty_label)
        root.addLayout(top)

        current_box = QGroupBox("当前区域固定气象")
        current_row = QHBoxLayout(current_box)
        self.current_weather_label = QLabel("尚未确认")
        self.current_weather_label.setWordWrap(True)
        self.current_weather_button = _button("设为当前区域气象", self.set_current_weather)
        self.current_weather_button.setToolTip("新计算自动采用；历史计算结果仍保留原气象输入。")
        current_row.addWidget(self.current_weather_label, 1)
        current_row.addWidget(self.current_weather_button)
        root.addWidget(current_box)

        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget(); left_box = QVBoxLayout(left)
        left_box.addWidget(QLabel("已保存的气象资料"))
        self.list_widget = QListWidget()
        self.list_widget.currentRowChanged.connect(self._select_row)
        left_box.addWidget(self.list_widget, 1)
        buttons = QHBoxLayout()
        self.new_button = _button("新建资料", self.new_weather)
        self.copy_button = _button("复制资料", self.copy_weather)
        buttons.addWidget(self.new_button); buttons.addWidget(self.copy_button)
        left_box.addLayout(buttons)
        split.addWidget(left)

        form_host = QWidget(); form_box = QVBoxLayout(form_host)
        basic = QGroupBox("基本信息"); basic_form = QFormLayout(basic)
        self.name_edit = QLineEdit()
        self.height_edit = QLineEdit()
        self.temperature_edit = QLineEdit()
        self.pressure_edit = QLineEdit()
        basic_form.addRow("气象资料名称", self.name_edit)
        basic_form.addRow("风速测量高度（m）", self.height_edit)
        basic_form.addRow("环境温度（℃）", self.temperature_edit)
        basic_form.addRow("环境绝对压力（kPa）", self.pressure_edit)
        form_box.addWidget(basic)

        self.description_group = QGroupBox("资料说明（选填）")
        self.description_group.setCheckable(True)
        description_group_box = QVBoxLayout(self.description_group)
        self.description_content = QWidget()
        description = QFormLayout(self.description_content)
        self.station_name_edit = QLineEdit(); self.station_location_edit = QLineEdit()
        self.start_date_edit = QLineEdit(); self.end_date_edit = QLineEdit()
        self.source_edit = QLineEdit(); self.notes_edit = QLineEdit()
        description.addRow("气象站名称", self.station_name_edit)
        description.addRow("气象站位置", self.station_location_edit)
        description.addRow("统计开始日期", self.start_date_edit)
        description.addRow("统计结束日期", self.end_date_edit)
        description.addRow("数据来源", self.source_edit)
        description.addRow("备注", self.notes_edit)
        description_group_box.addWidget(self.description_content)
        self.description_group.toggled.connect(self.description_content.setVisible)
        self.description_group.setChecked(False)
        self.description_content.setVisible(False)
        form_box.addWidget(self.description_group)

        mode_group = QGroupBox("录入方式"); mode_row = QHBoxLayout(mode_group)
        self.mode_combo = QComboBox(); self.mode_combo.addItem("代表风况", "representative"); self.mode_combo.addItem("风玫瑰数据", "wind_rose")
        mode_row.addWidget(QLabel("选择方式")); mode_row.addWidget(self.mode_combo); mode_row.addStretch(1)
        form_box.addWidget(mode_group)

        self.representative_group = QGroupBox("代表风况")
        representative = QFormLayout(self.representative_group)
        self.direction_combo = QComboBox()
        for code, angle, name in COMPASS_16:
            self.direction_combo.addItem(f"{code} · {name}", (code, angle, name))
        self.angle_edit = QLineEdit("0")
        self.speed_edit = QLineEdit()
        self.stability_combo = QComboBox()
        for code in STABILITIES: self.stability_combo.addItem(STABILITY_TEXT[code], code)
        self.calm_check = QCheckBox("静风或低风速")
        self.condition_note_edit = QLineEdit()
        self.direction_summary = QLabel("北风，来风方向0°，气体主要向南扩散180°。")
        self.direction_summary.setWordWrap(True); self.direction_summary.setObjectName("Notice")
        self.calm_notice = QLabel("当前扩散模型可能不适用于静风条件，具体计算时需重新确认")
        self.calm_notice.setWordWrap(True); self.calm_notice.setProperty("visualRole", "warning"); self.calm_notice.setVisible(False)
        representative.addRow("来风方向", self.direction_combo)
        representative.addRow("来风方向角（°）", self.angle_edit)
        representative.addRow("代表风速（m/s）", self.speed_edit)
        representative.addRow("大气稳定度", self.stability_combo)
        representative.addRow("风速状态", self.calm_check)
        representative.addRow("代表季节或工况说明（选填）", self.condition_note_edit)
        representative.addRow("方向说明", self.direction_summary)
        representative.addRow("适用性提示", self.calm_notice)
        form_box.addWidget(self.representative_group)

        self.rose_group = QGroupBox("风玫瑰联合风况")
        rose_box = QVBoxLayout(self.rose_group)
        rose_note = QLabel("场景仅采用明确选定一行的风向和代表风速；风险按全表联合概率加权，稳定度沿用场景。")
        rose_note.setWordWrap(True); rose_box.addWidget(rose_note)
        self.table = QTableWidget(0, len(TABLE_HEADERS)); self.table.setHorizontalHeaderLabels(TABLE_HEADERS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellChanged.connect(self._table_changed)
        rose_box.addWidget(self.table)
        row = QHBoxLayout()
        self.add_button = _button("添加风况", self.add_row)
        self.delete_button = _button("删除风况", self.delete_rows)
        self.duplicate_button = _button("复制风况", self.duplicate_rows)
        self.paste_button = _button("粘贴数据", self.paste_rows)
        self.import_button = _button("导入表格", self.import_dialog)
        self.template_button = _button("下载模板", self.download_template)
        self.clear_button = _button("清空", self.clear_rows)
        for button in (self.add_button, self.delete_button, self.duplicate_button, self.paste_button, self.import_button, self.template_button, self.clear_button): row.addWidget(button)
        row.addStretch(1); rose_box.addLayout(row)
        self.frequency_label = QLabel("发生频率合计：0.0000%")
        self.frequency_state = QLabel("请录入联合风况")
        self.frequency_state.setProperty("visualRole", "warning")
        rose_box.addWidget(self.frequency_label); rose_box.addWidget(self.frequency_state)
        self.rose_chart = WindRoseWidget(); rose_box.addWidget(self.rose_chart)
        form_box.addWidget(self.rose_group)

        regions = QGroupBox("适用区域"); regions_box = QVBoxLayout(regions)
        self.region_list = QListWidget(); self.region_list.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        regions_box.addWidget(self.region_list); form_box.addWidget(regions)

        actions = QHBoxLayout(); actions.addStretch(1)
        self.save_button = _button("保存资料", self.save)
        self.cancel_button = _button("取消", self.cancel)
        actions.addWidget(self.save_button); actions.addWidget(self.cancel_button); form_box.addLayout(actions)
        form_box.addStretch(1)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(form_host)
        split.addWidget(scroll); split.setStretchFactor(1, 1); split.setSizes((240, 1100))
        root.addWidget(split, 1)

        for edit in (self.name_edit, self.height_edit, self.temperature_edit, self.pressure_edit,
                     self.station_name_edit, self.station_location_edit, self.start_date_edit, self.end_date_edit,
                     self.source_edit, self.notes_edit, self.angle_edit, self.speed_edit, self.condition_note_edit):
            edit.textChanged.connect(self._mark_dirty)
        self.region_list.itemSelectionChanged.connect(self._mark_dirty)
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        self.direction_combo.currentIndexChanged.connect(self._direction_changed)
        self.angle_edit.textChanged.connect(self._angle_changed)
        self.stability_combo.currentIndexChanged.connect(self._mark_dirty)
        self.calm_check.toggled.connect(self._calm_changed)
        self.description_group.toggled.connect(self._mark_dirty)
        self._mode_changed()
        self._clear_form()

    @property
    def dirty(self):
        return self._saved_signature is not None and self._signature() != self._saved_signature

    def _signature(self):
        return (
            self.name_edit.text(), self.height_edit.text(), self.temperature_edit.text(), self.pressure_edit.text(),
            self.station_name_edit.text(), self.station_location_edit.text(), self.start_date_edit.text(),
            self.end_date_edit.text(), self.source_edit.text(), self.notes_edit.text(), self.mode_combo.currentData(),
            self.direction_combo.currentData(), self.angle_edit.text(), self.speed_edit.text(),
            self.stability_combo.currentData(), self.calm_check.isChecked(), self.condition_note_edit.text(),
            tuple(tuple(self.table.item(r, c).text() if self.table.item(r, c) else "" for c in range(1, self.table.columnCount())) for r in range(self.table.rowCount())),
            tuple(sorted(item.data(Qt.ItemDataRole.UserRole) for item in self.region_list.selectedItems())), self._context,
        )

    def _set_saved(self):
        self._saved_signature = self._signature(); self._refresh_dirty()

    def _refresh_dirty(self):
        self.dirty_label.setText("有未保存修改" if self.dirty else "无未保存修改")
        self.save_button.setEnabled(bool(self._context) and self.dirty and not self._saving)
        self.save_button.setText("保存修改" if self.current is not None else "保存资料")

    def _mark_dirty(self, *_):
        if not self._loading:
            self._refresh_dirty(); self.region_page._refresh_header(); self.host.refresh()

    def _mode_changed(self, *_):
        rose = self.mode_combo.currentData() == "wind_rose"
        self.representative_group.setVisible(not rose); self.rose_group.setVisible(rose)
        self._mark_dirty()

    def _direction_changed(self, *_):
        if self._loading or self._angle_sync: return
        self._angle_sync = True
        try: self.angle_edit.setText(f"{self.direction_combo.currentData()[1]:g}")
        finally: self._angle_sync = False
        self._update_direction_summary(); self._mark_dirty()

    def _angle_changed(self, *_):
        if self._loading or self._angle_sync: return
        try:
            angle = float(self.angle_edit.text()) % 360.0
        except ValueError:
            self.direction_summary.setText("请输入0°到小于360°的来风方向角。")
            self._mark_dirty(); return
        index = int(math.floor((angle + 11.25) / 22.5)) % 16
        self._angle_sync = True
        try: self.direction_combo.setCurrentIndex(index)
        finally: self._angle_sync = False
        self._update_direction_summary(angle); self._mark_dirty()

    def _update_direction_summary(self, angle=None):
        data = self.direction_combo.currentData() or COMPASS_16[0]
        if angle is None:
            try: angle = float(self.angle_edit.text()) % 360.0
            except ValueError: angle = data[1]
        self.direction_summary.setText(f"{data[2]}，来风方向{angle:g}°，气体主要向{(angle+180)%360:g}°扩散。")

    def _calm_changed(self, checked):
        self.calm_notice.setVisible(checked); self._mark_dirty()

    def add_row(self, values=None):
        values = list(values or ("N", "0", "0", "2", "1", "D", "0", "否", ""))
        self._loading = True
        try:
            row = self.table.rowCount(); self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(""))
            self.table.item(row, 0).setFlags(self.table.item(row, 0).flags() & ~Qt.ItemFlag.ItemIsEditable)
            for column, value in enumerate(values, start=1): self.table.setItem(row, column, QTableWidgetItem(str(value)))
        finally: self._loading = False
        self._table_changed(); return row

    def delete_rows(self):
        for row in sorted({item.row() for item in self.table.selectedItems()}, reverse=True): self.table.removeRow(row)
        self._table_changed()

    def duplicate_rows(self):
        rows = sorted({item.row() for item in self.table.selectedItems()})
        for row in rows:
            self.add_row([self.table.item(row, c).text() if self.table.item(row, c) else "" for c in range(1, self.table.columnCount())])

    def clear_rows(self):
        self.table.setRowCount(0); self._table_changed()

    def paste_rows(self):
        text = QApplication.clipboard().text()
        if not text.strip(): return False
        rows = [line.split("\t") for line in text.splitlines() if line.strip()]
        return self._load_tabular(rows)

    def import_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入风况表格", "", "表格文件 (*.csv *.xlsx)")
        if not path: return False
        try: return self.import_file(path)
        except (OSError, ValueError, zipfile.BadZipFile) as error:
            self._notify(f"表格导入失败：{error}", "weather_import_failed"); return False

    def import_file(self, path):
        rows=read_import_rows(path)
        if rows and rows[0] and str(rows[0][0]).strip() in {"来风方向或扇区", "来风方向"} and len(rows[0])>=9:
            return self._load_tabular(rows)
        from .wind_rose_risk import parse_wind_rose
        document=parse_wind_rose(path)
        parsed=[[f'{r.wind_direction_deg:g}°',f'{r.wind_direction_deg:g}',
                 str(r.representative_speed_m_s),str(r.representative_speed_m_s),
                 str(r.representative_speed_m_s),'',str(r.joint_probability*100),'否',r.wind_speed_bin]
                for r in document.records]
        result=self._load_tabular(parsed)
        self.mode_combo.setCurrentIndex(self.mode_combo.findData('wind_rose'))
        self.source_edit.setText(Path(path).name)
        return result

    def _load_tabular(self, rows):
        if not rows: raise ValueError("表格没有数据。")
        normalized = [
            cleaned for row in rows
            if any(cleaned := [str(value).strip() for value in row])
        ]
        if normalized[0] and normalized[0][0] in {"来风方向或扇区", "来风方向"}: normalized = normalized[1:]
        if not normalized: raise ValueError("表格没有风况数据。")
        parsed = []
        for number, row in enumerate(normalized, start=2):
            if len(row) < len(IMPORT_HEADERS): row += [""] * (len(IMPORT_HEADERS)-len(row))
            row = row[:len(IMPORT_HEADERS)]
            # Validate before replacing the user's existing table.
            self._condition_from_values(row, number)
            parsed.append(row)
        self.table.setRowCount(0)
        for row in parsed: self.add_row(row)
        return True

    def download_template(self):
        path, _ = QFileDialog.getSaveFileName(self, "下载风况模板", "风玫瑰联合风况模板.csv", "CSV文件 (*.csv)")
        if not path: return False
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream); writer.writerow(IMPORT_HEADERS)
                writer.writerow(("N", "0", "0", "2", "1", "D", "25", "否", "冬季示例"))
            return True
        except OSError:
            self._notify("模板保存失败，请选择可写位置。", "template_write_failed"); return False

    @staticmethod
    def _number(value, row, field, *, allow_blank=False):
        if not value.strip() and allow_blank: return None
        try: number = float(value)
        except ValueError as error: raise M1UiError("row_invalid", field, f"第{row}行的{field}不是有效数字。", "检查该单元格。") from error
        if not math.isfinite(number): raise M1UiError("row_invalid", field, f"第{row}行的{field}不是有限数字。", "检查该单元格。")
        return number

    def _condition_from_values(self, values, row):
        direction, angle, lower, upper, representative, stability, frequency, calm, notes = values
        is_calm = calm.strip().lower() in {"是", "true", "1", "静风"}
        angle_value = self._number(angle, row, "来风方向角", allow_blank=is_calm)
        if angle_value is not None and not 0 <= angle_value < 360: raise M1UiError("row_invalid", "来风方向角", f"第{row}行的来风方向角应在0°到小于360°之间。", "检查角度。")
        lower_value = self._number(lower, row, "风速下限")
        upper_value = self._number(upper, row, "风速上限")
        representative_value = self._number(representative, row, "代表风速")
        frequency_value = self._number(frequency, row, "发生频率")
        if min(lower_value, upper_value, representative_value, frequency_value) < 0: raise M1UiError("row_invalid", "风况", f"第{row}行的风速和发生频率不得为负数。", "检查该行。")
        if stability and stability not in STABILITIES: raise M1UiError("row_invalid", "大气稳定度", f"第{row}行的大气稳定度应为A至F。", "检查该行。")
        try:
            return JointWindCondition(
                direction_label=None if is_calm and not direction else direction or None,
                direction_deg=angle_value, speed_lower_m_s=lower_value, speed_upper_m_s=upper_value,
                representative_speed_m_s=representative_value, stability_class=stability or None,
                frequency_percent=frequency_value, calm=is_calm, notes=notes.strip() or None,
            )
        except ValueError as error:
            raise M1UiError("row_invalid", "联合风况", f"第{row}行：{error}", "检查该行。") from error

    def _rows(self, *, strict=False):
        result = []
        for row in range(self.table.rowCount()):
            values = [self.table.item(row, column).text() if self.table.item(row, column) else "" for column in range(1, self.table.columnCount())]
            try: result.append(self._condition_from_values(values, row+1))
            except M1UiError:
                if strict: raise
        return tuple(result)

    def _table_changed(self, *_):
        if self._loading: return
        rows = self._rows(strict=False)
        self._loading = True
        try:
            for index, condition in enumerate(rows):
                if index < self.table.rowCount(): self.table.item(index, 0).setText(condition.display_name)
        finally: self._loading = False
        total = math.fsum(item.frequency_percent for item in rows)
        self.frequency_label.setText(f"共{len(rows)}组｜联合概率合计：{total/100:.12g}｜发生频率合计：{total:.4f}%")
        if not rows: state = "请录入联合风况"
        elif 99.5 <= total <= 100.5 and len(rows) == self.table.rowCount(): state = "发生频率合计符合保存范围"
        else: state = "发生频率合计应接近100%，请检查数据"
        self.frequency_state.setText(state); self.rose_chart.set_rows(rows); self._mark_dirty()

    def refresh_context(self, *, force=False):
        document = self.host.session.document
        context = None if document is None else document.workspace_id
        if not force and context == self._context: return
        if not force and self.dirty and not self._confirm_discard(): return
        self._context = context; self.current = None; self.list_widget.clear(); self.region_list.clear()
        if context is None:
            self.context_label.setText("请先创建并保存项目"); self._clear_form(); self._set_enabled(False); return
        try:
            regions = self.manager.regions()
            for region in regions:
                item = QListWidgetItem(region.region_name); item.setData(Qt.ItemDataRole.UserRole, (region.region_id, region.region_version)); self.region_list.addItem(item)
            for record in self.manager.list():
                item = QListWidgetItem(record.name); item.setData(Qt.ItemDataRole.UserRole, (record.weather_id, record.version)); self.list_widget.addItem(item)
            self.context_label.setText(f"当前项目：{document.name}｜可选区域：{len(regions)}")
            self._set_enabled(bool(regions)); self._clear_form()
            self._refresh_current_weather(regions)
            if not regions: self._notify("请先在“区域与地图”中保存至少一个区域。", "regions_missing")
        except (OSError, ValueError):
            self.context_label.setText("气象资料暂时无法读取"); self._clear_form(); self._set_enabled(False)

    def _set_enabled(self, enabled):
        self.new_button.setEnabled(enabled); self.copy_button.setEnabled(enabled and self.current is not None)
        for widget in (self.name_edit, self.height_edit, self.temperature_edit, self.pressure_edit, self.mode_combo,
                       self.station_name_edit, self.station_location_edit, self.start_date_edit, self.end_date_edit,
                       self.source_edit, self.notes_edit, self.region_list, self.cancel_button): widget.setEnabled(enabled)
        self._refresh_dirty()

    def _refresh_current_weather(self, regions=None):
        try:
            regions = tuple(regions if regions is not None else self.manager.regions())
            rows = []
            for region in regions:
                record, status = self.manager.current_for_region(region.region_id, region.region_version)
                if record is None:
                    text = ("存在多套资料，需确认" if status == "ambiguous" else "未录入固定气象")
                else:
                    wind = record.representative_wind
                    text = (f"{record.name}｜{wind.representative_speed_m_s:g} m/s｜"
                            f"{wind.direction_code}来风｜稳定度{wind.stability_class}")
                    if status == "unique":
                        text += "（唯一资料，自动采用）"
                rows.append(f"{region.region_name}：{text}")
            self.current_weather_label.setText("；".join(rows) if rows else "请先保存区域资料。")
        except (OSError, ValueError) as error:
            self.current_weather_label.setText(f"当前气象无法读取：{error}")

    def set_current_weather(self):
        if self.current is None:
            self._notify("基础数据管理 → 气象与风况 → 当前区域固定气象：请先选择一条已保存的代表风况资料。",
                         "current_weather_missing")
            return False
        if self.current.mode != "representative":
            self._notify("基础数据管理 → 气象与风况 → 录入方式：固定气象必须使用“代表风况”，不能直接采用风玫瑰资料。",
                         "current_weather_mode")
            self.mode_combo.setFocus()
            return False
        regions = tuple(item.data(Qt.ItemDataRole.UserRole) for item in self.region_list.selectedItems())
        if not regions:
            self._notify("基础数据管理 → 气象与风况 → 适用区域：请至少选择一个区域。",
                         "current_weather_region")
            self.region_list.setFocus()
            return False
        try:
            for region_id, region_version in regions:
                self.manager.set_current_for_region(
                    region_id, region_version, self.current.weather_id, self.current.version
                )
        except (OSError, ValueError) as error:
            self._notify(getattr(error, "message", str(error)), "current_weather_failed")
            return False
        self._refresh_current_weather()
        self._notify("当前区域固定气象已确认；新计算自动采用，历史结果不会被覆盖。",
                     "current_weather_selected", level=1)
        return True

    def _clear_form(self):
        self._loading = True
        try:
            for edit in (self.name_edit, self.height_edit, self.temperature_edit, self.pressure_edit,
                         self.station_name_edit, self.station_location_edit, self.start_date_edit, self.end_date_edit,
                         self.source_edit, self.notes_edit, self.speed_edit, self.condition_note_edit): edit.clear()
            self.mode_combo.setCurrentIndex(0); self.direction_combo.setCurrentIndex(0); self.angle_edit.setText("0")
            self.stability_combo.setCurrentIndex(3); self.calm_check.setChecked(False)
            self.region_list.clearSelection(); self.table.setRowCount(0)
        finally: self._loading = False
        self.current = None; self._mode_changed(); self._update_direction_summary(); self._table_changed(); self._set_saved()

    def new_weather(self):
        if self.dirty and not self._confirm_discard(): return False
        self.list_widget.clearSelection(); self._clear_form(); self._saved_signature = ("__new__",); self._refresh_dirty(); self.name_edit.setFocus(); return True

    def copy_weather(self):
        if self.current is None or (self.dirty and not self._confirm_discard()): return False
        self.current = None; self.list_widget.clearSelection(); self.name_edit.setText(self.name_edit.text().strip()+"（副本）"); self._saved_signature=("__copy__",); self._refresh_dirty(); return True

    def _select_row(self, row):
        if self._loading or row < 0: return
        if self.dirty and not self._confirm_discard():
            self._loading = True
            try:
                for index in range(self.list_widget.count()):
                    if self.current and self.list_widget.item(index).data(Qt.ItemDataRole.UserRole) == (self.current.weather_id, self.current.version): self.list_widget.setCurrentRow(index); break
            finally: self._loading = False
            return
        identity = self.list_widget.item(row).data(Qt.ItemDataRole.UserRole)
        try: self._load(self.manager.get(*identity))
        except (OSError, ValueError): self._notify("气象资料无法打开，请检查当前项目资料。", "weather_open_failed")

    def _load(self, record):
        self._loading = True; self.current = record
        try:
            self.name_edit.setText(record.name); self.height_edit.setText(f"{record.measurement_height_m:g}")
            self.temperature_edit.setText(f"{record.ambient_temperature_c:g}"); self.pressure_edit.setText(f"{record.ambient_absolute_pressure_kpa:g}")
            self.station_name_edit.setText(record.station_name or ""); self.station_location_edit.setText(record.station_location or "")
            self.start_date_edit.setText(record.statistics_start_date or ""); self.end_date_edit.setText(record.statistics_end_date or "")
            self.source_edit.setText(record.data_source or ""); self.notes_edit.setText(record.notes or "")
            self.mode_combo.setCurrentIndex(self.mode_combo.findData(record.mode))
            if record.representative_wind:
                wind=record.representative_wind; self.direction_combo.setCurrentIndex(next(i for i,v in enumerate(COMPASS_16) if v[0]==wind.direction_code))
                self.angle_edit.setText(f"{wind.direction_deg:g}"); self.speed_edit.setText(f"{wind.representative_speed_m_s:g}")
                self.stability_combo.setCurrentIndex(self.stability_combo.findData(wind.stability_class)); self.calm_check.setChecked(wind.calm_or_low_wind)
                self.condition_note_edit.setText(wind.condition_note or "")
            self.table.setRowCount(0)
            for condition in record.wind_rose_rows:
                self.add_row((condition.direction_label or "", "" if condition.direction_deg is None else f"{condition.direction_deg:g}",
                              f"{condition.speed_lower_m_s:g}", f"{condition.speed_upper_m_s:g}", f"{condition.representative_speed_m_s:g}",
                              condition.stability_class or "", f"{condition.frequency_percent:g}", "是" if condition.calm else "否", condition.notes or ""))
            selected={(item.region_id,item.region_version) for item in record.regions}
            for index in range(self.region_list.count()): self.region_list.item(index).setSelected(self.region_list.item(index).data(Qt.ItemDataRole.UserRole) in selected)
        finally: self._loading = False
        self._mode_changed(); self._update_direction_summary(); self._table_changed(); self._set_saved(); self.copy_button.setEnabled(True)

    def _confirm_discard(self):
        detail = self.change_details()
        box=QMessageBox(self); box.setWindowTitle("未保存修改")
        box.setText("气象与风况尚未保存：\n"+detail["subject"]+"："+"、".join(detail["fields"]))
        save=box.addButton("保存并继续",QMessageBox.ButtonRole.AcceptRole)
        discard=box.addButton("放弃修改",QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("取消",QMessageBox.ButtonRole.RejectRole); box.exec()
        if box.clickedButton() is save: return self.save() in {"saved","no_change"}
        if box.clickedButton() is discard: self.cancel(); return True
        return False

    def change_details(self):
        current=self._signature(); saved=self._saved_signature; comparable=saved is not None and len(saved)==len(current); fields=[]
        if not comparable or current[0]!=saved[0]: fields.append("气象资料名称")
        if not comparable or current[1]!=saved[1]: fields.append("风速测量高度")
        if not comparable or current[2]!=saved[2]: fields.append("环境温度")
        if not comparable or current[3]!=saved[3]: fields.append("环境绝对压力")
        if not comparable or current[4:10]!=saved[4:10]: fields.append("资料说明")
        if not comparable or current[10:14]!=saved[10:14]: fields.append("代表风况")
        if not comparable or current[14]!=saved[14]: fields.append("联合风况表")
        if not comparable or current[15]!=saved[15]: fields.append("适用区域")
        subject=self.name_edit.text().strip() or (self.current.name if self.current is not None else "新建气象资料")
        return {"section":"气象与风况","subject":subject,"fields":fields or ["气象资料"]}

    def guard(self): return not self.dirty or self._confirm_discard()

    def cancel(self):
        if self.current is not None: self._load(self.current)
        else: self._clear_form()

    @staticmethod
    def _required_number(edit, field, *, positive=False):
        try: value=float(edit.text().strip())
        except ValueError as error: raise M1UiError("input_invalid", field, f"请填写{field}。", "填写有效数值。") from error
        if not math.isfinite(value) or (positive and value <= 0): raise M1UiError("input_invalid", field, f"请填写正确的{field}。", "填写有效数值。")
        return value

    def save(self):
        if self._saving: return "busy"
        if not self.dirty: self._notify("内容没有变化，无需保存。", "no_change"); return "no_change"
        if not self.name_edit.text().strip(): self._notify("请填写气象资料名称。", "name_missing"); self.name_edit.setFocus(); return "failed"
        try:
            height=self._required_number(self.height_edit,"风速测量高度",positive=True)
            temperature=self._required_number(self.temperature_edit,"环境温度")
            pressure=self._required_number(self.pressure_edit,"环境绝对压力",positive=True)
            regions=tuple(item.data(Qt.ItemDataRole.UserRole) for item in self.region_list.selectedItems())
            if not regions: raise M1UiError("region_missing","适用区域","请选择至少一个适用区域。","选择区域。")
            mode=self.mode_combo.currentData(); representative=None; rows=()
            if mode=="representative":
                angle=self._required_number(self.angle_edit,"来风方向角")
                if not 0<=angle<360: raise M1UiError("angle_invalid","来风方向角","来风方向角应在0°到小于360°之间。","检查角度。")
                representative=RepresentativeWind(direction_code=self.direction_combo.currentData()[0], direction_deg=angle,
                    representative_speed_m_s=self._required_number(self.speed_edit,"代表风速"), stability_class=self.stability_combo.currentData(),
                    calm_or_low_wind=self.calm_check.isChecked(), condition_note=self.condition_note_edit.text().strip() or None)
            else:
                rows=self._rows(strict=True)
                if not rows: raise M1UiError("rows_missing","联合风况","请至少添加一条联合风况。","添加风况。")
                total=math.fsum(item.frequency_percent for item in rows)
                if not 99.5<=total<=100.5: raise M1UiError("frequency_invalid","发生频率","发生频率合计应接近100%，请检查数据。","检查频率。")
            if self.current is not None and self.current.state=="used":
                box=QMessageBox(self); box.setWindowTitle("保存气象资料"); box.setText("该气象资料已经用于计算，本次修改将另存，不影响原有计算结果。")
                proceed=box.addButton("继续保存",QMessageBox.ButtonRole.AcceptRole); box.addButton("取消",QMessageBox.ButtonRole.RejectRole); box.exec()
                if box.clickedButton() is not proceed: return "cancelled"
            values=dict(name=self.name_edit.text(),measurement_height_m=height,ambient_temperature_c=temperature,
                ambient_absolute_pressure_kpa=pressure,region_identities=regions,mode=mode,representative_wind=representative,
                wind_rose_rows=rows,station_name=self.station_name_edit.text(),station_location=self.station_location_edit.text(),
                statistics_start_date=self.start_date_edit.text(),statistics_end_date=self.end_date_edit.text(),
                data_source=self.source_edit.text(),notes=self.notes_edit.text())
            if self.current is not None: values.update(weather_id=self.current.weather_id,version=self.current.version,expected_etag=self.current.etag)
            self._saving=True; self._refresh_dirty(); saved=self.manager.save(**values)
        except (OSError,ValueError) as error:
            self._notify(getattr(error,"message",str(error)) or "气象资料保存失败，请检查后重试。",getattr(error,"code","weather_save_failed")); return "failed"
        finally:
            self._saving=False; self._refresh_dirty()
        self.current=saved; self._load(saved); self._reload_list(select=(saved.weather_id,saved.version)); self._refresh_current_weather(); self._notify("气象资料已保存。","weather_saved",level=1); return "saved"

    def _reload_list(self, *, select=None):
        self._loading=True
        try:
            self.list_widget.clear(); selected=-1
            for row,record in enumerate(self.manager.list()):
                item=QListWidgetItem(record.name); identity=(record.weather_id,record.version); item.setData(Qt.ItemDataRole.UserRole,identity); self.list_widget.addItem(item)
                if identity==select: selected=row
            if selected>=0: self.list_widget.setCurrentRow(selected)
        finally: self._loading=False

    def _notify(self,text,code,*,level=2): self.host.session.notify(level,code,text); self.host.refresh()


__all__ = ["WeatherPage", "WindRoseWidget", "read_import_rows", "TABLE_HEADERS", "IMPORT_HEADERS"]
