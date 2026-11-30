"""Module 1 phase-1 page: region raster calibration and station drafts."""
from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from modules.module1_basic_data.contracts import ProjectRecord, RecordRef, WellRecord
from .m1_map import EngineeringMapView
from .m1_region import (
    CONTROL_WELL_NAME,
    MAP_SCHEMA,
    M1RegionManager,
    M1UiError,
    MapMetadata,
    RegionData,
    RegionInput,
    WellInput,
    inspect_image,
    pixel_to_local,
)


COORDINATE_TYPES = (
    ("CGCS2000", "CGCS2000"),
    ("WGS84", "WGS84"),
    ("GCJ-02", "GCJ-02"),
    ("其他／不确定", "other_uncertain"),
)
SURFACES = (("未设置", None), ("开阔地", "open_country"), ("城市", "urban"))


def _button(text: str, callback=None) -> QPushButton:
    result = QPushButton(text)
    if callback is not None:
        result.clicked.connect(callback)
    return result


def _notice(text: str) -> QLabel:
    result = QLabel(text)
    result.setObjectName("Notice")
    result.setWordWrap(True)
    return result


class _ResponsiveWellPage(QWidget):
    """Keep the map dominant while moving the form below it when space is tight."""

    COMPACT_WIDTH = 960

    def __init__(self):
        super().__init__()
        self.main_splitter: QSplitter | None = None
        self.detail_splitter: QSplitter | None = None
        self.map_view: EngineeringMapView | None = None
        self._compact: bool | None = None

    def configure(self, main: QSplitter, details: QSplitter, map_view: EngineeringMapView) -> None:
        self.main_splitter = main
        self.detail_splitter = details
        self.map_view = map_view
        self._apply_layout(force=True)

    def _apply_layout(self, *, force: bool = False) -> None:
        if self.main_splitter is None or self.detail_splitter is None or self.map_view is None:
            return
        compact = self.width() < self.COMPACT_WIDTH
        if not force and compact == self._compact:
            return
        self._compact = compact
        list_panel = self.main_splitter.widget(0)
        if compact:
            self.main_splitter.setOrientation(Qt.Orientation.Vertical)
            self.detail_splitter.setOrientation(Qt.Orientation.Vertical)
            list_panel.setMinimumWidth(0)
            list_panel.setMaximumWidth(16_777_215)
            list_panel.setMinimumHeight(105)
            list_panel.setMaximumHeight(150)
            self.map_view.setMinimumSize(320, 150)
            self.main_splitter.setSizes((125, max(360, self.height() - 125)))
            self.detail_splitter.setSizes((190, 270))
        else:
            self.main_splitter.setOrientation(Qt.Orientation.Horizontal)
            self.detail_splitter.setOrientation(Qt.Orientation.Horizontal)
            list_panel.setMinimumWidth(180)
            list_panel.setMaximumWidth(245)
            list_panel.setMinimumHeight(0)
            list_panel.setMaximumHeight(16_777_215)
            self.map_view.setMinimumSize(420, 320)
            self.main_splitter.setSizes((210, max(760, self.width() - 210)))
            self.detail_splitter.setSizes((620, 400))
        QTimer.singleShot(0, self.map_view.fit_map)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_layout()


def _parse_float(edit: QLineEdit, field: str, label: str, *, optional: bool = False) -> float | None:
    raw = edit.text().strip()
    if optional and not raw:
        return None
    try:
        value = float(raw)
    except ValueError as error:
        raise M1UiError("number_invalid", field, f"{label}必须为数值", f"在“{label}”中输入有限数值。") from error
    if not (-float("inf") < value < float("inf")):
        raise M1UiError("number_nonfinite", field, f"{label}不能为NaN或无穷大", f"重新输入“{label}”。")
    return value


class PlaceholderPage(QWidget):
    def __init__(self, title: str, detail: str):
        super().__init__()
        box = QVBoxLayout(self)
        heading = QLabel(title)
        heading.setObjectName("PageTitle")
        box.addWidget(heading)
        box.addWidget(_notice("后续阶段接入"))
        body = QLabel(detail + "\n当前页面没有可保存的占位表单，也不会生成示意资料。")
        body.setWordWrap(True)
        box.addWidget(body)
        box.addStretch()


