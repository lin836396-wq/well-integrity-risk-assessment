"""Focused tests for the Module 1 natural-gas composition UI."""
from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication, QAbstractItemView, QDialog, QTableWidget

from leak_risk_desktop.m1_aggregate_window import M1AggregateMainWindow
from leak_risk_desktop.m1_gas_page import PropertyLibraryDialog
from leak_risk_desktop.m1_region import WellInput
from modules.module1_basic_data.gas_composition import (
    COMPONENT_CODES,
    GasCompositionRepository,
    GasCompositionService,
    PROPERTY_LIBRARY,
)
from modules.module1_basic_data.repositories import M1Error


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


def _window(tmp_path, app, *, name="气质UI测试"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    image = tmp_path / "map.png"
    Image.new("RGB", (100, 50), "#244b66").save(image)
    window = M1AggregateMainWindow()
    window.session.create(name)
    window.session.save(tmp_path / "workspace.json")
    window.reset_context()
    window.navigate(1)
    page = window.m1_data
    page.new_region()
    page.region_name.setText("测试区域")
    page.image_path.setText(str(image))
    page.east_west.setText("1000")
    page.north_south.setText("500")
    page.north_up.setChecked(True)
    page.pending_control = (50.0, 25.0)
    page.control_x.setText("500")
    page.control_y.setText("250")
    page.longitude.setText("105")
    page.latitude.setText("30")
    page.origin.setCurrentIndex(page.origin.findData("development_synthetic"))
    assert page.save_region() == "saved"
    page.tabs.setCurrentIndex(2)
    page.gas_page.refresh_context(force=True)
    app.processEvents()
    return window, page, page.gas_page


def _close(window, app):
    window.m1_data.region_dirty = False
    window.m1_data.well_dirty = False
    window.m1_data.gas_page._saved_signature = window.m1_data.gas_page._signature()
    window.confirm_unsaved = lambda: "discard"
    window.close()
    app.processEvents()


def _valid(gas, *, total=100.0):
    gas.new_composition()
    gas.name_edit.setText("井区代表气样")
    gas.inputs["C1"].setText(str(total - 10.0))
    gas.inputs["H2S"].setText("10")
    gas.all_stations.setChecked(True)


def test_fixed_components_and_readonly_property_library(tmp_path, app):
    window, _page, gas = _window(tmp_path, app)
    try:
        assert tuple(gas.inputs) == COMPONENT_CODES
        assert {entry.code for entry in PROPERTY_LIBRARY} == set(COMPONENT_CODES)
        assert next(entry for entry in PROPERTY_LIBRARY if entry.code == "C6+").molar_mass_g_mol is None
        methane = next(entry for entry in PROPERTY_LIBRARY if entry.code == "C1")
        hydrogen_sulfide = next(entry for entry in PROPERTY_LIBRARY if entry.code == "H2S")
        assert (methane.lfl_vol_percent, methane.ufl_vol_percent) == (5.0, 15.0)
        assert (hydrogen_sulfide.lfl_vol_percent, hydrogen_sulfide.ufl_vol_percent) == (4.0, 44.0)
        dialog = PropertyLibraryDialog(gas)
        table = dialog.findChild(QTableWidget)
        assert table.rowCount() == len(COMPONENT_CODES)
        assert table.columnCount() == 8
        assert table.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers
        dialog.close()
    finally:
        _close(window, app)


def test_compact_grid_reflows_and_total_stays_outside_scroll(tmp_path, app):
    window, _page, gas = _window(tmp_path, app)
    try:
        window.resize(1920, 1080)
        window.show()
        app.processEvents()
        assert gas.component_grid_widget.column_count == 3
        window.resize(1200, 768)
        app.processEvents()
        assert gas.component_grid_widget.column_count == 2
        window.resize(850, 768)
        app.processEvents()
        assert gas.component_grid_widget.column_count == 1
        assert [gas.inputs[code].width() for code in COMPONENT_CODES] == [110] * len(COMPONENT_CODES)
        assert len({label.width() for label in gas.component_code_labels.values()}) == 1
        assert len({label.width() for label in gas.component_name_labels.values()}) == 1
        assert len({label.width() for label in gas.component_unit_labels.values()}) == 1
        assert gas.component_code_column_width >= 36  # font/DPI dependent, must fit stable codes
        assert gas.component_name_column_width >= 72
        assert gas.component_input_column_width == 110
        for code in COMPONENT_CODES:
            name = gas.component_name_labels[code]
            assert QFontMetrics(name.font()).horizontalAdvance(name.text()) <= name.width()
        assert gas.component_name_labels["C6+"].text() == "碳六及以上"
        assert gas.component_name_labels["H2O"].text() == "水（气相）"

        # Every editor has the same position relative to its responsive cell;
        # therefore input and unit columns remain aligned in each large column.
        relative_input_x = {gas.inputs[code].x() for code in COMPONENT_CODES}
        relative_unit_x = {gas.component_unit_labels[code].x() for code in COMPONENT_CODES}
        assert len(relative_input_x) == 1
        assert len(relative_unit_x) == 1
        assert next(iter(relative_unit_x)) > next(iter(relative_input_x)) + 110
        assert not gas.content_scroll.isAncestorOf(gas.total_group)
        assert gas.content_scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        assert gas.content_scroll.horizontalScrollBar().maximum() == 0
        gas.inputs["C1"].setFocus()
        app.processEvents()
        assert gas.inputs["C1"].hasFocus()
        window.focusNextChild()
        assert gas.inputs["C2"].hasFocus()
    finally:
        _close(window, app)


def test_realtime_sum_and_invalid_text_are_explicit(tmp_path, app):
    window, _page, gas = _window(tmp_path, app)
    try:
        gas.inputs["C1"].setText("90")
        gas.inputs["H2S"].setText("10")
        assert gas.total_label.text() == "当前合计：100.0000 mol%"
        assert gas.total_state.text() == "合计为100%"
        gas.inputs["C2"].setText("abc")
        assert "请输入" in gas.errors["C2"].text()
        assert gas.total_state.text() == "请检查组分输入"
        assert gas.save() == "failed"
        assert gas.inputs["C2"].text() == "abc"
    finally:
        _close(window, app)


def test_normalize_and_undo_restore_original_values(tmp_path, app):
    window, _page, gas = _window(tmp_path, app)
    try:
        _valid(gas, total=99.0)
        original = {code: gas.inputs[code].text() for code in COMPONENT_CODES}
        assert gas.normalize(confirm=False)
        assert sum(float(edit.text() or 0.0) for edit in gas.inputs.values()) == pytest.approx(100.0, abs=1e-9)
        assert gas._normalized
        assert gas.undo_normalization()
        assert {code: gas.inputs[code].text() for code in COMPONENT_CODES} == original
        assert not gas._normalized
    finally:
        _close(window, app)


@pytest.mark.parametrize("total", [97.999, 102.001, 50.0])
def test_positive_total_can_be_explicitly_normalized(tmp_path, app, total):
    window, _page, gas = _window(tmp_path, app)
    try:
        gas.inputs["C1"].setText(str(total / 2))
        gas.inputs["CO2"].setText(str(total / 2))
        assert gas.normalize_button.isEnabled()
        assert gas.normalize(confirm=False)
        assert gas._normalized
        assert float(gas.inputs["C1"].text()) == pytest.approx(50.)
        assert float(gas.inputs["CO2"].text()) == pytest.approx(50.)
    finally:
        _close(window, app)


def test_c6plus_requires_sample_molar_mass_and_source(tmp_path, app):
    window, _page, gas = _window(tmp_path, app)
    try:
        gas.new_composition()
        gas.name_edit.setText("含重端气样")
        gas.inputs["C1"].setText("99")
        gas.inputs["C6+"].setText("1")
        gas.all_stations.setChecked(True)
        assert gas.c6_group.isVisibleTo(gas)
        assert gas.save() == "failed"
        gas.c6_mass.setText("100")
        assert gas.save() == "failed"
        gas.c6_source.setText("实验室扩展分析")
        assert gas.save() == "saved"
        assert gas.current.c6_plus_molar_mass_g_mol == 100.0
    finally:
        _close(window, app)


def test_save_reopen_restart_and_original_adopted_values(tmp_path, app):
    window, page, gas = _window(tmp_path, app)
    workspace = window.session.path
    try:
        _valid(gas, total=99.0)
        assert gas.normalize(confirm=False)
        assert gas.save() == "saved"
        identity = (gas.current.composition_id, gas.current.version)
        assert gas.current.normalized
        assert sum(value or 0.0 for value in gas.current.raw_mol_percent.values()) == pytest.approx(99.0)
        assert sum(gas.current.adopted_mol_percent.values()) == pytest.approx(100.0)
        gas._load(gas.manager.get(*identity))
        assert gas.name_edit.text() == "井区代表气样"
    finally:
        _close(window, app)
    reopened = M1AggregateMainWindow()
    try:
        reopened.session.open(workspace)
        reopened.reset_context()
        reopened.navigate(1)
        reopened.m1_data.tabs.setCurrentIndex(2)
        reopened.m1_data.gas_page.refresh_context(force=True)
        assert reopened.m1_data.gas_page.list_widget.count() == 1
        reopened.m1_data.gas_page.list_widget.setCurrentRow(0)
        assert reopened.m1_data.gas_page.current.composition_id == identity[0]
    finally:
        _close(reopened, app)


def test_one_composition_can_link_multiple_stations(tmp_path, app):
    window, page, gas = _window(tmp_path, app)
    try:
        page.manager.add_well(page.region.project.ref, WellInput(well_name="二号井站", x_m=600.0, y_m=200.0))
        page.region = page.manager.get_region(page.region.project.ref)
        page._load_region(page.region)
        gas.refresh_context(force=True)
        assert gas.station_list.count() == 2
        _valid(gas)
        assert gas.save() == "saved"
        assert len(gas.current.station_ids) == 2
        assert gas.current.station_scope == "all_region"
    finally:
        _close(window, app)


def test_project_isolation_and_no_change_does_not_write(tmp_path, app):
    window, page, gas = _window(tmp_path / "a", app, name="项目A")
    try:
        _valid(gas)
        assert gas.save() == "saved"
        db = Path(window.session.document.m1_database)
        before = sqlite_count(db, "m1_gas_compositions")
        assert gas.save() == "no_change"
        assert sqlite_count(db, "m1_gas_compositions") == before == 1
        other_root = tmp_path / "b"
        other_root.mkdir()
        other, _other_page, other_gas = _window(other_root, app, name="项目B")
        try:
            assert other_gas.list_widget.count() == 0
        finally:
            _close(other, app)
    finally:
        _close(window, app)


def sqlite_count(path, table):
    import sqlite3
    with sqlite3.connect(path) as db:
        return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_service_rejects_cross_project_station_and_preserves_contract_tables(tmp_path):
    # The UI extension is additive and never writes a frozen gas_mixture record.
    from modules.module1_basic_data.region_repository import RegionRepository
    from modules.module1_basic_data.region_service import RegionAggregateService
    from modules.module1_basic_data.region_contracts import Calibration

    image = tmp_path / "map.png"
    Image.new("RGB", (20, 20), "navy").save(image)
    region_repo = RegionRepository(tmp_path / "data.sqlite")
    region = RegionAggregateService(region_repo, asset_root=tmp_path / "assets", owner_project_id="A").create(
        Calibration(region_name="A区", east_west_m=100.0, north_south_m=100.0, north_up=True,
                    coordinate_type="CGCS2000", control_pixel_u=10.0, control_pixel_v=10.0,
                    control_longitude_deg=105.0, control_latitude_deg=30.0,
                    quality_origin="development_synthetic"),
        image, actor="tester",
    )
    region_repo.close()
    repo = GasCompositionRepository(tmp_path / "data.sqlite")
    service = GasCompositionService(repo, owner_workspace_id="A")
    values = {code: 0.0 for code in COMPONENT_CODES}
    values["C1"] = 90.0
    values["H2S"] = 10.0
    try:
        with pytest.raises(M1Error):
            service.save(region_id=region.aggregate_id, region_version=1, name="坏关联", sample_period=None,
                         data_source=None, notes=None, raw_mol_percent=values, adopted_mol_percent=values,
                         normalized=False, c6_plus_molar_mass_g_mol=None, c6_plus_source=None,
                         station_scope="selected", station_ids=("other-project-station",))
        assert repo.db.execute("SELECT COUNT(*) FROM records WHERE kind='gas_mixture'").fetchone()[0] == 0
    finally:
        repo.close()


def test_manual_edit_after_normalization_requires_new_explicit_decision(tmp_path, app):
    window, _page, gas = _window(tmp_path, app)
    try:
        _valid(gas, total=99.0)
        assert gas.normalize(confirm=False)
        gas.inputs["C2"].setText("1")
        assert not gas._normalized
        assert gas._normalization_source is None
        assert gas.save() == "failed"
    finally:
        _close(window, app)


def test_same_station_supports_distinguishable_periods(tmp_path, app):
    window, _page, gas = _window(tmp_path, app)
    try:
        _valid(gas)
        gas.period_edit.setText("2026年9月")
        assert gas.save() == "saved"
        gas.copy_composition()
        gas.name_edit.setText("井区代表气样")
        gas.period_edit.setText("2026年10月")
        assert gas.save() == "saved"
        # Sampling labels do not create another physical composition snapshot.
        assert gas.list_widget.count() == 1
        assert gas.current.version == 1

    finally:
        _close(window, app)
