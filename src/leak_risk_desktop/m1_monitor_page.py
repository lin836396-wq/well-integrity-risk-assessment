"""Simple map-based monitoring-point editor for Module 1."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QBrush, QPen
from PySide6.QtWidgets import (QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget)

from .m1_map import EngineeringMapView
from .m1_monitor import MonitorPointManager
from .m1_region import M1UiError, local_to_pixel, pixel_to_local


def _button(text, callback):
    result = QPushButton(text); result.clicked.connect(callback); return result


def _number(edit, label):
    try: value = float(edit.text().strip())
    except ValueError as error: raise ValueError(f"{label}必须为有效数值") from error
    if not (value >= 0 and value < float("inf")): raise ValueError(f"{label}必须为有限非负数值")
    return value


class MonitorMapView(EngineeringMapView):
    def set_points(self, wells, points, selected_id=None):
        self.set_wells(wells)
        if self.metadata is None: return
        for value in points:
            u, v = local_to_pixel(value.x_m, value.y_m, self.metadata.pixel_width, self.metadata.pixel_height, self.metadata.east_west_m, self.metadata.north_south_m)
            selected = value.point_id == selected_id
            color = QColor("#7a0177")
            marker = self.scene().addEllipse(u-7, v-7, 14, 14, QPen(QColor("#ffd54f") if selected else QColor("#ffffff"), 3 if selected else 1), QBrush(color))
            marker.setZValue(12)
            text = self.scene().addSimpleText(value.name); text.setBrush(QColor("#ffffff")); text.setPos(u+8, v-18); text.setZValue(12)
            self._markers.extend((marker, text))


class MonitorPointPage(QWidget):
    def __init__(self, host, region_page):
        super().__init__(); self.host = host; self.region_page = region_page; self.manager = MonitorPointManager(host.session)
        self.region = None; self.points = (); self.current = None; self._saved = None; self._loading = False; self._active_region_index = -1
        root = QVBoxLayout(self)
        header = QHBoxLayout(); header.addWidget(QLabel("当前区域")); self.region_combo = QComboBox(); self.region_combo.currentIndexChanged.connect(self._region_changed); header.addWidget(self.region_combo, 1)
        self.status = QLabel("请先选择已保存并设置底图的区域。"); self.status.setWordWrap(True); header.addWidget(self.status); root.addLayout(header)
        split = QSplitter(Qt.Orientation.Horizontal); root.addWidget(split, 1)
        left = QWidget(); lb = QVBoxLayout(left); lb.addWidget(QLabel("监测点列表")); self.point_list = QListWidget(); self.point_list.currentRowChanged.connect(self._select); lb.addWidget(self.point_list, 1)
        self.add_button = _button("添加监测点", self.new_point); self.repick_button = _button("重新点选位置", self.repick); self.delete_button = _button("删除监测点", self.delete)
        for item in (self.add_button, self.repick_button, self.delete_button): lb.addWidget(item)
        split.addWidget(left)
        center = QWidget(); cb = QVBoxLayout(center); self.map = MonitorMapView(); self.map.pointClicked.connect(self._picked); self.map.pointHovered.connect(lambda _u,_v,x,y:self.cursor.setText(f"局部坐标：X {x:.2f} m，Y {y:.2f} m")); cb.addWidget(self.map, 1)
        self.cursor = QLabel("滚轮缩放｜中键平移｜添加或重新点选时左键定位"); cb.addWidget(self.cursor); split.addWidget(center)
        right = QWidget(); rb = QVBoxLayout(right); form = QFormLayout(); self.name = QLineEdit(); self.x = QLineEdit(); self.y = QLineEdit(); self.z = QLineEdit("1.5")
        self.x.setAccessibleName("监测点 X 坐标 米"); self.y.setAccessibleName("监测点 Y 坐标 米"); self.z.setAccessibleName("监测点高度 米")
        form.addRow("名称", self.name); form.addRow("X 坐标（m）", self.x); form.addRow("Y 坐标（m）", self.y); form.addRow("监测高度 Z（m）", self.z); rb.addLayout(form)
        note = QLabel("Z为相对当前局部模型 Z=0 参考平面的监测高度，默认1.5 m；二维底图不会推断地形或地面高程。")
        note.setWordWrap(True); note.setObjectName("Notice"); rb.addWidget(note)
        self.save_button = _button("保存监测点", self.save); self.cancel_button = _button("取消修改", self.cancel); rb.addWidget(self.save_button); rb.addWidget(self.cancel_button); rb.addStretch(); split.addWidget(right)
        split.setSizes((210, 700, 330))
        for edit in (self.name, self.x, self.y, self.z): edit.textChanged.connect(self._changed)
        self.refresh_context(force=True)

    @property
    def dirty(self): return self._saved is not None and self.signature() != self._saved

    def signature(self): return self.name.text(), self.x.text(), self.y.text(), self.z.text()

    def change_details(self):
        return {'section':'监测点','subject':self.name.text().strip() or '当前监测点','fields':['名称、坐标或高度']}

    def refresh_context(self, *, force=False):
        if self.dirty and not force: return
        previous = self.region_combo.currentData(); self._loading = True; self.region_combo.clear()
        try:
            for ref, name, _state in self.region_page.manager.list_regions(): self.region_combo.addItem(name, ref)
            if previous is not None:
                for index in range(self.region_combo.count()):
                    if self.region_combo.itemData(index) == previous: self.region_combo.setCurrentIndex(index); break
        except Exception as error: self._show_error(error)
        finally: self._loading = False
        self._region_changed(self.region_combo.currentIndex())

    def _region_changed(self, _index):
        if self._loading: return
        if self.dirty:
            self.region_combo.blockSignals(True); self.region_combo.setCurrentIndex(self._active_region_index); self.region_combo.blockSignals(False)
            self.status.setText("当前监测点尚未保存，请先保存或取消修改。"); return
        ref = self.region_combo.currentData(); self.region = None; self.points = (); self.current = None
        if ref is None: self.map.clear_map(); self._reload(); return
        try:
            self.region = self.region_page.manager.get_region(ref); region_id, region_version = self._region_identity(); self.points = self.manager.list(region_id, region_version)
            wells = tuple((w.payload()["well_name"], w.payload()["x_m"], w.payload()["y_m"]) for w in self.region_page.manager.list_wells(ref.record_id))
            self.map.set_map(self.region.map_path, self.region.metadata); self.map.set_points(wells, self.points)
            self.status.setText("地图已加载；监测点按当前区域局部坐标保存。")
            self._active_region_index = self.region_combo.currentIndex()
        except Exception as error: self._show_error(error); self.map.clear_map()
        self._reload(); self.cancel()

    def _reload(self):
        self.point_list.blockSignals(True); self.point_list.clear()
        for value in self.points:
            self.point_list.addItem(f"{value.name}｜X {value.x_m:g}，Y {value.y_m:g}，Z {value.height_m:g} m")
            self.point_list.item(self.point_list.count()-1).setData(Qt.ItemDataRole.UserRole, value)
        self.point_list.blockSignals(False)

    def _update_map(self):
        if self.region is None: return
        ref = self.region_combo.currentData(); wells = tuple((w.payload()["well_name"], w.payload()["x_m"], w.payload()["y_m"]) for w in self.region_page.manager.list_wells(ref.record_id))
        self.map.set_points(wells, self.points, self.current.point_id if self.current else None)

    def new_point(self):
        if self.region is None: return self._show_error(ValueError("请先选择已设置底图的区域"))
        if self.dirty: return self._show_error(ValueError("请先保存或取消当前监测点修改"))
        self.current = None; self._clear(); self.map.set_click_enabled(True); self.status.setText("请在地图上左键点选监测位置。")

    def repick(self):
        if self.region is None: return self._show_error(ValueError("请先选择区域"))
        self.map.set_click_enabled(True); self.status.setText("请在地图上左键重新点选监测位置。")

    def _picked(self, u, v):
        if self.map.metadata is None: return
        x, y = pixel_to_local(u, v, self.map.metadata.pixel_width, self.map.metadata.pixel_height, self.map.metadata.east_west_m, self.map.metadata.north_south_m)
        self.x.setText(f"{x:.6g}"); self.y.setText(f"{y:.6g}"); self.map.set_click_enabled(False); self.status.setText(f"已取得局部坐标 X={x:.2f} m，Y={y:.2f} m；请填写名称和高度后保存。")

    def _select(self, row):
        if self._loading or row < 0: return
        if self.dirty: return self._show_error(ValueError("请先保存或取消当前监测点修改"))
        value = self.point_list.item(row).data(Qt.ItemDataRole.UserRole); self.current = value
        self.name.setText(value.name); self.x.setText(f"{value.x_m:g}"); self.y.setText(f"{value.y_m:g}"); self.z.setText(f"{value.height_m:g}"); self._saved = self.signature(); self._changed(); self._update_map()

    def _clear(self):
        self.name.clear(); self.x.clear(); self.y.clear(); self.z.setText("1.5"); self._saved = self.signature(); self._changed()

    def cancel(self):
        self.map.set_click_enabled(False)
        if self.current:
            value = self.current; self.name.setText(value.name); self.x.setText(f"{value.x_m:g}"); self.y.setText(f"{value.y_m:g}"); self.z.setText(f"{value.height_m:g}")
        else: self._clear()
        self._saved = self.signature(); self._changed(); self._update_map()

    def discard_changes(self): self.cancel()

    def _changed(self, *_):
        self.save_button.setEnabled(self.dirty and self.region is not None)
        self.repick_button.setEnabled(self.region is not None)
        self.delete_button.setEnabled(self.current is not None)
        if not self._loading: self.region_page._refresh_header(); self.host.refresh()

    def save(self):
        if not self.dirty: return "no_change"
        try:
            if self.region is None: raise ValueError("请先选择区域")
            name = self.name.text().strip()
            if not name: raise ValueError("请填写监测点名称")
            old = self.current; region_id, region_version = self._region_identity()
            value = self.manager.save(region_id=region_id, region_version=region_version, name=name, x_m=_number(self.x,"X坐标"), y_m=_number(self.y,"Y坐标"), height_m=_number(self.z,"监测高度"), point_id=old.point_id if old else None, version=old.version if old else None, expected_etag=old.etag if old else None)
            self.current = value; self.points = self.manager.list(region_id, region_version); self._saved = self.signature(); self._reload(); self._update_map(); self.status.setText("监测点已保存并回读。")
            return "saved"
        except Exception as error: self._show_error(error); return "failed"
        finally: self._changed()

    def delete(self):
        if self.current is None: return
        if QMessageBox.question(self, "删除监测点", f"确定删除监测点“{self.current.name}”？历史场景中的采用值不会改变。", QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes: return
        try:
            self.manager.delete(self.current.point_id, self.current.version); region_id, region_version = self._region_identity(); self.points = self.manager.list(region_id, region_version); self.current = None; self._clear(); self._reload(); self._update_map(); self.status.setText("监测点已删除。")
        except Exception as error: self._show_error(error)

    def _region_identity(self):
        if self.region is None or self.host.session.document is None: raise ValueError("请先选择当前区域")
        aggregate = self.region_page.manager.loaded.get((self.host.session.document.workspace_id, self.region.project.ref))
        if aggregate is None: raise ValueError("当前区域资料尚未正确加载")
        return aggregate.aggregate_id, aggregate.version

    def _show_error(self, error):
        message = error.message if isinstance(error, M1UiError) else str(error)
        self.status.setText("操作未完成：" + message); self.host.session.notify(2, "monitor_point_input", message); self.host.refresh()


__all__ = ["MonitorPointPage", "MonitorMapView"]