class Module1DataPage(QWidget):
    """One UI page backed only by frozen Module 1 records and services."""

    def __init__(self, host, advanced_widget: QWidget):
        super().__init__()
        self.host = host
        self.manager = M1RegionManager(host.session)
        self.advanced_widget = advanced_widget
        self.region: RegionData | None = None
        self.region_dirty = False
        self.well_dirty = False
        self.pending_control: tuple[float, float] | None = None
        self.current_well_ref: RecordRef | None = None
        self.pending_well: tuple[float, float] | None = None
        self._loading = False
        self._region_save_active = False
        self._saved_region_signature = None
        self._saved_well_signature = None
        self._region_lock_states = {}

        root = QVBoxLayout(self)
        header = QHBoxLayout()
        self.region_title = QLabel("当前区域：未选择")
        self.completeness = QLabel("基础资料状态：未配置")
        self.dirty_badge = QLabel("无未保存修改")
        self.dirty_badge.setObjectName("SaveBadge")
        header.addWidget(self.region_title, 2)
        header.addWidget(self.completeness, 2)
        header.addWidget(self.dirty_badge)
        self.advanced_button = _button("资料状态", self.open_advanced)
        header.addWidget(self.advanced_button)
        root.addLayout(header)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._region_tab(), "区域与地图")
        self.tabs.addTab(self._well_tab(), "井站管理")
        self.tabs.addTab(PlaceholderPage("天然气组成", "天然气组成继续由模块1正式合同和审核发布链管理。"), "天然气组成")
        self.tabs.addTab(PlaceholderPage("气象与风况", "本轮不建立气象资料或风况的保存入口。"), "气象与风况")
        self.tabs.addTab(PlaceholderPage("人口与敏感目标", "本轮不建立人口、敏感目标或地图资料入口。"), "人口与敏感目标")
        root.addWidget(self.tabs, 1)
        self.reload()

    def _region_tab(self) -> QWidget:
        page = QWidget()
        box = QVBoxLayout(page)
        split = QSplitter(Qt.Orientation.Horizontal)

        left = QWidget(); left_box = QVBoxLayout(left)
        self.current_block = QLabel("当前区块：—")
        left_box.addWidget(self.current_block)
        left_box.addWidget(QLabel("区域列表"))
        self.region_list = QListWidget(); self.region_list.currentRowChanged.connect(self.select_region)
        left_box.addWidget(self.region_list, 1)
        row = QHBoxLayout(); self.new_region_button = _button("新建区域", self.new_region); self.new_region_button.setEnabled(False)
        self.delete_region_button = _button("删除区域", self.delete_region)
        self.delete_region_button.setEnabled(False)
        self.delete_region_button.setToolTip("选择区域后可查看是否允许删除及处理方法")
        row.addWidget(self.new_region_button); row.addWidget(self.delete_region_button); left_box.addLayout(row)
        # Match the map QGroupBox's styled bottom inset so both toolbar rows
        # share one visual baseline across the splitter columns.
        left_box.addSpacing(9)
        split.addWidget(left)

        center = QGroupBox("地图预览"); center_box = QVBoxLayout(center)
        self.region_map = EngineeringMapView(); self.region_map.setMinimumSize(420, 320)
        self.region_map.pointHovered.connect(self._hover_region)
        self.region_map.pointClicked.connect(self._control_clicked)
        center_box.addWidget(self.region_map, 1)
        tools = QHBoxLayout()
        tools.addWidget(_button("适应窗口", self.region_map.fit_map))
        tools.addWidget(_button("恢复原始比例", self.region_map.original_scale))
        tools.addWidget(_button("回到全部井站", self.region_map.fit_wells))
        self.region_cursor = QLabel("局部坐标：—")
        tools.addWidget(self.region_cursor, 1)
        center_box.addLayout(tools)
        split.addWidget(center)

        form_host = QWidget(); form_box = QVBoxLayout(form_host)
        region_group = QGroupBox("区域信息"); region_form = QFormLayout(region_group)
        map_group = QGroupBox("地图设置"); map_form = QFormLayout(map_group)
        control_group = QGroupBox("基准井站"); control_form = QFormLayout(control_group)
        self.region_name = QLineEdit()
        self.image_path = QLineEdit(map_group); self.image_path.setReadOnly(True); self.image_path.hide()
        self.image_display = QLineEdit(); self.image_display.setReadOnly(True)
        image_row = QHBoxLayout(); image_row.addWidget(self.image_display); self.image_import_button = _button("导入底图", self.pick_image); image_row.addWidget(self.image_import_button)
        self.east_west = QLineEdit(); self.north_south = QLineEdit()
        self.north_up = QCheckBox("已确认图片上方为北（无旋转）")
        self.coordinate_type = QComboBox()
        for label, value in COORDINATE_TYPES: self.coordinate_type.addItem(label, value)
        self.control_x = QLineEdit(); self.control_x.setReadOnly(True)
        self.control_y = QLineEdit(); self.control_y.setReadOnly(True)
        self.control_name = QLineEdit(CONTROL_WELL_NAME); self.control_name.setReadOnly(True)
        self.longitude = QLineEdit(); self.latitude = QLineEdit()
        region_form.addRow("区域名称", self.region_name)
        map_form.addRow("底图文件", image_row)
        map_form.addRow("东西长度（m）", self.east_west)
        map_form.addRow("南北宽度（m）", self.north_south)
        map_form.addRow("图片方向", self.north_up)
        map_form.addRow("坐标类型", self.coordinate_type)
        control_form.addRow("井站名称", self.control_name)
        control_form.addRow("局部X（m）", self.control_x)
        control_form.addRow("局部Y（m）", self.control_y)
        control_form.addRow("经度（°）", self.longitude)
        control_form.addRow("纬度（°）", self.latitude)
        self.preview_button = _button("标记基准井站", self.preview_region)
        self.save_region_button = _button("保存区域", self.save_region)
        self._region_save_button_text = self.save_region_button.text()
        control_form.addRow(self.preview_button)
        warning = _notice("单控制点底图标定用于工程分析与展示，精度取决于截图比例、北向及点选位置，不作为测绘成果。")
        control_form.addRow(warning)
        actions = QHBoxLayout()
        self.cancel_region_button = _button("取消", self.cancel_region_edit)
        actions.addWidget(self.save_region_button); actions.addWidget(self.cancel_region_button)
        form_box.addWidget(region_group); form_box.addWidget(map_group); form_box.addWidget(control_group); form_box.addLayout(actions); form_box.addStretch()
        form_scroll = QScrollArea(); form_scroll.setWidgetResizable(True); form_scroll.setWidget(form_host)
        split.addWidget(form_scroll)
        split.setStretchFactor(0, 1); split.setStretchFactor(1, 4); split.setStretchFactor(2, 2)
        box.addWidget(split)
        for widget in (self.region_name, self.image_path, self.east_west, self.north_south, self.longitude, self.latitude):
            widget.textChanged.connect(self._mark_region_dirty)
        self.north_up.toggled.connect(self._mark_region_dirty)
        self.coordinate_type.currentIndexChanged.connect(self._mark_region_dirty)
        return page

    def _well_tab(self) -> QWidget:
        page = _ResponsiveWellPage(); box = QVBoxLayout(page)
        notice = _notice("每个泄漏场景选择一个泄漏井站；区域内可登记多个井站。")
        notice.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        notice.setMaximumHeight(48)
        box.addWidget(notice, 0)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget(); left_box = QVBoxLayout(left)
        left_box.addWidget(QLabel("区域内井站"))
        self.well_list = QListWidget(); self.well_list.setWordWrap(True); self.well_list.currentRowChanged.connect(self.select_well)
        left_box.addWidget(self.well_list, 1)
        self.add_well_button = _button("添加井站", self.new_well); left_box.addWidget(self.add_well_button)
        left.setMinimumWidth(180); left.setMaximumWidth(245)
        split.addWidget(left)
        detail_split = QSplitter(Qt.Orientation.Horizontal)
        center = QWidget(); center_box = QVBoxLayout(center)
        self.well_map = EngineeringMapView(); self.well_map.setMinimumSize(420, 320)
        self.well_map.pointHovered.connect(self._hover_well)
        self.well_map.pointClicked.connect(self._well_clicked)
        center_box.addWidget(self.well_map, 1)
        tools = QHBoxLayout(); tools.addWidget(_button("适应窗口", self.well_map.fit_map)); tools.addWidget(_button("恢复原始比例", self.well_map.original_scale)); tools.addWidget(_button("回到全部井站", self.well_map.fit_wells))
        self.well_cursor = QLabel("局部坐标：—"); tools.addWidget(self.well_cursor, 1); center_box.addLayout(tools)
        detail_split.addWidget(center)
        form_host = QWidget(); form = QFormLayout(form_host)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form_host.setMinimumWidth(360)
        self.well_name = QLineEdit(); self.well_x = QLineEdit(); self.well_y = QLineEdit(); self.well_x.setReadOnly(True); self.well_y.setReadOnly(True)
        self.well_lon = QLineEdit(); self.well_lat = QLineEdit(); self.elevation = QLineEdit(); self.accuracy = QLineEdit()
        self.surface = QComboBox()
        for label, value in SURFACES: self.surface.addItem(label, value)
        form.addRow("井站名称", self.well_name); form.addRow("局部X（m）", self.well_x); form.addRow("局部Y（m）", self.well_y)
        form.addRow("经度（°，可选）", self.well_lon); form.addRow("纬度（°，可选）", self.well_lat)
        form.addRow("地面高程（m，可选）", self.elevation); form.addRow("定位精度（m，可选）", self.accuracy); form.addRow("地表类别", self.surface)
        self.place_well_button = _button("在地图上标记", self.begin_place_well)
        form.addRow(self.place_well_button)
        self.edit_well_button = _button("编辑井站", self.begin_edit_well)
        self.save_well_button = _button("保存井站", self.save_well)
        self.cancel_well_button = _button("取消", self.cancel_well)
        self.delete_well_button = _button("删除井站", self.delete_well)
        form_scroll = QScrollArea(); form_scroll.setWidgetResizable(True); form_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff); form_scroll.setWidget(form_host)
        form_panel = QWidget(); form_panel.setMinimumWidth(380); form_panel_box = QVBoxLayout(form_panel); form_panel_box.setContentsMargins(0, 0, 0, 0)
        form_panel_box.addWidget(form_scroll, 1)
        actions = QGridLayout()
        actions.addWidget(self.edit_well_button, 0, 0); actions.addWidget(self.save_well_button, 0, 1)
        actions.addWidget(self.cancel_well_button, 1, 0); actions.addWidget(self.delete_well_button, 1, 1)
        form_panel_box.addLayout(actions)
        detail_split.addWidget(form_panel)
        detail_split.setStretchFactor(0, 1); detail_split.setStretchFactor(1, 0)
        split.addWidget(detail_split)
        split.setStretchFactor(0, 0); split.setStretchFactor(1, 1)
        box.addWidget(split, 1)
        page.configure(split, detail_split, self.well_map)
        for widget in (self.well_name, self.well_lon, self.well_lat, self.elevation, self.accuracy): widget.textEdited.connect(self._mark_well_dirty)
        self.surface.currentIndexChanged.connect(self._mark_well_dirty)
        return page

    def open_advanced(self):
        self.advanced_widget.setWindowTitle("资料状态／高级信息")
        self.advanced_widget.resize(900, 650)
        self.advanced_widget.show(); self.advanced_widget.raise_(); self.advanced_widget.activateWindow()

    def _handle(self, error: Exception):
        self.host.report(error)

    def _guard_dirty(self) -> bool:
        if not (self.region_dirty or self.well_dirty): return True
        reply = QMessageBox.question(self, "当前修改尚未保存", "当前修改尚未保存，是否放弃？", QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
        return reply == QMessageBox.StandardButton.Discard

    def reload(self):
        if self._loading: return
        self._loading = True
        try:
            current = self.region.project.ref if self.region else None
            self.region_list.clear(); self.region = None
            if self.host.session.document is not None and self.host.session.path is not None and self.host.session.saved is not None:
                for ref, name, state in self.manager.list_regions():
                    self.region_list.addItem(f"{name} · v{ref.version} · {'草稿' if state == 'draft' else '已进入版本链'}")
                    self.region_list.item(self.region_list.count()-1).setData(Qt.ItemDataRole.UserRole, ref)
                    if current == ref: self.region_list.setCurrentRow(self.region_list.count()-1)
            if self.region_list.currentRow() < 0 and self.region_list.count(): self.region_list.setCurrentRow(0)
            if not self.region_list.count(): self._clear_region_display()
        except (OSError, ValueError) as error: self._handle(error); self._clear_region_display()
        finally: self._loading = False; self._refresh_header()

    def reset(self):
        prior = self._loading; self._loading = True
        try:
            self.region = None; self.region_dirty = False; self.well_dirty = False; self.pending_control = None; self.current_well_ref = None; self.pending_well = None
            self._saved_region_signature = None; self._saved_well_signature = None; self._region_save_active = False
            self.region_list.clear(); self.well_list.clear(); self.region_map.clear_map(); self.well_map.clear_map(); self._clear_forms()
        finally:
            self._loading = prior
        self.region_dirty = False; self.well_dirty = False; self._refresh_header()

    def guard(self) -> bool:
        if not (self.region_dirty or self.well_dirty): return True
        reply = QMessageBox.question(self, "模块1资料尚未保存", "离开前是否放弃本页未保存修改？", QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
        if reply != QMessageBox.StandardButton.Discard: return False
        self.reload(); return True

    def _clear_forms(self):
        for edit in (self.region_name, self.image_path, self.image_display, self.east_west, self.north_south, self.control_x, self.control_y, self.longitude, self.latitude, self.well_name, self.well_x, self.well_y, self.well_lon, self.well_lat, self.elevation, self.accuracy): edit.clear()

    def _clear_region_display(self):
        prior = self._loading; self._loading = True
        try:
            self.region = None; self._saved_region_signature = None; self._saved_well_signature = None; self.region_map.clear_map(); self.well_map.clear_map(); self.well_list.clear(); self._clear_forms()
        finally:
            self._loading = prior
        self.region_dirty = False; self.well_dirty = False

    def new_region(self):
        if not self._guard_dirty(): return
        self.region_list.clearSelection(); self.region = None; self._saved_region_signature = None; self.pending_control = None; self._clear_forms(); self.region_map.clear_map(); self.well_map.clear_map(); self.well_list.clear(); self.north_up.setChecked(True); self.region_dirty = True
        self._region_save_button_text = "保存区域"; self.save_region_button.setText(self._region_save_button_text)
        self.region_name.setFocus(); self._refresh_header()

    def cancel_region_edit(self):
        """Discard only the current form edits; saved regional data stays intact."""
        if self.region is not None:
            try:
                self.region = self.manager.get_region(self.region.project.ref)
                self._load_region(self.region)
                return
            except (OSError, ValueError) as error:
                self._handle(error)
                return
        self.region_dirty = False
        if self.region_list.count():
            self.region_list.setCurrentRow(0)
        else:
            self._clear_region_display(); self._refresh_header()

    def delete_region(self):
        """Delete only an unsaved form; explain persisted-region protection.

        Region aggregate versions are deliberately non-deletable in the
        existing lifecycle.  Keeping the action available lets users learn
        why a selected item is protected instead of seeing an unexplained
        disabled button.
        """
        name = self.region_name.text().strip() or "未命名区域"
        if self.region is None:
            if not self.region_dirty:
                self.host.session.notify(1, "region_delete_empty", "当前没有可删除的区域。")
                return "nothing"
            reply = QMessageBox.question(
                self,
                "删除区域",
                f"确认清除尚未保存的区域“{name}”？\n这只会清除当前填写内容，不影响任何已保存资料。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return "cancelled"
            self.region_dirty = False
            self._clear_region_display()
            self.region_list.clearSelection()
            self._refresh_header()
            self.host.session.notify(1, "region_unsaved_deleted", f"未保存的区域“{name}”已清除。")
            return "deleted"
        QMessageBox.information(
            self,
            "区域受保护",
            f"区域“{name}”已保存，并与底图、坐标和井站资料关联，当前不能直接删除。\n"
            "请保留该区域以保证历史资料和已有计算仍可追溯；如需调整，请新建区域或保存修改。",
        )
        return "protected"

    def select_region(self, row: int):
        if self._loading or row < 0: return
        if not self._guard_dirty():
            self._loading = True
            try:
                for index in range(self.region_list.count()):
                    if self.region and self.region_list.item(index).data(Qt.ItemDataRole.UserRole) == self.region.project.ref: self.region_list.setCurrentRow(index)
            finally: self._loading = False
            return
        ref = self.region_list.item(row).data(Qt.ItemDataRole.UserRole)
        try:
            self.region = self.manager.get_region(ref); self._load_region(self.region)
        except (OSError, ValueError) as error: self._handle(error); self._clear_region_display()

    def _load_region(self, region: RegionData):
        self._loading = True
        try:
            project = ProjectRecord.model_validate(region.project.payload()); m = region.metadata
            self.region_name.setText(project.project_name); self.image_path.setText(str(region.map_path)); self.image_display.setText(f"已保存底图（{m.image_format.upper()}）"); self.east_west.setText(str(m.east_west_m)); self.north_south.setText(str(m.north_south_m)); self.north_up.setChecked(m.north_up)
            self.coordinate_type.setCurrentIndex(max(0, self.coordinate_type.findData(m.coordinate_type)))
            self.control_x.setText(str(m.control_x_m)); self.control_y.setText(str(m.control_y_m)); self.longitude.setText(str(m.control_longitude_deg)); self.latitude.setText(str(m.control_latitude_deg)); self.pending_control = (m.control_pixel_u, m.control_pixel_v)
            self.region_map.set_map(region.map_path, m); self.well_map.set_map(region.map_path, m); self._reload_wells()
            self.region_dirty = False; self.well_dirty = False
            self._region_save_button_text = "保存修改"
            self.save_region_button.setText(self._region_save_button_text)
            self._capture_saved_region_state()
        finally: self._loading = False; self._refresh_header()

    def pick_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择正北朝上的普通栅格图片", "", "栅格图片 (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)")
        if path:
            try:
                selected = str(Path(path).resolve())
                inspect_image(selected)
                self.image_path.setText(selected)
                self.image_display.setText(Path(selected).name)
                self.region_map.set_preview_image(selected)
                self.pending_control = None; self.control_x.clear(); self.control_y.clear()
                self._mark_region_dirty()
            except (OSError, ValueError, ValidationError) as error:
                self._handle(error)

    def _region_value(self) -> RegionInput:
        self._check_region_fields()
        return RegionInput(region_name=self.region_name.text(), image_path=self.image_path.text(), east_west_m=_parse_float(self.east_west, "map.east_west_m", "东西覆盖距离"), north_south_m=_parse_float(self.north_south, "map.north_south_m", "南北覆盖距离"), north_up=self.north_up.isChecked(), coordinate_type=self.coordinate_type.currentData(), control_pixel_u=float(self.pending_control[0]), control_pixel_v=float(self.pending_control[1]), control_longitude_deg=_parse_float(self.longitude, "map.longitude", "基准井站经度"), control_latitude_deg=_parse_float(self.latitude, "map.latitude", "基准井站纬度"))

    def _check_region_fields(self):
        checks = (
            (bool(self.region_name.text().strip()), self.region_name, "请填写区域名称。"),
            (bool(self.image_path.text().strip()), self.image_import_button, "请导入底图。"),
            (bool(self.east_west.text().strip()) and bool(self.north_south.text().strip()), self.east_west, "请填写地图实际尺寸。"),
            (self.pending_control is not None, self.preview_button, "请标记基准井站。"),
            (bool(self.longitude.text().strip()) and bool(self.latitude.text().strip()), self.longitude, "请填写基准井站经纬度。"),
        )
        for valid, widget, message in checks:
            if not valid:
                widget.setFocus()
                raise M1UiError("input_missing", "区域资料", message, message)
        try:
            east_west = float(self.east_west.text())
            north_south = float(self.north_south.text())
        except ValueError as error:
            self.east_west.setFocus()
            raise M1UiError("number_invalid", "区域资料", "请填写正确的地图实际尺寸。", "请填写正确的地图实际尺寸。") from error
        if not all(value > 0 and value < float("inf") for value in (east_west, north_south)):
            self.east_west.setFocus()
            raise M1UiError("number_invalid", "区域资料", "请填写正确的地图实际尺寸。", "请填写正确的地图实际尺寸。")
        if not self.north_up.isChecked():
            self.north_up.setFocus()
            raise M1UiError("north_up_required", "区域资料", "请确认图片上方为北。", "请确认图片上方为北。")

    def preview_region(self):
        try:
            info = inspect_image(self.image_path.text()); ew = _parse_float(self.east_west, "map.east_west_m", "东西覆盖距离"); ns = _parse_float(self.north_south, "map.north_south_m", "南北覆盖距离")
            if ew is None or ns is None or ew <= 0 or ns <= 0: raise M1UiError("calibration_invalid", "map.coverage", "覆盖距离必须大于0", "重新输入东西和南北覆盖距离。")
            if not self.north_up.isChecked(): raise M1UiError("north_up_required", "map.north_up", "当前仅支持正北朝上的无旋转底图", "确认图片上方为北后再继续。")
            fake = MapMetadata(asset_relative_path="preview.png", asset_sha256=info.sha256, image_format=info.image_format, pixel_width=info.width, pixel_height=info.height, east_west_m=float(ew), north_south_m=float(ns), north_up=True, coordinate_type=self.coordinate_type.currentData(), control_pixel_u=0.0, control_pixel_v=float(info.height), control_x_m=0.0, control_y_m=0.0, control_longitude_deg=0.0, control_latitude_deg=0.0)
            self.region_map.set_map(info.path, fake); self.region_map.set_click_enabled(True); self.host.session.notify(1, "select_control_point", "请在底图上点选定位基准井站。")
        except (OSError, ValueError, ValidationError) as error: self._handle(error)

    def _control_clicked(self, u: float, v: float):
        if self.region_map.metadata is None: return
        x, y = pixel_to_local(u, v, self.region_map.metadata.pixel_width, self.region_map.metadata.pixel_height, self.region_map.metadata.east_west_m, self.region_map.metadata.north_south_m)
        self.pending_control = (u, v); self.control_x.setText(f"{x:.6f}"); self.control_y.setText(f"{y:.6f}"); self.region_map.set_click_enabled(False); self._mark_region_dirty()

    def _quality_origin(self):
        if hasattr(self, "origin"):
            return self.origin.currentData()
        if self.region is not None and hasattr(self.manager, "loaded") and self.host.session.document:
            aggregate = self.manager.loaded.get((self.host.session.document.workspace_id, self.region.project.ref))
            if aggregate is not None:
                return aggregate.calibration.quality_origin
        return None

    def _region_signature(self, *, verify_image: bool):
        document = self.host.session.document
        workspace_id = None if document is None else document.workspace_id
        ref = None if self.region is None else (self.region.project.ref.record_id, self.region.project.ref.version)
        path = Path(self.image_path.text()).resolve()
        if (
            not verify_image
            and self.region is not None
            and path == self.region.map_path.resolve()
        ):
            image_sha256 = self.region.metadata.asset_sha256
            pixel_width = self.region.metadata.pixel_width
            pixel_height = self.region.metadata.pixel_height
        else:
            info = inspect_image(path)
            image_sha256 = info.sha256
            pixel_width = info.width
            pixel_height = info.height
        if self.pending_control is None:
            raise M1UiError("control_point_missing", "区域资料", "请标记基准井站。", "请标记基准井站。")
        east_west = _parse_float(self.east_west, "map.east_west_m", "东西覆盖距离")
        north_south = _parse_float(self.north_south, "map.north_south_m", "南北覆盖距离")
        control_x, control_y = pixel_to_local(
            float(self.pending_control[0]),
            float(self.pending_control[1]),
            pixel_width,
            pixel_height,
            east_west,
            north_south,
        )
        return (
            workspace_id,
            ref,
            self.region_name.text(),
            image_sha256,
            pixel_width,
            pixel_height,
            east_west,
            north_south,
            self.north_up.isChecked(),
            self.coordinate_type.currentData(),
            float(self.pending_control[0]),
            float(self.pending_control[1]),
            control_x,
            control_y,
            _parse_float(self.longitude, "map.longitude", "基准井站经度"),
            _parse_float(self.latitude, "map.latitude", "基准井站纬度"),
            CONTROL_WELL_NAME,
            self._quality_origin(),
        )

    def _capture_saved_region_state(self):
        self._saved_region_signature = self._region_signature(verify_image=True)
        self.region_dirty = False
        self._update_region_save_button()

    def _sync_region_dirty(self):
        if self._loading or self._region_save_active:
            return
        if self._saved_region_signature is None:
            self.region_dirty = True
        else:
            try:
                self.region_dirty = self._region_signature(verify_image=False) != self._saved_region_signature
            except (OSError, ValueError, ValidationError):
                self.region_dirty = True
        self._update_region_save_button()

    def _update_region_save_button(self):
        if hasattr(self, "save_region_button"):
            self.save_region_button.setEnabled(not self._region_save_active and self.region_dirty)

    def _set_region_saving(self, active: bool):
        self._region_save_active = active
        widgets = [
            self.region_list,
            self.new_region_button,
            self.preview_button,
            self.image_import_button,
            self.cancel_region_button,
            self.region_name,
            self.image_path,
            self.east_west,
            self.north_south,
            self.north_up,
            self.coordinate_type,
            self.longitude,
            self.latitude,
        ]
        if hasattr(self, "origin"):
            widgets.append(self.origin)
        if active:
            self._region_lock_states = {widget: widget.isEnabled() for widget in widgets}
            for widget in widgets:
                widget.setEnabled(False)
            self.save_region_button.setEnabled(False)
            self.save_region_button.setText("保存中…")
        else:
            for widget, enabled in self._region_lock_states.items():
                widget.setEnabled(enabled)
            self._region_lock_states = {}
            if hasattr(self, "origin") and self.region is not None:
                self.origin.setEnabled(False)
            self.save_region_button.setText(self._region_save_button_text)
            self._update_region_save_button()

    def _submission_identity(self, signature):
        document = self.host.session.document
        workspace_id = None if document is None else document.workspace_id
        ref = None if self.region is None else self.region.project.ref
        return workspace_id, ref, signature

    def _submission_is_current(self, identity):
        workspace_id, ref, signature = identity
        document = self.host.session.document
        if document is None or document.workspace_id != workspace_id:
            return False
        current_ref = None if self.region is None else self.region.project.ref
        if current_ref != ref:
            return False
        try:
            return self._region_signature(verify_image=True) == signature
        except (OSError, ValueError, ValidationError):
            return False

    def save_region(self):
        if self._region_save_active or getattr(self.manager, "region_save_active", False):
            self.host.session.notify(1, "region_saving", "保存中…")
            return "busy"
        try:
            value = self._region_value()
            signature = self._region_signature(verify_image=True)
            if self.region is not None and signature == self._saved_region_signature:
                self.region_dirty = False
                self._update_region_save_button()
                self.host.session.notify(1, "region_unchanged", "内容没有变化，无需保存。")
                return "no_change"
            identity = self._submission_identity(signature)
            self._set_region_saving(True)
            region = self.manager.create_region(value) if self.region is None else self.manager.update_region(self.region.project.ref, value)
            if not self._submission_is_current(identity):
                self.host.session.notify(2, "region_save_stale", "保存失败，请检查后重试。")
                return "stale"
            self.region = region; self.region_dirty = False; self.host.load_form(); self.reload(); self.host.session.notify(1, "region_saved", "区域资料已保存。")
            return "saved"
        except (OSError, ValueError, ValidationError) as error: self._handle(error)
        finally:
            if self._region_save_active:
                self._set_region_saving(False)
            self._sync_region_dirty()
            self._refresh_header()
        return "failed"

    def _reload_wells(self):
        self.well_list.blockSignals(True); self.well_list.clear()
        wells_for_map = []
        try:
            if self.region:
                project = ProjectRecord.model_validate(self.region.project.payload())
                for record in self.manager.list_wells(project.project_id):
                    well = WellRecord.model_validate(record.payload())
                    lon = "—" if well.longitude_deg is None else f"{well.longitude_deg:.6f}"
                    lat = "—" if well.latitude_deg is None else f"{well.latitude_deg:.6f}"
                    role = " · 基准井站" if record.ref.record_id == self.region.metadata.control_well_id else ""
                    label = f"{well.well_name}{role}\nX {well.x_m:.3f} m  ·  Y {well.y_m:.3f} m\n经纬度 {lon}, {lat}"
                    self.well_list.addItem(label)
                    item = self.well_list.item(self.well_list.count()-1)
                    item.setData(Qt.ItemDataRole.UserRole, record.ref); item.setToolTip(label)
                    wells_for_map.append((well.well_name, well.x_m, well.y_m))
        finally:
            self.well_list.blockSignals(False); self.region_map.set_wells(tuple(wells_for_map)); self.well_map.set_wells(tuple(wells_for_map))
        if self.well_list.count(): self.well_list.setCurrentRow(0)

    def new_well(self):
        if self.region is None: self._handle(M1UiError("region_required", "井站资料", "请先选择并保存区域。", "请先选择并保存区域。")); return
        if not self._guard_dirty(): return
        self.current_well_ref = None; self.pending_well = None; self._saved_well_signature = None
        self.delete_well_button.setEnabled(True); self.delete_well_button.setToolTip("")
        for edit in (self.well_name, self.well_x, self.well_y, self.well_lon, self.well_lat, self.elevation, self.accuracy): edit.clear()
        self.surface.setCurrentIndex(0); self.well_dirty = True; self.begin_place_well(); self._refresh_header()

    def select_well(self, row: int):
        if self._loading or row < 0 or self.region is None: return
        if self.well_dirty and not self._guard_dirty(): return
        ref = self.well_list.item(row).data(Qt.ItemDataRole.UserRole)
        try:
            record = next(item for item in self.manager.list_wells(ProjectRecord.model_validate(self.region.project.payload()).project_id) if item.ref == ref)
            well = WellRecord.model_validate(record.payload()); self.current_well_ref = ref; self.pending_well = (well.x_m, well.y_m)
            self._loading = True
            self.well_name.setText(well.well_name); self.well_x.setText(f"{well.x_m:.6f}".rstrip("0").rstrip(".")); self.well_y.setText(f"{well.y_m:.6f}".rstrip("0").rstrip(".")); self.well_lon.setText("" if well.longitude_deg is None else str(well.longitude_deg)); self.well_lat.setText("" if well.latitude_deg is None else str(well.latitude_deg)); self.elevation.setText("" if well.ground_elevation_m is None else str(well.ground_elevation_m)); self.accuracy.setText("" if well.location_accuracy_m is None else str(well.location_accuracy_m)); self.surface.setCurrentIndex(max(0, self.surface.findData(well.surface_category_default)))
            self._saved_well_signature = self._well_signature()
            self.well_dirty = False
            is_control = ref.record_id == self.region.metadata.control_well_id
            self.delete_well_button.setEnabled(not is_control)
            self.delete_well_button.setToolTip("基准井站不能直接删除" if is_control else "")
        except (OSError, ValueError, StopIteration) as error: self._handle(error)
        finally: self._loading = False; self._refresh_header()

    def begin_place_well(self):
        if self.region is None: return
        self.well_map.set_click_enabled(True); self.host.session.notify(1, "select_well_point", "请在地图上标记井站位置。")

    def begin_edit_well(self):
        if self.current_well_ref is None:
            self.new_well(); return
        self.well_name.setFocus()
        self.host.session.notify(1, "edit_well", "可以修改井站资料；如需移动，请点击“在地图上标记”。")

    def _well_clicked(self, u: float, v: float):
        if self.region is None: return
        x, y = pixel_to_local(u, v, self.region.metadata.pixel_width, self.region.metadata.pixel_height, self.region.metadata.east_west_m, self.region.metadata.north_south_m)
        self.pending_well = (x, y); self.well_x.setText(f"{x:.6f}"); self.well_y.setText(f"{y:.6f}"); self.well_map.set_click_enabled(False); self._mark_well_dirty()

    def _well_value(self) -> WellInput:
        if self.pending_well is None: raise M1UiError("well_point_missing", "well.location", "尚未点选井站位置", "点击“在图上点选／移动”。")
        return WellInput(well_name=self.well_name.text(), x_m=float(self.pending_well[0]), y_m=float(self.pending_well[1]), longitude_deg=_parse_float(self.well_lon, "well.longitude", "经度", optional=True), latitude_deg=_parse_float(self.well_lat, "well.latitude", "纬度", optional=True), ground_elevation_m=_parse_float(self.elevation, "well.ground_elevation", "地面高程", optional=True), location_accuracy_m=_parse_float(self.accuracy, "well.location_accuracy", "定位精度", optional=True), surface_category_default=self.surface.currentData())

    def _well_signature(self):
        """Normalized engineering content; viewing/focus changes are excluded."""
        document = self.host.session.document
        workspace_id = None if document is None else document.workspace_id
        region_ref = None if self.region is None else self.region.project.ref
        point = None if self.pending_well is None else (float(self.pending_well[0]), float(self.pending_well[1]))
        def optional_number(edit, field, label):
            return _parse_float(edit, field, label, optional=True)
        return (
            workspace_id,
            region_ref,
            self.current_well_ref,
            self.well_name.text().strip(),
            point,
            optional_number(self.well_lon, "well.longitude", "经度"),
            optional_number(self.well_lat, "well.latitude", "纬度"),
            optional_number(self.elevation, "well.ground_elevation", "地面高程"),
            optional_number(self.accuracy, "well.location_accuracy", "定位精度"),
            self.surface.currentData(),
        )

    def _sync_well_dirty(self):
        if self._loading:
            return
        if self._saved_well_signature is None:
            self.well_dirty = True
        else:
            try:
                self.well_dirty = self._well_signature() != self._saved_well_signature
            except (ValueError, ValidationError):
                self.well_dirty = True

    def save_well(self):
        if self.region is None: return "failed"
        try:
            value = self._well_value(); record = self.manager.add_well(self.region.project.ref, value) if self.current_well_ref is None else self.manager.update_well(self.current_well_ref, value)
            self.current_well_ref = record.ref; self._saved_well_signature = self._well_signature(); self.well_dirty = False; self._reload_wells(); self.host.session.notify(1, "well_saved", "井站资料已保存。")
            return "saved"
        except (OSError, ValueError, ValidationError) as error:
            self._handle(error)
            return "failed"

    def cancel_well(self):
        self.well_dirty = False; self._saved_well_signature = None; self.well_map.set_click_enabled(False); self._reload_wells(); self._refresh_header()

    def delete_well(self):
        if self.current_well_ref is None: self.cancel_well(); return
        if self.region is not None and self.current_well_ref.record_id == self.region.metadata.control_well_id:
            self.host.session.notify(1, "control_well_protected", "基准井站不能直接删除。如需更换，请修改区域资料。")
            return
        reply = QMessageBox.question(self, "删除井站", "确认删除所选井站？已用于其他资料的井站不会被直接删除。", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes: return
        try: self.manager.delete_well(self.current_well_ref)
        except (OSError, ValueError) as error: self._handle(error)

    def _mark_region_dirty(self, *_):
        if not self._loading:
            self._sync_region_dirty(); self._refresh_header()

    def _mark_well_dirty(self, *_):
        if not self._loading: self._sync_well_dirty(); self._refresh_header()

    def _hover_region(self, _u: float, _v: float, x: float, y: float): self.region_cursor.setText(f"局部坐标 X={x:.3f} m，Y={y:.3f} m")
    def _hover_well(self, _u: float, _v: float, x: float, y: float): self.well_cursor.setText(f"局部坐标 X={x:.3f} m，Y={y:.3f} m")

    def _refresh_header(self):
        name = "未选择"
        if self.region is not None: name = ProjectRecord.model_validate(self.region.project.payload()).project_name
        elif self.region_name.text().strip(): name = self.region_name.text().strip() + "（新建）"
        workspace = self.host.session.document.name if self.host.session.document is not None else "未打开项目"
        self.current_block.setText("当前区块：" + workspace)
        self.region_title.setText("当前区域：" + name)
        complete = self.region is not None and self.region.metadata.control_well_id is not None and self.region.map_path.is_file()
        self.completeness.setText("基础资料状态：" + ("区域、底图和基准井站已保存" if complete else "区域资料尚未保存完整"))
        dirty = self.region_dirty or self.well_dirty
        self.dirty_badge.setText("存在未保存修改" if dirty else "无未保存修改")
        self.delete_region_button.setEnabled(self.region is not None or self.region_dirty)
        self._update_region_save_button()
