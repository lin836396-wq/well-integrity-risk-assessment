"""Engineer-facing Module 2 editor built on the frozen P1-1 business adapter.

The P1-1 widget remains available to its historical launchers and manifests.
This page changes presentation and interaction only; persistence, validation,
publication verification and model projection still belong to ScenarioWorkspace.
"""
from __future__ import annotations

from common.gas_identity import compare_components
from dataclasses import asdict
import hashlib
import math
import logging
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QGroupBox,
    QLabel,
    QLineEdit,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from modules.module1_basic_data.contracts import PublicationBundle
from modules.module1_basic_data.gas_composition import COMPONENT_CODES, PROPERTY_LIBRARY
from modules.module2_scenario.scenario import DEGADIS, STEADY, TRANSIENT, plain

from .scenario_page import LABELS, NAMES, ScenarioFieldError, ScenarioPage, parse_field
from .scenario_sources import (
    ScenarioSourceCatalog, component_rows, gas_components,
    meteorological_wind_vector,
)
from .scenario_workspace import dumps, loads
from .window import button, label
from .workspace import WorkspaceError


LOGGER = logging.getLogger(__name__)

FRIENDLY_LABELS = {
    **LABELS,
    "source_x_m": "泄漏点 X 坐标",
    "source_y_m": "泄漏点 Y 坐标",
    "source_height_m": "泄漏有效高度",
    "release_rate_kg_s": "质量泄漏率",
    "release_area_m2": "泄漏面积",
    "release_diameter_m": "圆形泄漏孔直径",
    "gas_temperature_k": "天然气温度",
    "release_duration_s": "释放持续时间",
    "mass_release_rate_kg_s": "质量释放率",
    "equivalent_source_radius_m": "等效面源半径",
    "wind_x_m_s": "气流去向 X 分量",
    "wind_y_m_s": "气流去向 Y 分量",
    "ambient_temperature_k": "环境温度",
    "ambient_pressure_pa": "环境绝对压力",
    "ambient_pressure_pa_a": "环境绝对压力",
    "components": "采用的天然气组成",
    "source_data_versions": "基础资料来源",
    "coordinate_system": "局部坐标说明",
    "gas_mixture_id": "天然气组成资料",
    "gas_mixture_version": "天然气组成资料状态",
    "regime_assessment": "气体适用性判断",
    "fixed_receptors": "监测点清单",
    "explicit_output_times_s": "指定输出时刻",
    "eval_heights_m": "评价高度",
    "release_start_time_s": "泄漏开始时间",
    "release_end_time_s": "泄漏停止时间",
    "calculation_end_time_s": "计算结束时间",
    "output_interval_s": "结果保存间隔",
    "source_parameter_provenance": "源参数依据",
    "property_validation_version": "物性核对资料",
    "case_id": "计算案例编号",
    "trace_id": "计算追溯编号",
    "source_temperature_k": "重气源温度",
    "surface_temperature_k": "地表温度",
    "m1_weather_current": "当前区域固定气象",
    "m1_gas_composition": "井站天然气组成",
    "m1_region_selection": "所属区域与井站",
}

DEGADIS_SOURCE_HELP = {
    "mass_release_rate_kg_s": "整股混合气体的质量释放率，单位 kg/s。",
    "equivalent_source_radius_m": "已有泄漏面积时按 sqrt(A/π) 带入；圆孔等于孔径的一半。无来源时请填写，单位 m。",
    "source_temperature_k": "已有场景天然气温度时带入；无来源时请填写。界面单位 ℃，求解输入单位 K。",
}

TEMPERATURE_C_FIELDS = {
    "ambient_temperature_k",
    "gas_temperature_k",
    "source_temperature_k",
    "surface_temperature_k",
}

STABILITY_TEXT = {
    "A": "A：强不稳定",
    "B": "B：不稳定",
    "C": "C：弱不稳定",
    "D": "D：中性",
    "E": "E：稳定",
    "F": "F：强稳定",
}

SURFACE_TEXT = {
    "open_country": "开阔地",
    "urban": "城市",
}

HIDDEN_SOURCE_FIELDS = {
    "coordinate_system",
    "gas_mixture_id",
    "gas_mixture_version",
    "source_data_versions",
    "regime_assessment",
}

FORBIDDEN_VISIBLE_WORDS = (
    "合同",
    "快照",
    "路由",
    "JSON",
    "Manifest",
    "claim",
    "发布包",
)


def _find_button(widget, text: str) -> QPushButton | None:
    return next((item for item in widget.findChildren(QPushButton) if item.text() == text), None)


