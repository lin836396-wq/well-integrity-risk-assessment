"""Module-2 scene adoption from the current Module-1 UI records; no solver."""
from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication

from leak_risk_desktop.m1_aggregate_window import M1AggregateMainWindow
from modules.module1_basic_data.gas_composition import COMPONENT_CODES
from modules.module1_basic_data.weather_data import JointWindCondition, RepresentativeWind


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def no_solver(monkeypatch):
    import modules.module3_dispersion.router as router
    import modules.module4_fire_explosion.publication as publication
    import services.module3_vce_adapter as link

    calls = []

    def forbidden(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("scene source editing must not execute or publish")

    monkeypatch.setattr(router, "route_module3", forbidden)
    monkeypatch.setattr(publication, "publish_m4_effect_field", forbidden)
    monkeypatch.setattr(link, "run_steady_gaussian_vce_link", forbidden)
    yield
    assert calls == []


def _build_project(tmp_path, app, *, name="模块2资料带入测试", ambient_temperature_c=15.0):
    tmp_path.mkdir(parents=True, exist_ok=True)
    image = tmp_path / "map.png"
    Image.new("RGB", (100, 50), "#244b66").save(image)
    window = M1AggregateMainWindow()
    window.session.create(name)
    workspace = tmp_path / "workspace.json"
    window.session.save(workspace)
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
    aggregate = next(iter(page.manager.loaded.values()))

    raw = {code: 0.0 for code in COMPONENT_CODES}
    raw["C1"] = 90.0
    raw["H2S"] = 10.0
    gas = page.gas_page.manager.save(
        region_id=aggregate.aggregate_id,
        region_version=aggregate.version,
        name="井区代表气样",
        sample_period=None,
        data_source="实验室分析",
        notes=None,
        raw_mol_percent=raw,
        adopted_mol_percent=raw,
        normalized=False,
        c6_plus_molar_mass_g_mol=None,
        c6_plus_source=None,
        station_scope="all_region",
        station_ids=(),
    )
    representative = page.weather_page.manager.save(
        name="冬季代表风况",
        measurement_height_m=10.0,
        ambient_temperature_c=ambient_temperature_c,
        ambient_absolute_pressure_kpa=101.325,
        region_identities=((aggregate.aggregate_id, aggregate.version),),
        mode="representative",
        representative_wind=RepresentativeWind(
            direction_code="N", direction_deg=0.0,
            representative_speed_m_s=2.5, stability_class="D",
        ),
        wind_rose_rows=(),
        station_name=None,
        station_location=None,
        statistics_start_date=None,
        statistics_end_date=None,
        data_source="现场资料",
        notes=None,
    )
    rose = page.weather_page.manager.save(
        name="年度联合风况",
        measurement_height_m=10.0,
        ambient_temperature_c=20.0,
        ambient_absolute_pressure_kpa=100.0,
        region_identities=((aggregate.aggregate_id, aggregate.version),),
        mode="wind_rose",
        representative_wind=None,
        wind_rose_rows=(
            JointWindCondition(
                direction_label="N", direction_deg=0.0,
                speed_lower_m_s=0.0, speed_upper_m_s=2.0,
                representative_speed_m_s=1.0, stability_class="D",
                frequency_percent=50.0,
            ),
            JointWindCondition(
                direction_label="S", direction_deg=180.0,
                speed_lower_m_s=2.0, speed_upper_m_s=4.0,
                representative_speed_m_s=3.0, stability_class="E",
                frequency_percent=50.0,
            ),
        ),
        station_name=None,
        station_location=None,
        statistics_start_date=None,
        statistics_end_date=None,
        data_source="联合频率表",
        notes=None,
    )
    window.navigate(2)
    scenario = window.scenarios
    scenario.new()
    app.processEvents()
    return window, workspace, aggregate, gas, representative, rose


def _close(window, app):
    window.scenarios.confirm_leave = lambda: "discard"
    window.m1_data.region_dirty = False
    window.m1_data.well_dirty = False
    window.confirm_unsaved = lambda: "discard"
    window.close()
    app.processEvents()


def _select_sources(page, *, weather_name="冬季代表风况", condition=1):
    page.region_combo.setCurrentIndex(1)
    assert page.station_combo.count() == 2
    page.gas_combo.setCurrentIndex(1)
    weather_index = next(
        index for index in range(page.weather_combo.count())
        if page.weather_combo.itemText(index) == weather_name
    )
    page.weather_combo.setCurrentIndex(weather_index)
    page.wind_condition_combo.setCurrentIndex(condition)


def _gas_row(page, code):
    return next(
        row for row in range(page.gas_table.rowCount())
        if page.gas_table.item(row, 0).data(0x0100) == code
    )


def test_region_gas_weather_adoption_save_reopen_and_restart(tmp_path, app):
    window, workspace, aggregate, gas, representative, _rose = _build_project(tmp_path, app)
    try:
        page = window.scenarios
        page.name.setText("北风稳态场景")
        _select_sources(page)
        page.collect()
        values = dict(page.doc.scenario.model_parameters.values)
        assert values["source_x_m"] == 500.0 and values["source_y_m"] == 250.0
        assert [values[key] for key in (
            "domain_x_min_m", "domain_x_max_m", "domain_y_min_m", "domain_y_max_m"
        )] == [0.0, 1000.0, 0.0, 500.0]
        assert values["coordinate_system"]["x_axis_direction"] == "east"
        assert [(item["component_id"], item["mole_fraction"])
                for item in values["components"]] == [("CH4", 0.9), ("H2S", 0.1)]
        assert values["wind_x_m_s"] == 0.0 and values["wind_y_m_s"] == -2.5
        assert values["wind_reference_height_m"] == 10.0
        assert values["ambient_temperature_k"] == pytest.approx(288.15)
        assert values["ambient_pressure_pa"] == 101325.0
        assert values["stability_class"] == "D"
        before = gas.content_sha256
        page.save()
        assert gas.content_sha256 == before, "Module-1 source must remain untouched"
        page.reload_history()
        page.history.setCurrentRow(0)
        page.open_selected()
        assert page.region_combo.currentText() == "测试区域"
        assert page.gas_combo.currentText() == "井区代表气样"
        assert page.weather_combo.currentText() == "冬季代表风况"
    finally:
        _close(window, app)

    reopened = M1AggregateMainWindow()
    try:
        reopened.session.open(workspace)
        reopened.reset_context()
        reopened.navigate(2)
        page = reopened.scenarios
        page.reload_history()
        page.history.setCurrentRow(0)
        page.open_selected()
        assert page.region_combo.currentText() == "测试区域"
        assert page.station_combo.currentText() == "定位基准井站"
        assert page.gas_combo.currentText() == "井区代表气样"
        assert page.weather_combo.currentText() == "冬季代表风况"
        assert page.range_mode.currentData() == "map"
    finally:
        _close(reopened, app)


def test_custom_range_does_not_change_coordinate_system(tmp_path, app):
    window, _workspace, _aggregate, _gas, _representative, _rose = _build_project(tmp_path, app)
    try:
        page = window.scenarios
        page.name.setText("自定义范围")
        _select_sources(page)
        inherited_coordinate = dict(page._regions[page.region_combo.currentData()].coordinate_system)
        page.range_mode.setCurrentIndex(page.range_mode.findData("custom"))
        for key, value in {
            "domain_x_min_m": "100", "domain_x_max_m": "900",
            "domain_y_min_m": "100", "domain_y_max_m": "400",
        }.items():
            page.range_edits[key].setText(value)
        page.collect()
        values = dict(page.doc.scenario.model_parameters.values)
        assert dict(values["coordinate_system"]) == inherited_coordinate
        assert values["domain_x_min_m"] == 100.0
        assert values["domain_y_max_m"] == 400.0
        assert next(item for item in page.doc.scenario.upstream_records
                    if item["source_type"] == "m1_region_selection")["range_mode"] == "custom"
    finally:
        _close(window, app)


def test_invalid_scene_composition_is_not_normalized_or_written_back(tmp_path, app):
    window, _workspace, _aggregate, gas, _representative, _rose = _build_project(tmp_path, app)
    try:
        page = window.scenarios
        page.name.setText("错误组成")
        _select_sources(page)
        original = gas.content_sha256
        h2s_row = _gas_row(page, "H2S")
        page.gas_table.item(h2s_row, 1).setText("5")
        with pytest.raises(Exception, match="95.0000"):
            page.collect()
        assert page.gas_table.item(h2s_row, 1).text() == "5"
        page.gas_table.item(h2s_row, 1).setText("10")
        c2_row = _gas_row(page, "C2")
        page.gas_table.item(c2_row, 1).setText("不是数值")
        with pytest.raises(Exception, match="C2"):
            page.collect()
        assert page.gas_table.item(c2_row, 1).text() == "不是数值"
        assert gas.content_sha256 == original
    finally:
        _close(window, app)


def test_wind_rose_requires_and_adopts_exactly_one_joint_condition(tmp_path, app):
    window, _workspace, _aggregate, _gas, _representative, _rose = _build_project(tmp_path, app)
    try:
        page = window.scenarios
        page.name.setText("南风联合风况")
        _select_sources(page)
        stability_before = page._editor_model_value('stability_class',*page.editors['stability_class'])
        _select_sources(page, weather_name="年度联合风况", condition=2)
        page.collect()
        values = dict(page.doc.scenario.model_parameters.values)
        assert values["wind_x_m_s"] == 0.0 and values["wind_y_m_s"] == 3.0
        assert values["stability_class"] == stability_before
        source = next(item for item in page.doc.scenario.upstream_records
                      if item["source_type"] == "m1_weather_record")
        assert source["condition_index"] == 1
        assert source["wind_from_deg"] == 180.0
        assert source["representative_speed_m_s"] == 3.0
        assert "50" in page.wind_condition_combo.currentText()
    finally:
        _close(window, app)


def test_scene_local_leak_position_and_wind_adjustments_do_not_write_module1(tmp_path, app):
    window, _workspace, aggregate, _gas, representative, _rose = _build_project(tmp_path, app)
    try:
        page = window.scenarios
        page.name.setText("场景采用值调整")
        _select_sources(page)
        page.editors["source_x_m"][0].setText("520")
        # Adjust the adopted speed, not the read-only derived Y component.
        page.wind_speed_edit.setText("3")
        page._adopted_wind_changed()
        page.collect()
        values = dict(page.doc.scenario.model_parameters.values)
        assert values["source_x_m"] == 520.0
        assert values["wind_y_m_s"] == -3.0
        well = next(member.payload() for member in aggregate.members
                    if member.ref.record_id == aggregate.control_well_id)
        assert well["x_m"] == 500.0
        assert representative.representative_wind.representative_speed_m_s == 2.5
        weather = next(item for item in page.doc.scenario.upstream_records
                       if item["source_type"] == "m1_weather_record")
        assert weather["scene_local_adjustment"] is True
    finally:
        _close(window, app)


def test_project_switch_does_not_reuse_region_or_sources(tmp_path, app):
    window, _workspace, _aggregate, _gas, _representative, _rose = _build_project(tmp_path / "a", app)
    try:
        other = tmp_path / "b"
        other.mkdir()
        session = type(window.session)()
        session.create("空项目")
        session.save(other / "workspace.json")
        window.scenarios.confirm_leave = lambda: "discard"
        assert window.open_project(session.path)
        window.navigate(2)
        window.scenarios.new()
        assert window.scenarios.region_combo.count() == 1
        assert window.scenarios.gas_combo.count() == 1
        assert window.scenarios.weather_combo.count() == 1
    finally:
        _close(window, app)