class EngineeringScenarioPage(ScenarioPage):
    """A plain-language shell around the already validated ScenarioWorkspace."""

    def __init__(self, host):
        self._engineering_ready = False
        self._source_loading = False
        self._pending_source_records = {}
        self._region_apply_pending = False
        self._weather_apply_pending = False
        self._weather_adopted_signature = None
        self.wind_direction_edit = None
        self.wind_speed_edit = None
        self.wind_vector_note = None
        self.view_state = "empty"
        super().__init__(host)
        self.source_catalog = ScenarioSourceCatalog(host.session)
        self._engineering_ready = True
        self._install_engineering_shell()
        self.render()

    # ---- presentation shell -------------------------------------------------
    def _install_engineering_shell(self) -> None:
        title = self.findChild(QLabel, "PageTitle")
        if title is not None:
            title.setText("泄漏场景设置")
        notices = [x for x in self.findChildren(QLabel) if x.objectName() == "Notice"]
        if notices:
            notices[0].setText(
                "选择区域和井站后，气质、气象与坐标自动从基础资料继承；"
                "这里只填写本次泄漏和计算条件。"
            )
        for item in self.findChildren(QLabel):
            if item.text() == "本项目场景历史 / 输入快照":
                item.setText("已保存场景")

        replacements = {
            "新建": "新建场景",
            "复制为新场景": "复制场景",
            "采用顶部正式发布版本": "带入基础资料",
            "打开所选修订 / 快照": "打开场景",
            "保存草稿并回读": "保存场景",
            "真实校验": "检查场景",
            "创建不可变快照": "准备计算输入",
            "本页不运行；请到气体扩散分析": "开始计算",
        }
        compact_creation_buttons = []
        creation_row = None
        for old, new in replacements.items():
            found = _find_button(self, old)
            if found is not None:
                found.setText(new)
                if new in {'新建场景', '复制场景'}:
                    found.setMaximumWidth(180)
                    compact_creation_buttons.append(found)
        if len(compact_creation_buttons) == 2:
            for index in range(self.layout().count()):
                candidate = self.layout().itemAt(index).layout()
                if (isinstance(candidate, QHBoxLayout) and
                        all(candidate.indexOf(control) >= 0 for control in compact_creation_buttons)):
                    creation_row = candidate
                    break
        adopt_button = _find_button(self, "带入基础资料")
        if adopt_button is not None:
            adopt_button.hide()
        self.save_button = _find_button(self, "保存场景")
        self.prepare_button = _find_button(self, "准备计算输入")
        self.run_button = _find_button(self, "开始计算") or _find_button(self, "运行（P1-2未接通）")
        if self.run_button is not None:
            self.run_button.setText("开始计算")
            self.run_button.setEnabled(False)
            self.run_button.setToolTip("本页仅设置和保存场景；计算入口保持独立。")

        self.state_frame = QFrame()
        self.state_frame.setObjectName("Card")
        state_layout = QVBoxLayout(self.state_frame)
        state_layout.setContentsMargins(12, 8, 12, 8)
        self.state_label = label("当前状态：未选择场景", "Subtitle")
        self.assignment_label = label("所属区域：尚未带入　｜　所属井站：尚未带入")
        self.assignment_label.setWordWrap(True)
        self.base_label = label("基础资料：尚未带入。气质、气象和坐标将从模块1自动继承。", "Notice")
        self.base_label.setWordWrap(True)
        state_layout.addWidget(self.state_label)
        state_layout.addWidget(self.assignment_label)
        state_layout.addWidget(self.base_label)
        self.layout().insertWidget(2, self.state_frame)

        right_layout = self.tabs.parentWidget().layout()
        meta = None
        for index in range(right_layout.count()):
            candidate = right_layout.itemAt(index).layout()
            if isinstance(candidate, QFormLayout) and candidate.labelForField(self.description) is not None:
                meta = candidate
                break
        if meta is not None:
            taken = meta.takeRow(self.description)
            if taken.fieldItem is not None and taken.fieldItem.widget() is not None:
                self.description = taken.fieldItem.widget()
            self.description_group = QGroupBox("场景说明（选填）")
            self.description_group.setCheckable(True)
            self.description_group.setChecked(False)
            description_layout = QVBoxLayout(self.description_group)
            description_layout.setContentsMargins(10, 6, 10, 6)
            description_layout.addWidget(self.description)
            self.description.hide()
            self.description_group.toggled.connect(self.description.setVisible)
            right_layout.insertWidget(right_layout.indexOf(self.tabs), self.description_group)

        self.edit_button = button("编辑场景", lambda: self.safe(self.edit_current))
        self.cancel_button = button("取消", lambda: self.safe(self.cancel_edit))
        self.delete_button = button("删除场景", lambda: self.safe(self.delete_current))
        self.delete_button.setEnabled(False)
        self.delete_button.setToolTip("移出当前项目的场景列表；既有计算记录仍保留。")
        action_row = creation_row or QHBoxLayout()
        action_row.addWidget(self.edit_button)
        action_row.addWidget(self.cancel_button)
        action_row.addWidget(self.delete_button)
        action_row.addStretch(1)
        if creation_row is None:
            self.layout().insertLayout(5, action_row)

    def _set_form_state(self) -> None:
        has_doc = self.doc is not None
        # A changed confirmation is also a pending scene revision. Recover the
        # old view+dirty state without re-rendering (which would lose typed text).
        if has_doc and self.dirty and self.view_state == "view" and not self.host.session.readonly:
            self.view_state = "edit"
        writable = has_doc and not self.host.session.readonly and self.view_state in ("new", "edit")
        self.state_label.setText(
            {
                "empty": "当前状态：未选择场景",
                "view": "当前状态：查看",
                "new": "当前状态：新建",
                "edit": "当前状态：编辑",
            }.get(self.view_state, "当前状态：查看")
        )
        self.name.setEnabled(writable)
        self.description.setEnabled(writable)
        for editor, _ in self.editors.values():
            if editor.property("baseLocked"):
                editor.setEnabled(False)
            else:
                editor.setEnabled(writable)
        for editor in (self.wind_mode, self.rose, self.execution):
            editor.setEnabled(writable)
        self.edit_button.setEnabled(has_doc and self.view_state == "view" and not self.host.session.readonly)
        self.cancel_button.setEnabled(has_doc and self.view_state in ("new", "edit"))
        saved = bool(has_doc and self.doc.scenario.scenario_id in self.saved_docs)
        self.delete_button.setEnabled(saved and self.view_state == "view" and not self.host.session.readonly)
        if self.save_button is not None:
            self.save_button.setEnabled(writable and self.dirty)
        if self.prepare_button is not None:
            self.prepare_button.setEnabled(has_doc and not self.dirty and not self.host.session.readonly)
        if hasattr(self, "range_mode"):
            self._update_source_enabled()

    def _set_default_status(self) -> None:
        if self.doc is None:
            self.status.setText("请选择模型后新建场景，或从左侧打开已保存场景。")
        elif self.dirty and self.view_state == "new":
            self.status.setText("当前为新建状态，场景尚未保存。")
        elif self.dirty:
            self.status.setText("当前修改尚未保存。")
        else:
            self.status.setText("场景已保存；检查参数或准备计算输入不会自动启动计算。")

    def _publication_bundle(self) -> PublicationBundle | None:
        if self.doc is None or self.doc.publication is None:
            return None
        try:
            ref = self.doc.publication
            if ref.bundle_file:
                return PublicationBundle.from_json(Path(ref.bundle_file).read_text(encoding="utf-8"))
            workspace = self.host.session.document
            if workspace is None:
                return None
            from modules.module1_basic_data.repositories import SQLiteRepository

            repo = SQLiteRepository(workspace.m1_database, readonly=True)
            try:
                stored = repo.get_bundle(ref.bundle_id)
                return stored if isinstance(stored, PublicationBundle) else PublicationBundle.from_json(stored)
            finally:
                repo.close()
        except (OSError, ValueError, TypeError) as exc:
            LOGGER.warning("Unable to read adopted Module 1 context for display: %s", exc)
            return None

    def _refresh_assignment(self) -> None:
        bundle = self._publication_bundle()
        if self.doc is None:
            self.assignment_label.setText("所属区域：尚未选择　｜　所属井站：尚未选择")
            self.base_label.setText("基础资料：尚未带入。")
            return
        if bundle is None:
            self.assignment_label.setText("所属区域：尚未带入　｜　所属井站：尚未带入")
            self.base_label.setText(
                "请先在项目顶部选择合格的基础资料，再点击“带入基础资料”。"
                "缺少资料时不会自动填零。"
            )
            return
        context = bundle.payload
        well = context.well_default
        mixture = context.gas_mixture
        self.assignment_label.setText(
            f"所属区域：现有正式资料未提供区域名称　｜　所属井站：{well.well_name}"
        )
        surface = {"open_country": "开阔地", "urban": "城市"}.get(
            well.surface_category_default, "未提供"
        )
        self.base_label.setText(
            f"已带入：井站局部坐标、天然气组成“{mixture.mixture_name}”、局部坐标说明、"
            f"地表类别（{surface}）。泄漏高度、泄漏率和气象条件仍需填写；本次采用值只保存到当前场景。"
        )

    def _polish_forms(self) -> None:
        tabs = {
            "源项与气象": "泄漏参数",
            "网格与时刻": "计算设置",
            "来源与专属参数": "采用资料",
            "风况 / 执行选项": "运行设置",
            "校验 / 逐条确认": "检查结果",
        }
        for index in range(self.tabs.count()):
            current = self.tabs.tabText(index)
            if current in tabs:
                self.tabs.setTabText(index, tabs[current])

        for key, (editor, definition) in self.editors.items():
            if key in TEMPERATURE_C_FIELDS and isinstance(editor, QLineEdit):
                text = editor.text().strip()
                if text:
                    try:
                        value_c = float(text) - 273.15
                    except ValueError:
                        pass
                    else:
                        editor.blockSignals(True)
                        editor.setText(f"{value_c:.12g}")
                        editor.blockSignals(False)
            if key == "stability_class" and isinstance(editor, QComboBox):
                self._configure_named_combo(editor, STABILITY_TEXT)
            elif key == "surface_category" and isinstance(editor, QComboBox):
                self._configure_named_combo(editor, SURFACE_TEXT)
            editor.setToolTip(self._field_help(key))
            if self.active_mode == DEGADIS and key in DEGADIS_SOURCE_HELP:
                title = FRIENDLY_LABELS[key]
                editor.setPlaceholderText(f"请填写{title}")
                editor.setAccessibleName(f"{title}（{self._friendly_unit(key)}）")
                editor.setToolTip(DEGADIS_SOURCE_HELP[key])
            editor.setProperty("baseLocked", key in HIDDEN_SOURCE_FIELDS)
            form = self._form_for(editor)
            caption = form.labelForField(editor) if form is not None else None
            if key in HIDDEN_SOURCE_FIELDS or key in {
                "source_x_m", "source_y_m", "wind_x_m_s", "wind_y_m_s",
                "wind_reference_height_m", "stability_class", "ambient_temperature_k",
                "ambient_pressure_pa", "surface_category",
            }:
                editor.hide()
                if caption is not None:
                    caption.hide()
                continue
            if caption is not None:
                required = " *" if definition["required"] else ""
                caption.setText(f"{FRIENDLY_LABELS.get(key, key)}{required} [{self._friendly_unit(key)}]")

        self.wind_mode.blockSignals(True)
        current = self.doc.scenario.wind_input_mode if self.doc else "manual"
        self.wind_mode.clear()
        self.wind_mode.addItem("手工填写", "manual")
        self.wind_mode.addItem("采用风玫瑰联合风况", "wind_rose")
        self.wind_mode.setCurrentIndex(max(0, self.wind_mode.findData(current)))
        self.wind_mode.blockSignals(False)
        self.rose.setToolTip("填写已登记的一组联合风况；当前模块1气象资料尚未接入自动带入。")
        self.execution.setToolTip("动态烟羽和重气扩散的运行资源设置；稳态高斯无需填写。")
        for editor in (self.rose, self.execution):
            if editor.toPlainText().strip() == "null":
                editor.blockSignals(True)
                editor.clear()
                editor.blockSignals(False)
        for editor, text in (
            (self.wind_mode, "风况来源"),
            (self.rose, "风玫瑰采用项（按页面示例格式）"),
            (self.execution, "运行资源设置（按模型要求填写）"),
        ):
            form = self._form_for(editor)
            caption = form.labelForField(editor) if form is not None else None
            if caption is not None:
                caption.setText(text)

        # The inherited explanatory text is accurate but developer-facing.
        for item in self.findChildren(QLabel):
            text = item.text()
            if "null表示尚未配置" in text:
                item.setText("稳态高斯无需运行资源设置；动态烟羽和重气扩散必须按模型要求明确填写。")
            elif "正式发布" in text or "冻结诊断合同" in text:
                item.setText(
                    "气体组成与坐标资料只能从已确认的基础资料带入；其余采用值须有工程依据。"
                    if self.mode.currentData() != DEGADIS
                    else "重气计算使用当前已保存场景参数，并与本次任务绑定。"
                )
        self._install_wind_controls()
        self._build_source_tab()
        for unwanted in ("气体及采用资料", "风况与运行设置", "采用资料", "运行设置"):
            index = next((i for i in range(self.tabs.count()) if self.tabs.tabText(i) == unwanted), -1)
            if index >= 0:
                self.tabs.removeTab(index)

    @staticmethod
    def _configure_named_combo(combo: QComboBox, labels: dict[str, str]) -> None:
        current = combo.currentData() or combo.currentText()
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("未设置", None)
        for value, text in labels.items():
            combo.addItem(text, value)
        index = combo.findData(current)
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.blockSignals(False)

    @staticmethod
    def _meteorological_from_vector(ux: float, uy: float) -> tuple[float, float]:
        speed = math.hypot(ux, uy)
        if speed <= 0.0:
            return 0.0, speed
        return math.degrees(math.atan2(-ux, -uy)) % 360.0, speed

    def _install_wind_controls(self) -> None:
        self.wind_direction_edit = None
        self.wind_speed_edit = None
        self.wind_vector_note = None
        if "wind_x_m_s" not in self.editors:
            return
        x_editor = self.editors["wind_x_m_s"][0]
        y_editor = self.editors["wind_y_m_s"][0]
        try:
            ux = float(x_editor.text())
            uy = float(y_editor.text())
            direction, speed = self._meteorological_from_vector(ux, uy)
            direction_text, speed_text = f"{direction:.12g}", f"{speed:.12g}"
        except (TypeError, ValueError):
            values = plain(self.doc.scenario.model_parameters.values) if self.doc else {}
            if (self.active_mode == DEGADIS and values.get('diagnostic_only') is True and
                    values.get('coordinate_system') == 'local_downwind_crosswind' and
                    type(values.get('wind_speed_at_reference_height_m_s')) in (int, float)):
                # Legacy official diagnostic files predate the explicit map wind
                # vector. Their local downwind axis is +X; keep them readable.
                direction_text = '270'
                speed_text = f"{float(values['wind_speed_at_reference_height_m_s']):.12g}"
            else:
                direction_text = speed_text = ""
        form = self._form_for(x_editor)
        if form is None:
            return
        self.wind_direction_edit = QLineEdit(direction_text)
        self.wind_speed_edit = QLineEdit(speed_text)
        self.wind_direction_edit.setAccessibleName("气象来向 角度")
        self.wind_speed_edit.setAccessibleName("当前采用风速 米每秒")
        self.wind_direction_edit.setToolTip("气象来向：0°为北风，顺时针增加。")
        self.wind_speed_edit.setToolTip("本次场景采用的水平风速。")
        self.wind_direction_edit.textEdited.connect(self._adopted_wind_changed)
        self.wind_speed_edit.textEdited.connect(self._adopted_wind_changed)
        form.addRow("气象来向 [°]", self.wind_direction_edit)
        form.addRow("当前采用风速 [m/s]", self.wind_speed_edit)
        self.wind_vector_note = label("")
        self.wind_vector_note.setWordWrap(True)
        form.addRow("自动计算", self.wind_vector_note)
        for component in (x_editor, y_editor):
            component.setReadOnly(True)
            component.setToolTip("根据当前采用风速和气象来向自动计算；X轴向东、Y轴向北。")
        self._refresh_wind_vector_note()

    def _set_adopted_wind(self, direction_deg: float, speed_m_s: float) -> None:
        if self.wind_direction_edit is None or self.wind_speed_edit is None:
            return
        for editor, value in (
            (self.wind_direction_edit, direction_deg),
            (self.wind_speed_edit, speed_m_s),
        ):
            editor.blockSignals(True)
            editor.setText(f"{float(value):.12g}")
            editor.blockSignals(False)
        ux, uy = meteorological_wind_vector(float(direction_deg), float(speed_m_s))
        self._set_parameter("wind_x_m_s", ux)
        self._set_parameter("wind_y_m_s", uy)
        self._refresh_wind_vector_note()

    def _adopted_wind_changed(self, *_):
        try:
            direction = float(self.wind_direction_edit.text())
            speed = float(self.wind_speed_edit.text())
            ux, uy = meteorological_wind_vector(direction, speed)
        except (TypeError, ValueError):
            self.wind_vector_note.setText("请补齐有效的气象来向和风速；未知分量不会用0代替。")
        else:
            self._set_parameter("wind_x_m_s", ux)
            self._set_parameter("wind_y_m_s", uy)
            self._refresh_wind_vector_note()
        self.mark()

    def _refresh_wind_vector_note(self) -> None:
        if self.wind_vector_note is None:
            return
        try:
            direction = float(self.wind_direction_edit.text())
            speed = float(self.wind_speed_edit.text())
            ux, uy = meteorological_wind_vector(direction, speed)
        except (TypeError, ValueError):
            self.wind_vector_note.setText("请补齐有效的气象来向和风速；未知分量不会用0代替。")
            return
        downwind = (direction + 180.0) % 360.0
        self.wind_vector_note.setText(
            f"气流去向 {downwind:g}°；沿扩散方向风速 {speed:g} m/s；"
            f"X分量 {ux:g} m/s，Y分量 {uy:g} m/s。根据当前风况自动计算。"
        )

    # ---- Module-1 sources and scene-local adopted values -------------------
    def _source_record(self, source_type: str):
        if self.doc is None:
            return None
        return next((plain(item) for item in self.doc.scenario.upstream_records
                     if item.get("source_type") == source_type), None)

    @staticmethod
    def _find_combo_data(combo: QComboBox, value) -> int:
        return next((index for index in range(combo.count())
                     if combo.itemData(index) == value), -1)

    def _build_source_tab(self) -> None:
        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(10, 10, 10, 10)
        root.addWidget(label(
            "选择区域和井站。天然气组成、固定气象与局部坐标自动从基础资料继承，"
            "不会反向修改基础资料。", "Notice"
        ))
        form = QFormLayout()
        self.region_combo = QComboBox()
        self.station_combo = QComboBox()
        self.range_mode = QComboBox()
        self.range_mode.addItem("使用地图范围", "map")
        self.range_mode.addItem("自定义计算范围", "custom")
        form.addRow("所属区域", self.region_combo)
        form.addRow("泄漏井站", self.station_combo)
        # The model fields in “计算设置” are the single source of truth.  An
        # earlier shell created a second, hidden set of boundary editors here;
        # collection then copied those values over the visible fields and made
        # user edits appear to be ignored.
        self.range_edits = {
            key: self.editors[key][0]
            for key in (
                "domain_x_min_m", "domain_x_max_m",
                "domain_y_min_m", "domain_y_max_m",
            )
            if key in self.editors
        }
        self.range_status = label("")
        self.range_status.setWordWrap(True)
        self.range_to_m1_button = button(
            "前往基础数据管理修改",
            lambda: self.safe(self._go_to_region_map),
        )
        range_control = QWidget()
        range_control_layout = QHBoxLayout(range_control)
        range_control_layout.setContentsMargins(0, 0, 0, 0)
        range_control_layout.addWidget(self.range_mode)
        range_control_layout.addWidget(self.range_status, 1)
        range_control_layout.addWidget(self.range_to_m1_button)
        calculation_form = self._form_for(next(iter(self.range_edits.values()), None))
        if calculation_form is not None:
            calculation_form.insertRow(0, "范围来源", range_control)
        else:
            form.addRow("扩散计算范围", range_control)
        self.coordinate_note = label("尚未选择区域。")
        self.coordinate_note.setWordWrap(True)
        form.addRow("坐标说明", self.coordinate_note)
        root.addLayout(form)

        gas_form = QFormLayout()
        self.gas_combo = QComboBox()
        self.gas_table = QTableWidget(len(COMPONENT_CODES), 2)
        self.gas_table.setHorizontalHeaderLabels(("组分名称", "含量（mol%）"))
        self.gas_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.gas_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.gas_table.setMinimumHeight(220)
        self.gas_total = label("当前合计：0.0000 mol%　｜　尚未输入组成")

        weather_form = QFormLayout()
        self.weather_combo = QComboBox()
        self.wind_condition_combo = QComboBox()
        self.weather_summary = label("尚未选择气象资料。")
        self.weather_summary.setWordWrap(True)
        self.reapply_weather_button = button(
            "重新带入所选风况", lambda: self.safe(self._reapply_weather_defaults)
        )
        weather_form.addRow("基础气象资料", self.weather_combo)
        weather_form.addRow("本次采用风况", self.wind_condition_combo)
        weather_form.addRow(self.weather_summary)
        weather_form.addRow(self.reapply_weather_button)
        root.addLayout(weather_form)
        adopted_group = QFrame()
        adopted_group.setObjectName("Card")
        adopted_layout = QVBoxLayout(adopted_group)
        adopted_layout.setContentsMargins(10, 8, 10, 8)
        adopted_layout.addWidget(label("采用基础资料（自动继承）", "Subtitle"))
        self.adopted_summary = label("正在读取当前区域资料……")
        self.adopted_summary.setWordWrap(True)
        adopted_layout.addWidget(self.adopted_summary)
        self.reapply_gas_button=button('重新采用当前井站气质',lambda:self.safe(self._reapply_gas))
        adopted_layout.addWidget(self.reapply_gas_button)
        root.addWidget(adopted_group)

        self.source_limit = label("")
        self.source_limit.setWordWrap(True)
        root.addWidget(self.source_limit)
        root.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        self.tabs.insertTab(0, scroll, "基础资料与计算范围")

        self._source_loading = True
        try:
            self._populate_source_controls()
        finally:
            self._source_loading = False
        self._weather_adopted_signature = self._selected_weather_signature()
        self.region_combo.currentIndexChanged.connect(self._region_selection_changed)
        self.station_combo.currentIndexChanged.connect(self._station_selection_changed)
        self.gas_combo.currentIndexChanged.connect(self._gas_selection_changed)
        self.weather_combo.currentIndexChanged.connect(self._weather_selection_changed)
        self.wind_condition_combo.currentIndexChanged.connect(self._wind_condition_changed)
        self.range_mode.currentIndexChanged.connect(self._range_mode_changed)
        estimate_updater = getattr(self, "_update_frame_estimate", None)
        if estimate_updater is not None:
            for edit in self.range_edits.values():
                edit.textEdited.connect(estimate_updater)
        self.gas_table.itemChanged.connect(self._gas_cell_changed)
        self.gas_table.itemDelegate().closeEditor.connect(
            lambda *_: self._sort_gas_rows_after_edit()
        )
        self._update_source_enabled()

    def _populate_source_controls(self) -> None:
        self.region_combo.addItem("请选择区域", None)
        self.gas_combo.addItem("请选择已保存组成，或在下表录入", None)
        self.weather_combo.addItem("请选择已保存气象资料", None)
        self.wind_condition_combo.addItem("请选择一组风况", None)
        self._regions = { (item.aggregate_id, item.version): item
                         for item in self.source_catalog.regions() }
        saved_region = self._source_record("m1_region_selection")
        if saved_region:
            key = (saved_region.get("record_id"), int(saved_region.get("version", 0)))
            if key not in self._regions:
                try:
                    self._regions[key] = self.source_catalog.region(*key)
                except (OSError, ValueError):
                    pass
        for key, region in sorted(self._regions.items(), key=lambda item: item[1].name):
            self.region_combo.addItem(region.name, key)
        if saved_region:
            index = self._find_combo_data(
                self.region_combo,
                (saved_region.get("record_id"), int(saved_region.get("version", 0))),
            )
            if index >= 0:
                self.region_combo.setCurrentIndex(index)
        self._populate_region_dependents(saved_region)
        self._populate_gas_table()

    def _populate_region_dependents(self, saved_region=None) -> None:
        region = self.region_combo.currentData()
        source = self._regions.get(region)
        self.station_combo.clear()
        self.station_combo.addItem("请选择井站", None)
        if source is None:
            self.coordinate_note.setText("尚未选择区域。")
            return
        selected_station = (saved_region or {}).get("station_id")
        for station in source.stations:
            self.station_combo.addItem(station.name, station.station_id)
        index = self.station_combo.findData(selected_station) if selected_station else -1
        if index < 0 and self.station_combo.count() == 2:
            index = 1
        if index >= 0:
            self.station_combo.setCurrentIndex(index)
        axis_x = source.coordinate_system.get("x_axis_direction", "东")
        axis_y = source.coordinate_system.get("y_axis_direction", "北")
        origin = source.coordinate_system.get("origin_description", "区域底图左下角")
        self.coordinate_note.setText(
            f"继承区域坐标：原点为{origin}，X轴向{axis_x}、Y轴向{axis_y}，单位m。"
        )
        range_mode = (saved_region or {}).get("range_mode", "map")
        self.range_mode.setCurrentIndex(max(0, self.range_mode.findData(range_mode)))
        values = plain(self.doc.scenario.model_parameters.values) if self.doc else {}
        bounds = {
            "domain_x_min_m": source.x_min_m,
            "domain_x_max_m": source.x_max_m,
            "domain_y_min_m": source.y_min_m,
            "domain_y_max_m": source.y_max_m,
        }
        if range_mode == "custom":
            bounds = {key: values.get(key, value) for key, value in bounds.items()}
        for key, value in bounds.items():
            if key in self.range_edits:
                self.range_edits[key].setText(f"{float(value):g}")
        self._populate_gas_choices(source, self.station_combo.currentData())
        self._populate_weather_choices(source)

    def _populate_gas_choices(self, region, station_id) -> None:
        saved = self._source_record("m1_gas_composition")
        self.gas_combo.blockSignals(True)
        self.gas_combo.clear()
        self.gas_combo.addItem("自动继承井站气质", None)
        if region is not None and station_id:
            resolution = self.source_catalog.current_gas(
                region, station_id, (saved or {}).get("record_id")
            )
            self._gas_resolution = resolution
            if resolution.record is not None:
                self.gas_combo.addItem(resolution.record.name, resolution.record)
                self.gas_combo.setCurrentIndex(1)
                self._populate_gas_table(gas_components(resolution.record))
        self.gas_combo.blockSignals(False)
        self._update_adopted_summary()

    def _populate_weather_choices(self, region) -> None:
        saved = self._source_record("m1_weather_record")
        self._weather_updated_note = ""
        self.weather_combo.blockSignals(True)
        self.weather_combo.clear()
        self.weather_combo.addItem("自动继承区域固定气象", None)
        if region is not None:
            resolution = self.source_catalog.current_weather(region)
            self._weather_resolution = resolution
            records = self.source_catalog.weather_records(region)
            saved_identity = None if not saved else (
                saved.get("record_id"), int(saved.get("version", 0))
            )
            if saved_identity and not any((r.weather_id, r.version) == saved_identity for r in records):
                try:
                    historical = self.source_catalog.weather.get(*saved_identity)
                    if (region.aggregate_id, region.version) in {
                        (r.region_id, r.region_version) for r in historical.regions
                    }:
                        records = (*records, historical)
                except (OSError, ValueError):
                    # Never substitute another version for a missing reference.
                    pass
            default_identity = None if resolution.record is None else (
                resolution.record.weather_id, resolution.record.version
            )
            for record in records:
                self.weather_combo.addItem(record.name, record)
                identity = (record.weather_id, record.version)
                if identity == (saved_identity or default_identity):
                    self.weather_combo.setCurrentIndex(self.weather_combo.count() - 1)
        self.weather_combo.blockSignals(False)
        self._populate_wind_conditions(saved)
        # Reopening is not a new adoption. Keep the persisted scenario values,
        # even when the source's current version has changed.
        if not saved:
            self._apply_weather_defaults()
        self._update_adopted_summary()

    def _update_adopted_summary(self) -> None:
        if not hasattr(self, "adopted_summary"):
            return
        region = self._regions.get(self.region_combo.currentData()) if hasattr(self, "_regions") else None
        station = self.station_combo.currentText() if hasattr(self, "station_combo") else ""
        gas = getattr(self, "_gas_resolution", None)
        weather = getattr(self, "_weather_resolution", None)
        gas_text = (f"{gas.record.name}（版本{gas.record.version}）" if gas and gas.record else
                    (gas.message if gas else "尚未选择井站"))
        weather_text = (self.weather_summary.text() if self.weather_combo.currentData() is not None else
                        (weather.message if weather else "尚未选择区域"))
        update_note = getattr(self, "_weather_updated_note", "")
        if update_note:
            weather_text += "\n" + update_note
        coordinate = self.coordinate_note.text() if region else "尚未选择区域"
        self.adopted_summary.setText(
            f"井站：{station or '未选择'}\n天然气组成：{gas_text}\n"
            f"区域固定气象：{weather_text}\n坐标：{coordinate}"
        )

    def _populate_wind_conditions(self, saved=None) -> None:
        record = self.weather_combo.currentData()
        self.wind_condition_combo.blockSignals(True)
        self.wind_condition_combo.clear()
        self.wind_condition_combo.addItem("请选择一组风况", None)
        if record is not None:
            if record.mode == "representative":
                self.wind_condition_combo.addItem("代表风况", ("representative", 0))
            else:
                for index, condition in enumerate(record.wind_rose_rows):
                    self.wind_condition_combo.addItem(condition.display_name, ("wind_rose", index))
        selected = (saved or {}).get("condition_index")
        if selected is not None:
            mode = "representative" if record and record.mode == "representative" else "wind_rose"
            index = self._find_combo_data(self.wind_condition_combo, (mode, int(selected)))
            if index >= 0:
                self.wind_condition_combo.setCurrentIndex(index)
        elif self.wind_condition_combo.count() == 2:
            self.wind_condition_combo.setCurrentIndex(1)
        self.wind_condition_combo.blockSignals(False)
        self._update_weather_summary()

    def _populate_gas_table(self, components=None) -> None:
        if components is None:
            values = plain(self.doc.scenario.model_parameters.values) if self.doc else {}
            components = values.get("components", ())
        rows = component_rows(components)
        properties = {item.code: item for item in PROPERTY_LIBRARY}
        order = sorted(
            COMPONENT_CODES,
            key=lambda code: (0 if code in rows and rows[code][0] > 0.0 else 1,
                              COMPONENT_CODES.index(code)),
        )
        self._render_gas_rows(order, rows)
        self._gas_source_signature = self._gas_signature()
        self._update_gas_total()

    def _render_gas_rows(self, order, rows) -> None:
        properties = {item.code: item for item in PROPERTY_LIBRARY}
        self.gas_table.blockSignals(True)
        try:
            self.gas_table.setRowCount(len(order))
            for row, code in enumerate(order):
                prop = properties[code]
                name = QTableWidgetItem(f"{code} · {prop.name_zh}")
                name.setFlags(name.flags() & ~Qt.ItemFlag.ItemIsEditable)
                amount = QTableWidgetItem()
                if code in rows:
                    percent, mass, _name = rows[code]
                    amount.setText(f"{percent:.12g}")
                    amount.setData(Qt.ItemDataRole.UserRole, mass)
                elif prop.molar_mass_g_mol is not None:
                    amount.setData(Qt.ItemDataRole.UserRole, prop.molar_mass_g_mol / 1000.0)
                name.setData(Qt.ItemDataRole.UserRole, code)
                self.gas_table.setItem(row, 0, name)
                self.gas_table.setItem(row, 1, amount)
        finally:
            self.gas_table.blockSignals(False)

    def _gas_rows_by_code(self):
        result = {}
        for row in range(self.gas_table.rowCount()):
            name = self.gas_table.item(row, 0)
            amount = self.gas_table.item(row, 1)
            if name is None:
                continue
            code = name.data(Qt.ItemDataRole.UserRole)
            if code not in COMPONENT_CODES:
                continue
            text = amount.text() if amount is not None else ""
            mass = amount.data(Qt.ItemDataRole.UserRole) if amount is not None else None
            display_name = next(item.name_zh for item in PROPERTY_LIBRARY if item.code == code)
            result[code] = (text, mass, display_name)
        return result

    def _sort_gas_rows_after_edit(self) -> None:
        rows = self._gas_rows_by_code()
        order = sorted(
            COMPONENT_CODES,
            key=lambda code: (
                0 if self._positive_gas_text(rows.get(code, ("", None, ""))[0]) else 1,
                COMPONENT_CODES.index(code),
            ),
        )
        converted = {}
        for code, (text, mass, name) in rows.items():
            converted[code] = (text, mass, name)
        self.gas_table.blockSignals(True)
        try:
            self.gas_table.setRowCount(len(order))
            for row, code in enumerate(order):
                prop = next(item for item in PROPERTY_LIBRARY if item.code == code)
                name = QTableWidgetItem(f"{code} · {prop.name_zh}")
                name.setFlags(name.flags() & ~Qt.ItemFlag.ItemIsEditable)
                name.setData(Qt.ItemDataRole.UserRole, code)
                amount = QTableWidgetItem(converted.get(code, ("", None, ""))[0])
                mass = converted.get(code, ("", None, ""))[1]
                if mass is None and prop.molar_mass_g_mol is not None:
                    mass = prop.molar_mass_g_mol / 1000.0
                amount.setData(Qt.ItemDataRole.UserRole, mass)
                self.gas_table.setItem(row, 0, name)
                self.gas_table.setItem(row, 1, amount)
        finally:
            self.gas_table.blockSignals(False)
        self._update_gas_total()

    @staticmethod
    def _positive_gas_text(text: str) -> bool:
        try:
            value = float(text)
        except (TypeError, ValueError):
            return False
        return math.isfinite(value) and value > 0.0

    def _update_source_enabled(self) -> None:
        writable = self.doc is not None and self.view_state in ("new", "edit") and not self.host.session.readonly
        supported = writable and self.mode.currentData() != DEGADIS
        for widget in (self.region_combo, self.station_combo, self.range_mode):
            widget.setEnabled(supported)
        for widget in (self.gas_combo, self.gas_table, self.weather_combo,
                       self.wind_condition_combo, self.reapply_weather_button):
            widget.setEnabled(False)
        for widget in (self.weather_combo, self.wind_condition_combo, self.reapply_weather_button,
                       self.wind_direction_edit, self.wind_speed_edit):
            if widget is not None:
                widget.setEnabled(supported)
        custom = supported and self.range_mode.currentData() == "custom"
        for edit in self.range_edits.values():
            edit.setEnabled(custom)
        if hasattr(self, "range_status"):
            if self.range_mode.currentData() == "custom":
                self.range_status.setText(
                    "可编辑下方四个边界；仍沿用基础区域的局部坐标原点、方向和单位。"
                )
            else:
                self.range_status.setText("采用基础数据管理中的区域范围。")
        if hasattr(self, "range_to_m1_button"):
            self.range_to_m1_button.setVisible(
                self.range_mode.currentData() == "map" and self.mode.currentData() != DEGADIS
            )
        if self.mode.currentData() == DEGADIS:
            self.source_limit.setText("重气场景沿用选模时冻结的区域、井站、气质、气象和局部坐标；普通刷新不会改写计算输入。")
        else:
            self.source_limit.setText(
                "新计算采用模块1当前资料；历史计算结果继续保留当时的气质、气象和坐标记录。"
            )

    def _source_changed(self, *_):
        if self._source_loading:
            return
        self.mark()
        self._update_source_enabled()

    def _region_selection_changed(self, *_):
        if self._source_loading:
            return
        self._source_loading = True
        try:
            self._populate_region_dependents()
        finally:
            self._source_loading = False
        self._region_apply_pending = True
        self._apply_region_defaults()
        self._source_changed()

    def _station_selection_changed(self, *_):
        if self._source_loading:
            return
        region = self._regions.get(self.region_combo.currentData())
        self._source_loading = True
        try:
            self._populate_gas_choices(region, self.station_combo.currentData())
            if self.gas_combo.currentData() is None:
                self._populate_gas_table([])
        finally:
            self._source_loading = False
        self._region_apply_pending = True
        self._apply_region_defaults()
        self._source_changed()

    def _gas_selection_changed(self, *_):
        if self._source_loading:
            return
        record = self.gas_combo.currentData()
        if record is not None:
            self._populate_gas_table(gas_components(record))
        self._source_changed()

    def _reapply_gas(self):
        region=self._regions.get(self.region_combo.currentData())
        if region is None:raise ValueError('请先选择区域和井站。')
        resolution=self.source_catalog.current_gas(region,self.station_combo.currentData())
        if resolution.record is None:raise ValueError(resolution.message)
        self._populate_gas_choices(region,self.station_combo.currentData())
        self._populate_gas_table(gas_components(resolution.record));self._source_changed()
        self.adopted_summary.setText('已显式采用当前井站气质。请保存场景、检查限制并准备新计算输入；历史快照保持不变。')

    def _weather_selection_changed(self, *_):
        if self._source_loading:
            return
        self._source_loading = True
        try:
            self._populate_wind_conditions()
        finally:
            self._source_loading = False
        self._weather_apply_pending = True
        if self._weather_has_manual_adjustment():
            self.weather_summary.setText(
                "已切换气象资料；当前场景手动采用值已保留。"
                "如需覆盖，请点击“重新带入所选风况”。"
            )
        else:
            self._apply_weather_defaults()
        self._source_changed()

    def _wind_condition_changed(self, *_):
        if self._source_loading:
            return
        self._update_weather_summary()
        self._weather_apply_pending = True
        if self.weather_combo.currentData() is not None and self.weather_combo.currentData().mode == "wind_rose":
            self._apply_weather_defaults()
        elif self._weather_has_manual_adjustment():
            self.weather_summary.setText(
                "已切换风况；当前场景手动采用值已保留。"
                "如需覆盖，请点击“重新带入所选风况”。"
            )
        else:
            self._apply_weather_defaults()
        self._source_changed()
        self._update_adopted_summary()

    def _range_mode_changed(self, *_):
        if self._source_loading:
            return
        if self.range_mode.currentData() == "map":
            source = self._regions.get(self.region_combo.currentData())
            if source:
                for key, value in {
                    "domain_x_min_m": source.x_min_m,
                    "domain_x_max_m": source.x_max_m,
                    "domain_y_min_m": source.y_min_m,
                    "domain_y_max_m": source.y_max_m,
                }.items():
                    self.range_edits[key].setText(f"{value:g}")
        self._source_changed()

    def _go_to_region_map(self) -> None:
        """Open Module 1 without discarding the unfinished scene form."""
        self.host.current_page = 1
        self.host.stack.setCurrentIndex(1)
        if hasattr(self.host, "m1_data"):
            self.host.m1_data.reload()
            tabs = getattr(self.host.m1_data, "tabs", None)
            if tabs is not None:
                index = next(
                    (i for i in range(tabs.count()) if tabs.tabText(i) == "区域与地图"),
                    -1,
                )
                if index >= 0:
                    tabs.setCurrentIndex(index)
        self.host.refresh()
        self.host.status.setText(
            "请在“基础数据管理—区域与地图”修改区域范围；场景中已填内容已保留。"
        )

    def _gas_cell_changed(self, *_):
        if self._source_loading:
            return
        self._update_gas_total()
        self._source_changed()

    def _gas_signature(self):
        rows = self._gas_rows_by_code()
        return tuple((code, rows.get(code, ("", None, ""))[0].strip())
                     for code in COMPONENT_CODES)

    def _update_gas_total(self) -> None:
        values = []
        invalid = False
        for row in range(self.gas_table.rowCount()):
            item = self.gas_table.item(row, 1)
            text = item.text().strip() if item else ""
            if not text:
                values.append(0.0)
                continue
            try:
                value = float(text)
                if not math.isfinite(value) or value < 0.0 or value > 100.0:
                    raise ValueError
                values.append(value)
            except ValueError:
                invalid = True
        if invalid:
            self.gas_total.setText("当前合计：无法计算　｜　请输入0至100之间的有效数值")
            return
        total = math.fsum(values)
        status = "合计为100%" if abs(total - 100.0) <= 1.0e-4 else "气体组分合计应为100%"
        self.gas_total.setText(f"当前合计：{total:.4f} mol%　｜　{status}")

    def _update_weather_summary(self) -> None:
        record = self.weather_combo.currentData()
        selected = self.wind_condition_combo.currentData()
        if record is None or selected is None:
            self.weather_summary.setText("请选择一套资料中的一组风况；不会自动合并多组风况。")
            return
        mode, index = selected
        condition = record.representative_wind if mode == "representative" else record.wind_rose_rows[index]
        direction = condition.direction_deg
        speed = condition.representative_speed_m_s
        direction_text = "静风" if getattr(condition, "calm", False) else f"气象来向{direction:g}°"
        if mode == "wind_rose":
            self.weather_summary.setText(f'{direction_text}，代表风速{speed:g} m/s；仅采用此组风向、风速，稳定度、温度、压力及参考高度沿用场景。')
            return
        self.weather_summary.setText(
            f"{direction_text}，代表风速{speed:g} m/s，参考高度{record.measurement_height_m:g} m，"
            f"稳定度{condition.stability_class}；环境温度{record.ambient_temperature_c:g} ℃，"
            f"绝对压力{record.ambient_absolute_pressure_kpa:g} kPa。"
        )

    def _apply_region_defaults(self) -> None:
        region = self._regions.get(self.region_combo.currentData())
        station_id = self.station_combo.currentData()
        if region is None or not station_id:
            return
        station = next((item for item in region.stations if item.station_id == station_id), None)
        if station is None:
            return
        self._set_parameter("source_x_m", station.x_m)
        self._set_parameter("source_y_m", station.y_m)
        if station.surface_category:
            self._set_parameter("surface_category", station.surface_category)
        elif "surface_category" in self.editors:
            editor = self.editors["surface_category"][0]
            if isinstance(editor, QComboBox):
                editor.blockSignals(True)
                editor.setCurrentIndex(0)
                editor.blockSignals(False)
        self._region_apply_pending = False

    def _selected_weather_values(self):
        record = self.weather_combo.currentData()
        identity = self.wind_condition_combo.currentData()
        if record is None or identity is None:
            return None
        mode, index = identity
        condition = record.representative_wind if mode == "representative" else record.wind_rose_rows[index]
        if condition.direction_deg is None:
            raise ScenarioFieldError("wind_rose", "静风资料缺少明确来向，当前扩散模型不能自动替换。")
        ux, uy = meteorological_wind_vector(condition.direction_deg, condition.representative_speed_m_s)
        if mode == "wind_rose":
            return record, mode, index, condition, {"wind_x_m_s":ux,"wind_y_m_s":uy}
        return record, mode, index, condition, {
            "wind_x_m_s": ux,
            "wind_y_m_s": uy,
            "wind_reference_height_m": record.measurement_height_m,
            "stability_class": condition.stability_class,
            "ambient_temperature_k": record.ambient_temperature_c + 273.15,
            "ambient_pressure_pa": record.ambient_absolute_pressure_kpa * 1000.0,
        }

    def _selected_weather_signature(self):
        try:
            selected = self._selected_weather_values()
        except ScenarioFieldError:
            return None
        if selected is None:
            return None
        return tuple(sorted(selected[-1].items()))

    def _current_weather_signature(self):
        keys = tuple(k for k,_ in self._weather_adopted_signature) if self._weather_adopted_signature else (
            "wind_x_m_s", "wind_y_m_s", "wind_reference_height_m",
            "stability_class", "ambient_temperature_k", "ambient_pressure_pa",
        )
        result = {}
        try:
            for key in keys:
                editor, definition = self.editors[key]
                result[key] = self._editor_model_value(key, editor, definition)
        except (KeyError, ScenarioFieldError, TypeError, ValueError):
            return None
        return tuple(sorted(result.items()))

    def _weather_has_manual_adjustment(self) -> bool:
        return (
            self._weather_adopted_signature is not None
            and self._current_weather_signature() != self._weather_adopted_signature
        )

    def _apply_weather_defaults(self) -> None:
        selected = self._selected_weather_values()
        if selected is None:
            return
        _record, _mode, _index, condition, values = selected
        for key, value in values.items():
            self._set_parameter(key, value)
        self._set_adopted_wind(condition.direction_deg, condition.representative_speed_m_s)
        self.wind_mode.blockSignals(True)
        self.rose.blockSignals(True)
        try:
            self.wind_mode.setCurrentIndex(self.wind_mode.findData("manual"))
            self.rose.clear()
        finally:
            self.wind_mode.blockSignals(False)
            self.rose.blockSignals(False)
        self._weather_apply_pending = False
        self._weather_adopted_signature = tuple(sorted(values.items()))

    def _reapply_weather_defaults(self) -> None:
        if self._selected_weather_values() is None:
            raise ScenarioFieldError("wind_rose", "请先选择气象资料和本次采用风况。")
        self._apply_weather_defaults()
        self._update_weather_summary()
        self._source_changed()

    def _set_editor(self, editor, value, definition, key=None) -> None:
        if key in TEMPERATURE_C_FIELDS:
            value = float(value) - 273.15
        text = dumps(value) if definition["kind"] in ("json", "number", "bool") else str(value)
        editor.blockSignals(True)
        try:
            if isinstance(editor, QPlainTextEdit):
                editor.setPlainText(text)
            elif isinstance(editor, QComboBox):
                index = editor.findData(value)
                if index < 0:
                    index = editor.findText(text)
                if index < 0:
                    editor.addItem(text, value)
                    index = editor.count() - 1
                editor.setCurrentIndex(index)
            else:
                editor.setText(text)
        finally:
            editor.blockSignals(False)

    def _set_parameter(self, key, value) -> None:
        if key in self.editors:
            editor, definition = self.editors[key]
            self._set_editor(editor, value, definition, key)

    def _collect_gas_components(self):
        properties = {item.code: item for item in PROPERTY_LIBRARY}
        components = []
        total = 0.0
        for row in range(self.gas_table.rowCount()):
            name_item = self.gas_table.item(row, 0)
            code = name_item.data(Qt.ItemDataRole.UserRole) if name_item else None
            if code not in COMPONENT_CODES:
                continue
            item = self.gas_table.item(row, 1)
            text = item.text().strip() if item else ""
            if not text:
                continue
            try:
                percent = float(text)
            except ValueError as exc:
                raise ScenarioFieldError("components", f"组分{code}请输入有效数值。") from exc
            if not math.isfinite(percent) or percent < 0.0 or percent > 100.0:
                raise ScenarioFieldError("components", f"组分{code}含量应在0至100 mol%之间。")
            total += percent
            if percent == 0.0:
                continue
            mass = item.data(Qt.ItemDataRole.UserRole)
            if mass is None:
                prop = properties[code]
                mass = None if prop.molar_mass_g_mol is None else prop.molar_mass_g_mol / 1000.0
            if mass is None:
                raise ScenarioFieldError("components", "C6+需先从模块1选择含平均摩尔质量的组成资料。")
            components.append({
                "component_id": "CH4" if code == "C1" else code,
                "component_name": properties[code].name_zh,
                "mole_fraction": percent / 100.0,
                "molar_mass_kg_mol": float(mass),
            })
        if not components:
            return None
        if abs(total - 100.0) > 1.0e-4:
            raise ScenarioFieldError("components", f"气体组分当前合计为{total:.4f} mol%，应为100%。")
        return components

    def _sync_source_controls(self) -> None:
        if self.doc is None or self.mode.currentData() == DEGADIS:
            return
        records = {}
        current_versions = [dict(row) for row in
                            plain(self.doc.scenario.model_parameters.values).get("source_data_versions", [])]

        def replace_version(source_type, record_id, version):
            nonlocal current_versions
            current_versions = [row for row in current_versions if row.get("source_type") != source_type]
            current_versions.append({
                "source_type": source_type,
                "record_id": record_id,
                "version": str(version),
            })

        region = self._regions.get(self.region_combo.currentData())
        station_id = self.station_combo.currentData()
        source_issues = []
        station = None if region is None else next(
            (item for item in region.stations if item.station_id == station_id), None
        )
        if region is None:
            source_issues.append((
                "m1_region_selection", "所属区域",
                "基础资料未正确关联。请到基础数据管理—区域与地图保存区域，再回到本页选择。",
            ))
        elif station is None:
            source_issues.append((
                "m1_region_selection", "泄漏井站",
                "未选择当前区域内的井站。请在基础资料与计算范围中选择泄漏井站。",
            ))
        if self.gas_combo.currentData() is None:
            resolution = getattr(self, "_gas_resolution", None)
            source_issues.append((
                "m1_gas_composition", "当前井站气质",
                "基础资料未正确关联。" + (resolution.message if resolution else
                                      "请到基础数据管理—天然气组成保存并关联所选井站。"),
            ))
        if self.weather_combo.currentData() is None:
            resolution = getattr(self, "_weather_resolution", None)
            source_issues.append((
                "m1_weather_current", "当前区域固定气象",
                "基础资料未正确关联。" + (resolution.message if resolution else
                                      "请到基础数据管理—气象与风况录入并确认当前区域气象。"),
            ))
        if source_issues:
            self._clear_issue_actions()
            lines = ["当前基础资料存在以下问题："]
            for field, title, message in source_issues:
                location, _, _ = self._issue_guidance(field)
                lines.append(f"• {title}：{message}\n  修改位置：{location}")
                self._add_issue_action(field, title, message)
            self.report.setPlainText("\n".join(lines))
            index = next((i for i in range(self.tabs.count()) if self.tabs.tabText(i) == "检查结果"), -1)
            if index >= 0:
                self.tabs.setCurrentIndex(index)
            raise ScenarioFieldError(
                source_issues[0][0],
                f"共发现{len(source_issues)}项基础资料问题，已一次列在“检查结果”中。",
            )
        if region is None:
            raise ScenarioFieldError(
                "m1_region_selection",
                "基础数据管理 → 区域与地图 → 所属区域：未正确关联，请选择当前项目已保存区域。",
            )
        if region is not None:
            station = next((item for item in region.stations if item.station_id == station_id), None)
            if station is None:
                raise ScenarioFieldError(
                    "m1_region_selection",
                    "泄漏场景设置 → 基础资料与计算范围 → 泄漏井站：未选择当前区域内的井站。",
                )
            self._set_parameter("coordinate_system", region.coordinate_system)
            if self._region_apply_pending:
                self._apply_region_defaults()
            bounds = {}
            for key, edit in self.range_edits.items():
                try:
                    value = float(edit.text())
                except ValueError as exc:
                    raise ScenarioFieldError(
                        key, f"{FRIENDLY_LABELS.get(key, key)}请输入有效数值，单位m。"
                    ) from exc
                if not math.isfinite(value):
                    raise ScenarioFieldError(
                        key, f"{FRIENDLY_LABELS.get(key, key)}请输入有限数值，单位m。"
                    )
                bounds[key] = value
                self._set_parameter(key, value)
            if bounds["domain_x_min_m"] >= bounds["domain_x_max_m"]:
                raise ScenarioFieldError(
                    "domain_x_max_m",
                    f"X上界必须大于X下界（当前为 {bounds['domain_x_max_m']:g} m 和 "
                    f"{bounds['domain_x_min_m']:g} m）。请到场景设置—计算设置修改。",
                )
            if bounds["domain_y_min_m"] >= bounds["domain_y_max_m"]:
                raise ScenarioFieldError(
                    "domain_y_max_m",
                    f"Y上界必须大于Y下界（当前为 {bounds['domain_y_max_m']:g} m 和 "
                    f"{bounds['domain_y_min_m']:g} m）。请到场景设置—计算设置修改。",
                )
            if not (bounds["domain_x_min_m"] <= station.x_m <= bounds["domain_x_max_m"] and
                    bounds["domain_y_min_m"] <= station.y_m <= bounds["domain_y_max_m"]):
                raise ScenarioFieldError(
                    "domain_x_min_m",
                    f"泄漏井站坐标（X={station.x_m:g} m，Y={station.y_m:g} m）必须位于自定义计算范围内。"
                    "请到场景设置—计算设置调整四个边界。",
                )
            replace_version("coordinate_system", region.coordinate_record_id, region.version)
            try:
                adopted_x = float(self.editors["source_x_m"][0].text())
                adopted_y = float(self.editors["source_y_m"][0].text())
            except ValueError as exc:
                raise ScenarioFieldError("source_x_m", "泄漏点坐标请输入有效数值。") from exc
            records["m1_region_selection"] = {
                "source_type": "m1_region_selection",
                "record_id": region.aggregate_id,
                "version": str(region.version),
                "station_id": station.station_id,
                "station_name": station.name,
                "range_mode": self.range_mode.currentData(),
                "source_sha256": region.content_sha256,
                "scene_local_leak_position": adopted_x != station.x_m or adopted_y != station.y_m,
            }

        gas_record = self.gas_combo.currentData()
        if gas_record is None:
            resolution = getattr(self, "_gas_resolution", None)
            reason = resolution.message if resolution is not None else "井站未关联气质资料。"
            raise ScenarioFieldError(
                "m1_gas_composition",
                f"基础数据管理 → 天然气组成 → 当前井站气质：基础资料未正确关联。{reason}",
            )
        components = self._collect_gas_components()
        if not components:
            raise ScenarioFieldError("components", "气体组成不能为空，请重新带入井站气质资料。")
        if components:
            self._set_parameter("components", components)
            gas_id, gas_version = gas_record.composition_id, str(gas_record.version)
            source_hash = gas_record.content_sha256
            self._set_parameter("gas_mixture_id", gas_id)
            self._set_parameter("gas_mixture_version", gas_version)
            replace_version("gas_mixture", gas_id, gas_version)
            records["m1_gas_composition"] = {
                "source_type": "m1_gas_composition",
                "record_id": gas_id,
                "version": gas_version,
                "source_sha256": source_hash,
                "scene_local_adjustment": compare_components(components,gas_components(gas_record)).status!='compatible',
            }

        weather_record = self.weather_combo.currentData()
        condition_identity = self.wind_condition_combo.currentData()
        if weather_record is None:
            resolution = getattr(self, "_weather_resolution", None)
            reason = resolution.message if resolution is not None else "当前区域固定气象未设置。"
            raise ScenarioFieldError(
                "m1_weather_current",
                f"基础数据管理 → 气象与风况 → 当前区域固定气象：基础资料未正确关联。{reason}",
            )
        if weather_record is not None:
            selected = self._selected_weather_values()
            if selected is None:
                raise ScenarioFieldError(
                    "m1_weather_current",
                    "基础数据管理 → 气象与风况 → 当前区域固定气象：资料内容不完整，请确认代表风况。",
                )
            _record, mode, index, condition, expected_values = selected
            adopted_values = {}
            for key in expected_values:
                editor, definition = self.editors[key]
                adopted_values[key] = self._editor_model_value(key, editor, definition)
            adjusted = any(adopted_values[key] != value for key, value in expected_values.items())
            records["m1_weather_record"] = {
                "source_type": "m1_weather_record",
                "record_id": weather_record.weather_id,
                "version": str(weather_record.version),
                "condition_index": int(index),
                "condition_mode": mode,
                "source_sha256": weather_record.content_sha256,
                "wind_from_deg": condition.direction_deg,
                "representative_speed_m_s": condition.representative_speed_m_s,
                "scene_local_adjustment": adjusted,
                "adopted_wind_from_deg": math.degrees(math.atan2(-adopted_values['wind_x_m_s'],-adopted_values['wind_y_m_s']))%360,
                "adopted_speed_m_s": math.hypot(adopted_values['wind_x_m_s'],adopted_values['wind_y_m_s']),
            }
        if current_versions:
            self._set_parameter("source_data_versions", current_versions)
        self._pending_source_records = records

    def _merged_source_records(self):
        if self.doc is None:
            return []
        managed = {"m1_region_selection", "m1_gas_composition", "m1_weather_record"}
        current = [plain(item) for item in self.doc.scenario.upstream_records
                   if item.get("source_type") not in managed]
        current.extend(
            self._pending_source_records[key] for key in sorted(self._pending_source_records)
        )
        return current

    def _prepare_pending_source_records(self) -> None:
        """Hook for the trial shell to add display metadata before one revision."""
        return

    def _apply_pending_source_records(self) -> None:
        if not self._pending_source_records or self.doc is None:
            return
        current = self._merged_source_records()
        if current != plain(self.doc.scenario.upstream_records):
            scenario = self.doc.scenario.revise(upstream_records=current)
            self.doc = self.doc.model_copy(update={"scenario_json": scenario.to_json()})
            self.drafts[scenario.calculation_mode] = self.doc

    @staticmethod
    def _form_for(widget) -> QFormLayout | None:
        if widget is None:
            return None
        parent = widget.parentWidget()
        while parent is not None:
            layout = parent.layout()
            if isinstance(layout, QFormLayout):
                return layout
            parent = parent.parentWidget()
        return None

    @staticmethod
    def _friendly_unit(key: str) -> str:
        if key == "components":
            return "摩尔分数；摩尔质量 kg/mol"
        if key in ("fixed_receptors", "explicit_output_times_s", "eval_heights_m"):
            return "按说明填写"
        if key.endswith(("_pa", "_pa_a")):
            return "Pa（绝对压力）"
        if key in TEMPERATURE_C_FIELDS:
            return "℃"
        if key.endswith("_k"):
            return "K"
        if key.endswith("_kg_s"):
            return "kg/s"
        if key.endswith("_m2"):
            return "m²"
        if key.endswith("_m_s"):
            return "m/s"
        if key.endswith("_m"):
            return "m"
        if key.endswith("_s"):
            return "s"
        if key.endswith("_percent"):
            return "%"
        return "—"

    @staticmethod
    def _field_help(key: str) -> str:
        if key in HIDDEN_SOURCE_FIELDS:
            return "由已确认的基础资料带入，不在场景页面直接修改。"
        if key == "fixed_receptors":
            return "从模块1选择监测点；X、Y、Z坐标单位为m。"
        if key == "explicit_output_times_s":
            return "填写需要保存结果的时刻；它不是计算时间步长。"
        if key == "release_start_time_s":
            return "泄漏开始的模型时间，单位s；与结果保存间隔无关。"
        if key == "release_end_time_s":
            return "泄漏停止的模型时间，单位s；必须晚于泄漏开始时间。"
        if key == "calculation_end_time_s":
            return "模型计算终止时间，单位s；必须不早于泄漏停止时间。"
        if key == "output_interval_s":
            return "结果保存间隔，单位s；不是求解器内部计算步长。"
        if key == "components":
            return "由基础资料带入，场景保存后不会随基础资料后续修改而变化。"
        if key in ("wind_x_m_s", "wind_y_m_s"):
            return "根据本次采用的气象来向与风速自动计算；区域X轴向东、Y轴向北。"
        if key in TEMPERATURE_C_FIELDS:
            return "界面统一使用摄氏度；保存和计算时由适配层转换为模型所需的开尔文。"
        return "填写本次场景采用值；不会反向修改模块1基础资料。"

    def _editor_model_value(self, key: str, editor, definition):
        if isinstance(editor, QComboBox):
            value = editor.currentData()
            text = editor.currentText()
            if value is None and not text.strip():
                return None
            if key in ("stability_class", "surface_category"):
                return value
        else:
            text = editor.toPlainText() if isinstance(editor, QPlainTextEdit) else editor.text()
        if not text.strip():
            return None
        value = parse_field(text, "model_parameters." + key) \
            if definition["kind"] in ("json", "number", "bool") else text
        if self.active_mode == DEGADIS and key in DEGADIS_SOURCE_HELP:
            if type(value) not in (int, float):
                raise ScenarioFieldError(key, f"{FRIENDLY_LABELS[key]}须填写有限数值。")
        if key in TEMPERATURE_C_FIELDS:
            value = float(value) + 273.15
        if self.active_mode == DEGADIS and key in DEGADIS_SOURCE_HELP:
            if not math.isfinite(value) or value <= 0:
                unit = "K" if key == "source_temperature_k" else self._friendly_unit(key)
                raise ScenarioFieldError(key, f"{FRIENDLY_LABELS[key]}须为大于 0 {unit} 的有限数值。")
        return value

    # ---- inherited actions with user-facing state ---------------------------
    def render(self):
        super().render()
        if not getattr(self, "_engineering_ready", False):
            return
        self._polish_forms()
        report_page=self.report.parentWidget()
        self.issue_panel=QWidget(report_page)
        self.issue_actions=QVBoxLayout(self.issue_panel)
        self.issue_actions.setContentsMargins(0,0,0,0)
        report_page.layout().insertWidget(0,self.issue_panel)
        self.issue_panel.hide()
        self._refresh_assignment()
        self._set_form_state()
        self._set_default_status()

    def mark(self, *_):
        if self.loading:
            return
        super().mark(*_)
        if getattr(self, "_engineering_ready", False):
            if self.view_state == "view":
                self.view_state = "edit"
            self._set_form_state()

    def confirm(self, code, value):
        if self.host.session.readonly:
            raise ValueError("当前项目为只读，不能修改场景确认记录。")
        super().confirm(code, value)
        # The base confirmation method updates the document and dirty flag but
        # does not synchronize the engineering shell's mode or action buttons.
        self._set_form_state()
        self.host.refresh()
        self.status.setText("模型限制确认已修改，请保存场景后再检查或准备计算输入。")

    def new(self):
        before = self.doc
        super().new()
        if self.doc is not before:
            self.view_state = "new"
            self.render()
            self.name.setFocus()

    def copy(self):
        super().copy()
        self.view_state = "new"
        self.render()
        self.name.setFocus()

    def open_selected(self):
        row = self.history.currentItem()
        if row is None:
            raise ValueError("请选择一个已保存场景")
        ref = row.data(Qt.ItemDataRole.UserRole)
        if not self.guard():
            return
        item = self.api.load(ref)
        self.doc = item.document
        mode = self.doc.scenario.calculation_mode
        self.drafts[mode] = self.doc
        self.saved_docs[self.doc.scenario.scenario_id] = self.doc
        self.select_mode(mode)
        self.dirty = False
        self.view_state = "view"
        self.render()
        if item.kind == "snapshot":
            dialog = QDialog(self)
            dialog.setWindowTitle("本次计算采用值（只读）")
            dialog.resize(760, 500)
            box = QVBoxLayout(dialog)
            scenario = item.document.scenario
            box.addWidget(label("以下为当时保存的计算采用值摘要；后续编辑不会覆盖它。"))
            box.addWidget(label(
                f"场景：{scenario.scenario_name or '未命名场景'}\n"
                f"模型：{NAMES[scenario.calculation_mode]}\n"
                "状态：已保存并保持只读\n"
                "详细工程参数请返回场景页面查看。"
            ))
            box.addWidget(button("关闭", dialog.accept))
            dialog.exec()

    def edit_current(self):
        if self.doc is None:
            raise ValueError("请先打开一个场景")
        if self.host.session.readonly:
            raise ValueError("当前项目为只读，不能编辑场景。")
        if self.dirty:
            # Resume an already changed form, not a fresh copy of its last save.
            self.view_state = "edit"
            self._set_form_state()
            self.status.setText("已保留当前填写内容，可以继续修改并保存场景。")
            return
        latest = self._latest_saved_scenarios().get(self.doc.scenario.scenario_id)
        if latest is not None and latest[1].document.scenario.scenario_version > self.doc.scenario.scenario_version:
            _ref, item, _order = latest
            self.doc = item.document
            mode = self.doc.scenario.calculation_mode
            self.drafts[mode] = self.doc
            self.saved_docs[self.doc.scenario.scenario_id] = self.doc
        self.view_state = "edit"
        self.render()
        self.name.setFocus()

    def cancel_edit(self):
        if self.doc is None:
            return
        mode = self.doc.scenario.calculation_mode
        saved = self.saved_docs.get(self.doc.scenario.scenario_id)
        if saved is None:
            self.drafts.pop(mode, None)
            self.doc = None
            self.view_state = "empty"
        else:
            self.doc = saved
            self.drafts[mode] = saved
            self.view_state = "view"
        self.dirty = False
        self.render()

    def confirm_delete(self, name: str, calculation_count: int) -> bool:
        detail = (f'与该场景关联的 {calculation_count} 条历史计算记录会继续保留，'
                  '可在计算和结果页面查看；不会删除模块1基础资料。' if calculation_count else
                  '不会影响其他场景或模块1基础资料。')
        answer = QMessageBox.question(
            self, '确认删除场景',
            f'确定从当前项目删除场景“{name}”及其已准备计算输入吗？\n{detail}',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def delete_current(self):
        if self.doc is None or self.doc.scenario.scenario_id not in self.saved_docs:
            raise ValueError('请选择一个已保存场景后再删除。')
        scenario = self.doc.scenario
        rows = self.host.trial_runs().list() if self.host.session.path else []
        related = [(task, request, state) for task, request, state in rows
                   if request.get('metadata', {}).get('scenario_id') == scenario.scenario_id]
        running = [row for row in related if row[2].get('status') in ('queued', 'running')]
        if running:
            raise ValueError('该场景正在计算或等待计算，暂不能删除；请等待任务结束后重试。')
        if not self.confirm_delete(scenario.scenario_name or '未命名场景', len(related)):
            return 'cancelled'
        removed = self.api.unregister_scenario(scenario.scenario_id)
        for mode, draft in tuple(self.drafts.items()):
            if draft.scenario.scenario_id == scenario.scenario_id:
                self.drafts.pop(mode, None)
        self.saved_docs.pop(scenario.scenario_id, None)
        self.doc = None; self.dirty = False; self.view_state = 'empty'
        self.reload_history()
        if self.history.count():
            self.history.setCurrentRow(0)
        if hasattr(self.host, 'trial_tasks'):
            self.host.trial_tasks.reload()
        self.render(); self.host.refresh()
        self.status.setText(
            f'场景已从当前项目删除（移除 {len(removed)} 条场景/采用值记录）；历史计算记录未删除。'
        )
        return 'deleted'

    def collect(self):
        if self.doc is None:
            raise ValueError("请先新建或打开场景")
        if self.mode.currentData() != self.doc.scenario.calculation_mode or self.active_mode != self.doc.scenario.calculation_mode:
            raise ScenarioFieldError("calculation_mode", "所选模型与当前场景不一致，请重新打开场景")
        self._sync_source_controls()
        self._prepare_pending_source_records()
        if self.wind_direction_edit is not None and not (
                self.active_mode == DEGADIS and not self.wind_direction_edit.text().strip()
                and not self.wind_speed_edit.text().strip()):
            try:
                meteorological_wind_vector(
                    float(self.wind_direction_edit.text()), float(self.wind_speed_edit.text())
                )
            except (TypeError, ValueError) as error:
                raise ScenarioFieldError("wind_x_m_s", "请填写有效的气象来向和非负风速。") from error
        params = {}
        local_issues = []
        for key, (editor, definition) in self.editors.items():
            if isinstance(editor, QPlainTextEdit):
                raw_text = editor.toPlainText().strip()
            elif isinstance(editor, QComboBox):
                raw_text = editor.currentText().strip()
            else:
                raw_text = editor.text().strip()
            # Missing values belong to the existing validation/snapshot gate;
            # collecting an incomplete draft must not run that gate early.
            try:
                value = self._editor_model_value(key, editor, definition)
            except (ScenarioFieldError, ValueError, TypeError) as error:
                local_issues.append((
                    key, FRIENDLY_LABELS.get(key, key),
                    self._friendly_error_message(getattr(error, "message", str(error)) or "数值不合法。"),
                ))
                continue
            if value is not None:
                params[key] = value
        if local_issues:
            self._clear_issue_actions()
            lines = ["当前场景输入存在以下问题："]
            for field, title, message in local_issues:
                location, _, _ = self._issue_guidance(field)
                lines.append(f"• {title}：{message}\n  修改位置：{location}")
                self._add_issue_action(field, title, message)
            self.report.setPlainText("\n".join(lines))
            index = next((i for i in range(self.tabs.count()) if self.tabs.tabText(i) == "检查结果"), -1)
            if index >= 0:
                self.tabs.setCurrentIndex(index)
            raise ScenarioFieldError(
                local_issues[0][0],
                f"共发现{len(local_issues)}项场景输入问题，已一次列在“检查结果”中。",
            )
        for key in ("grid_dx_m", "grid_dy_m"):
            if key not in params:
                continue
            try:
                spacing = float(params[key])
            except (TypeError, ValueError) as exc:
                raise ScenarioFieldError(
                    key, f"{FRIENDLY_LABELS.get(key, key)}请输入有效数值，单位m。"
                ) from exc
            if not math.isfinite(spacing) or spacing <= 0.0:
                raise ScenarioFieldError(
                    key, f"{FRIENDLY_LABELS.get(key, key)}必须大于0 m。请到场景设置—计算设置修改。"
                )
        config = parse_field(self.execution.toPlainText() or "null", "execution_options")
        rose = parse_field(self.rose.toPlainText() or "null", "wind_rose")
        wind_mode = self.wind_mode.currentData() or self.wind_mode.currentText()
        self.doc = self.api.edit(
            self.doc,
            parameters=params,
            name=self.name.text(),
            description=self.description.text(),
            wind_input_mode=wind_mode,
            wind_rose=rose,
            upstream_records=self._merged_source_records(),
            execution_configuration=config,
        )
        self.drafts[self.doc.scenario.calculation_mode] = self.doc

    def adopt(self):
        super().adopt()
        self.view_state = "edit" if self.view_state != "new" else "new"
        self.render()

    def save(self):
        saved_version = None
        if self.doc is not None:
            latest = self._latest_saved_scenarios().get(self.doc.scenario.scenario_id)
            if latest is not None:
                saved_version = latest[1].document.scenario.scenario_version
        super().save()
        self.view_state = "view"
        self.render()
        if saved_version is not None and self.doc.scenario.scenario_version > saved_version:
            self.status.setText(
                f"修改已保存为第{self.doc.scenario.scenario_version}次采用值；"
                "已有历史结果仍对应原参数，如需使用本次范围和网格请重新准备计算输入并计算。"
            )
        else:
            self.status.setText("场景已保存，可随时重新打开。保存场景不会启动计算。")

    def snapshot(self):
        self.sync_current_base_inputs()
        # Preparing a NEW input explicitly adopts the current saved gas. Existing
        # immutable M2/M3 files remain untouched and cannot be resubmitted stale.
        region=self._regions.get(self.region_combo.currentData())
        if self.mode.currentData()!=DEGADIS and region is not None and self.station_combo.currentData():
            resolution=self.source_catalog.current_gas(region,self.station_combo.currentData())
            if resolution.record is None:raise ValueError(resolution.message)
            from common.gas_identity import compare_components
            if compare_components(gas_components(resolution.record),self.doc.scenario.model_parameters.values.get('components')).status!='compatible':
                self._reapply_gas()
        super().snapshot()
        self.view_state = "view"
        self.render()
        self.status.setText("本次计算采用值已准备完成；尚未启动计算。")

    def sync_current_base_inputs(self):
        """Refresh inherited values before freezing a NEW calculation input."""
        if self.doc is None or self.mode.currentData()==DEGADIS:return
        old=self._regions.get(self.region_combo.currentData())
        if old is None:return
        regions=[r for r in self.source_catalog.regions() if r.aggregate_id==old.aggregate_id]
        if not regions:raise ValueError('基础区域已移除，请重新选择当前区域。')
        region=max(regions,key=lambda r:r.version);station_id=self.station_combo.currentData()
        station=next((s for s in region.stations if s.station_id==station_id),None)
        if station is None:raise ValueError('基础井站已移除，请重新选择当前井站。')
        key=(region.aggregate_id,region.version);self._regions[key]=region
        self.region_combo.blockSignals(True)
        if self.region_combo.findData(key)<0:self.region_combo.addItem(region.name,key)
        self.region_combo.setCurrentIndex(self.region_combo.findData(key));self.region_combo.blockSignals(False)
        ref=self._source_record('m1_region_selection') or {}
        if not ref.get('scene_local_leak_position'):self._apply_region_defaults()
        if self.range_mode.currentData()=='map':
            for name,value in dict(domain_x_min_m=region.x_min_m,domain_x_max_m=region.x_max_m,
                                   domain_y_min_m=region.y_min_m,domain_y_max_m=region.y_max_m).items():
                if name in self.range_edits:self.range_edits[name].setText(str(value))
        self._reapply_gas()
        weather_ref=self._source_record('m1_weather_record') or {}
        chosen=self.weather_combo.currentData()
        if chosen is not None and chosen.mode=='wind_rose':
            if self.wind_condition_combo.currentData() is None:raise ValueError('请明确选择一组风玫瑰风况。')
            self._source_changed()
            return
        resolution=self.source_catalog.current_weather(region)
        if resolution.record is None:raise ValueError(resolution.message)
        record=resolution.record;prior=self.weather_combo.currentData()
        if prior is None or (record.weather_id,record.version,record.content_sha256)!=(prior.weather_id,prior.version,prior.content_sha256):
            self.weather_combo.blockSignals(True);self.weather_combo.addItem(record.name,record)
            self.weather_combo.setCurrentIndex(self.weather_combo.count()-1);self.weather_combo.blockSignals(False)
            self._source_loading=True
            try:self._populate_wind_conditions(weather_ref)
            finally:self._source_loading=False
            self._apply_weather_defaults()
        self._source_changed()

    def validate(self):
        self.collect()
        self.show_report(self.api.validate(self.doc))
        self.identity.setText(self.identity_text())
        self.tabs.setCurrentIndex(self.tabs.count() - 1)
        self._set_form_state()

    @staticmethod
    def _issue_guidance(field):
        key=str(field or '').replace('/', '.').split('.')[-1]
        dynamic={'release_start_time_s','release_end_time_s','calculation_end_time_s','output_interval_s','eval_heights_m','fixed_receptors'}
        source={'source_x_m','source_y_m','source_height_m','source_geometry','release_rate_kg_s','ambient_temperature_k','ambient_pressure_pa','stability_class','surface_category'}
        grid={'domain_x_min_m','domain_x_max_m','domain_y_min_m','domain_y_max_m','grid_dx_m','grid_dy_m'}
        adopted={'coordinate_system','components','gas_mixture_id','gas_mixture_version','source_data_versions','regime_assessment'}
        if key == 'm1_weather_current':return '基础数据管理—气象与风况—当前区域固定气象',key,'__m1_weather__'
        if key == 'm1_gas_composition':return '基础数据管理—天然气组成—当前井站气质',key,'__m1_gas__'
        if key == 'm1_region_selection':return '泄漏场景设置—基础资料与计算范围—所属区域/泄漏井站',key,'基础资料与计算范围'
        if key in dynamic:return '场景设置—动态模拟与监测点',key,'动态模拟与监测点'
        if key in grid:return '场景设置—计算设置',key,'计算设置'
        if key in source or key.startswith('wind_'):return '场景设置—泄漏参数',key,'泄漏参数'
        if key in adopted:return '场景设置—基础资料与计算范围',key,'基础资料与计算范围'
        if key in {'resource_budget','max_frames','max_concentration_values','execution_options'}:return '场景设置—动态模拟与监测点—高级设置',key,'动态模拟与监测点'
        return '场景设置—检查结果',key,'检查结果'

    def _focus_issue(self,field):
        location,key,tab_name=self._issue_guidance(field)
        if tab_name.startswith('__m1_'):
            # Keep the unfinished scene widget intact while the engineer fixes
            # its referenced Module-1 material; no discard/save prompt is used.
            self.host.current_page = 1
            self.host.stack.setCurrentIndex(1)
            if hasattr(self.host, 'm1_data'):
                self.host.m1_data.reload()
            self.host.refresh()
            m1 = getattr(self.host, 'm1_data', None)
            if m1 is not None and hasattr(m1, 'tabs'):
                wanted = '气象与风况' if tab_name == '__m1_weather__' else '天然气组成'
                index = next((i for i in range(m1.tabs.count()) if m1.tabs.tabText(i) == wanted), -1)
                if index >= 0:
                    m1.tabs.setCurrentIndex(index)
            self.host.status.setText(f'请在“{location}”修改；场景中已填内容已保留。')
            return
        index=next((i for i in range(self.tabs.count()) if self.tabs.tabText(i)==tab_name),-1)
        if index>=0:self.tabs.setCurrentIndex(index)
        editor=getattr(self,'dynamic_time_edits',{}).get(key)
        if editor is None:editor=getattr(self,'series_edits',{}).get(key)
        if editor is None and key in self.editors:editor=self.editors[key][0]
        if editor is not None and editor.isVisible():editor.setFocus()
        self.status.setText(f'请在“{location}”修改；其他已填内容已保留。')

    def _clear_issue_actions(self):
        while self.issue_actions.count():
            item=self.issue_actions.takeAt(0)
            if item.widget():item.widget().deleteLater()
        self.issue_panel.hide()
        for editor in self._issue_editors():
            editor.setStyleSheet('')
            editor.setProperty('inputError', False)
            editor.style().unpolish(editor); editor.style().polish(editor)

    def _issue_editors(self):
        result = []
        result.extend(getattr(self, 'dynamic_time_edits', {}).values())
        result.extend(getattr(self, 'series_edits', {}).values())
        result.extend(editor for editor, _definition in self.editors.values())
        result.extend(getattr(self, 'range_edits', {}).values())
        return tuple(dict.fromkeys(result))

    def _mark_issue_field(self, field, message):
        _location, key, _tab = self._issue_guidance(field)
        editor = getattr(self, 'dynamic_time_edits', {}).get(key)
        if editor is None:
            editor = getattr(self, 'series_edits', {}).get(key)
        if editor is None and key in self.editors:
            editor = self.editors[key][0]
        if editor is None and key in getattr(self, 'range_edits', {}):
            editor = self.range_edits[key]
        if editor is not None:
            editor.setProperty('inputError', True)
            editor.setStyleSheet('')
            editor.style().unpolish(editor); editor.style().polish(editor)
            editor.setToolTip(message)

    def _add_issue_action(self,field,title,message,action_text='前往修改'):
        location,_,_=self._issue_guidance(field)
        row=QWidget();layout=QHBoxLayout(row);layout.setContentsMargins(0,3,0,3)
        description=QLabel(f'{title}：{message}\n修改位置：{location}')
        description.setWordWrap(True);layout.addWidget(description,1)
        action=QPushButton(action_text);action.clicked.connect(lambda _checked=False,value=field:self._focus_issue(value));layout.addWidget(action)
        self.issue_actions.addWidget(row);self.issue_panel.show()
        self._mark_issue_field(field, message)

    def show_report(self, check):
        self._clear_issue_actions()
        lines = []
        errors = check.report.get("errors", [])
        # Confirmation requirements are rendered below as plain-language model
        # limitations with their own checkboxes.  Repeating their internal
        # warning codes as missing fields is both misleading and unactionable.
        actionable_errors = [
            issue for issue in errors
            if issue.get("code") != "warning_confirmation_required"
        ]
        warnings = check.report.get("warnings", [])
        if actionable_errors:
            lines.append("需要补充或修正：")
            for issue in actionable_errors:
                field = FRIENDLY_LABELS.get(issue.get("field", ""), "相关参数")
                message = self._friendly_error_message(issue.get("message", "请检查输入"))
                location,_,_=self._issue_guidance(issue.get('field',''))
                lines.append(f"• {field}：{message}\n  修改位置：{location}" )
                self._add_issue_action(issue.get('field',''),field,message)
        if check.boundary_errors:
            for error in check.boundary_errors:
                text=str(error)
                if 'max_frames' in text:
                    message='预计保存帧数超过当前保护值；请增大结果保存间隔或减少保存高度。';lines.append('• '+message);self._add_issue_action('max_frames','输出帧数',message)
                elif 'max_concentration_values' in text:
                    message='浓度网格总量超过当前保护值；请调粗网格或增大结果保存间隔。';lines.append('• '+message);self._add_issue_action('max_concentration_values','输出规模',message)
                elif 'resource_budget_required' in text or 'not_configured' in text:
                    message='尚未配置资源保护；打开“动态模拟与监测点”后保存，程序会补齐缺失的内部保护值。';lines.append('• '+message);self._add_issue_action('resource_budget','资源保护',message)
                elif text.startswith('execution_options:'):
                    message='资源保护设置未通过，请检查高级设置。';lines.append('• '+message);self._add_issue_action('execution_options','资源保护',message)
                else:
                    message='基础资料或项目归属未通过核对，请重新带入当前项目资料。';lines.append('• '+message);self._add_issue_action('coordinate_system','基础资料',message)
        if not actionable_errors and not check.boundary_errors and not warnings:
            lines.append("场景参数检查通过。")
        if warnings:
            lines.append("\n需要逐项确认：")
            lines.extend(f"• {item.get('message', '请确认该项工程限制')}\n  处理位置：当前页—逐项勾选“我已了解并确认此限制”" for item in warnings)
            for item in warnings:
                self._add_issue_action(
                    'confirmed_warning_codes',
                    '模型适用性确认',
                    item.get('message', '请确认该项工程限制'),
                    '前往确认',
                )
        self.report.setPlainText("\n".join(lines))
        state = "已具备准备计算输入的条件" if check.can_snapshot else "尚未满足计算输入要求"
        execution = {
            "not_configured": "运行资源尚未设置",
            "invalid": "运行资源设置有误",
            "validated_not_executed": "运行资源已核对，尚未计算",
        }[check.execution_status]
        self.status.setText(f"{state}；{execution}。")
        while self.warning_box.count():
            item = self.warning_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for warning in warnings:
            cb = QCheckBox("我已了解并确认此限制")
            cb.setToolTip(warning["message"] + "\n" + warning["suggested_action"])
            cb.setEnabled(warning["requires_confirmation"] and not self.host.session.readonly)
            cb.setChecked(warning["code"] in check.report["confirmed_warning_codes"])
            cb.toggled.connect(lambda value, code=warning["code"]: self.safe(lambda: self.confirm(code, value)))
            self.warning_box.addWidget(label(warning["message"]))
            self.warning_box.addWidget(cb)
        self._set_form_state()

    def identity_text(self):
        if self.doc is None:
            return "请选择模型并新建场景；系统不会自动填入虚构参数。"
        scenario = self.doc.scenario
        if scenario.calculation_mode == DEGADIS:
            return f"{scenario.scenario_name or '未命名场景'} · {NAMES[DEGADIS]} · 普通场景计算"
        adopted = "基础资料已带入" if self.doc.publication else "基础资料尚未带入"
        return f"{scenario.scenario_name or '未命名场景'} · {NAMES[scenario.calculation_mode]} · {adopted}"

    def reload_history(self):
        self.history.clear()
        if self.host.session.document is None:
            return
        latest = self._latest_saved_scenarios()
        self.saved_docs = {
            scenario_id: item.document
            for scenario_id, (_ref, item, _order) in latest.items()
        }
        for _scenario_id, (ref, item, order) in sorted(
            latest.items(), key=lambda entry: entry[1][2], reverse=True
        ):
            scenario = item.document.scenario
            text = (
                f"{scenario.scenario_name or '未命名场景'}\n"
                f"{NAMES[scenario.calculation_mode]} · 第{scenario.scenario_version}次保存"
            )
            row = QListWidgetItem(text)
            row.setData(Qt.ItemDataRole.UserRole, ref)
            row.setToolTip("打开当前最新保存版本；历史计算采用值仍在计算与结果页面保留。")
            self.history.addItem(row)

    def _latest_saved_scenarios(self):
        """Return one editable latest revision per scenario, excluding snapshots."""
        latest = {}
        for order, (ref, item, error) in enumerate(self.api.items()):
            if error or item is None or item.kind != "scenario":
                continue
            scenario = item.document.scenario
            prior = latest.get(scenario.scenario_id)
            rank = (scenario.scenario_version, order)
            if prior is None or rank > (prior[1].document.scenario.scenario_version, prior[2]):
                latest[scenario.scenario_id] = (ref, item, order)
        return latest

    def safe(self, call):
        try:
            call()
        except ScenarioFieldError as exc:
            LOGGER.warning("Scenario field error [%s] %s: %s", exc.code, exc.field, exc.message)
            field = self._friendly_error_field(exc.field)
            message = self._friendly_error_message(exc.message)
            text = f"{field}：{message}"
            self.host.session.notify(self.host.current_page, exc.code, text)
            self.status.setText("操作未完成：" + text)
            self.host.refresh()
        except (WorkspaceError, ValueError, TypeError, OSError) as exc:
            LOGGER.warning("Scenario operation failed", exc_info=True)
            if isinstance(exc, WorkspaceError) and exc.code in {
                "version_conflict", "historical_revision"
            }:
                text = (
                    "当前打开的不是该场景的最新保存版本。请重新打开左侧“已保存场景”后再修改；"
                    "历史计算结果不会被覆盖。"
                )
            else:
                text = self._friendly_error_message(str(exc))
            self.host.session.notify(self.host.current_page, "scenario_operation_failed", text)
            self.status.setText("操作未完成：" + text)
            self.host.refresh()

    @staticmethod
    def _friendly_error_field(field: str) -> str:
        key = field.rsplit(".", 1)[-1]
        return FRIENDLY_LABELS.get(
            key,
            {
                "execution_options": "运行资源设置",
                "wind_rose": "风玫瑰采用项",
                "calculation_mode": "扩散模型",
            }.get(field, "场景资料"),
        )

    @staticmethod
    def _friendly_error_message(message: str) -> str:
        text = message
        replacements = {
            "JSON语法错误": "填写格式有误",
            "JSON": "填写内容",
            "Value must be a 填写内容 number.": "请输入有效数字。",
            "Field required": "此项必须填写。",
            "snapshot": "计算输入",
            "publication": "基础资料",
            "bundle": "基础资料",
            "workspace": "当前项目",
        }
        for old, new in replacements.items():
            text = text.replace(old, new)
        if any(word in text for word in FORBIDDEN_VISIBLE_WORDS):
            return "请检查对应工程参数后重试；原输入已保留。"
        return text
