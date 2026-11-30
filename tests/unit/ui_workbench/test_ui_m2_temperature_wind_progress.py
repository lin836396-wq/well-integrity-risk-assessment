"""Focused checks for the v0.1.5 scenario inputs and truthful task progress."""
from __future__ import annotations

import importlib.util
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from leak_risk_desktop.scenario_sources import meteorological_wind_vector
from leak_risk_desktop.trial_service import TrialRuns


HERE = Path(__file__).parent


def _helper(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sources = _helper(HERE / "test_ui_m2_scene_sources.py", "v015_source_helpers")


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


def _close(window, app):
    sources._close(window, app)


def test_celsius_source_roundtrip_chinese_enums_and_derived_wind(tmp_path, app):
    window, _workspace, _aggregate, _gas, _weather, _rose = sources._build_project(tmp_path, app)
    try:
        page = window.scenarios
        page.name.setText("摄氏度与风况")
        # Make the actual well source explicit without changing the business contract.
        key = next(iter(page._regions))
        region = page._regions[key]
        station = replace(region.stations[0], surface_category="open_country")
        page._regions[key] = replace(region, stations=(station,))
        sources._select_sources(page)

        assert float(page.editors["ambient_temperature_k"][0].text()) == 15.0
        assert page.editors["stability_class"][0].currentData() == "D"
        assert "中性" in page.editors["stability_class"][0].currentText()
        assert page.editors["surface_category"][0].currentData() == "open_country"
        assert page.editors["surface_category"][0].currentText() == "开阔地"
        assert page.editors["wind_x_m_s"][0].isReadOnly()
        assert page.editors["wind_y_m_s"][0].isReadOnly()

        page.collect()
        values = dict(page.doc.scenario.model_parameters.values)
        assert values["ambient_temperature_k"] == pytest.approx(288.15)
        assert values["stability_class"] == "D"
        assert values["surface_category"] == "open_country"
        assert (values["wind_x_m_s"], values["wind_y_m_s"]) == (0.0, -2.5)

        page.editors["ambient_temperature_k"][0].setText("20")
        page.collect()
        assert dict(page.doc.scenario.model_parameters.values)["ambient_temperature_k"] == pytest.approx(293.15)
        page.render()
        assert float(page.editors["ambient_temperature_k"][0].text()) == 20.0
    finally:
        _close(window, app)


@pytest.mark.parametrize(
    "direction,expected",
    [(0.0, (0.0, -2.0)), (90.0, (-2.0, 0.0)),
     (180.0, (0.0, 2.0)), (270.0, (2.0, 0.0))],
)
def test_meteorological_direction_component_signs(direction, expected):
    actual = meteorological_wind_vector(direction, 2.0)
    assert actual == pytest.approx(expected, abs=1e-12)


def test_nonzero_gas_components_are_first_without_identity_change(tmp_path, app):
    window, _workspace, _aggregate, _gas, _weather, _rose = sources._build_project(tmp_path, app)
    try:
        page = window.scenarios
        page.name.setText("组成排序")
        sources._select_sources(page)
        codes = [page.gas_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
                 for row in range(page.gas_table.rowCount())]
        assert codes[:2] == ["C1", "H2S"]
        assert set(codes) == set(sources.COMPONENT_CODES)
        page.collect()
        adopted = dict(page.doc.scenario.model_parameters.values)["components"]
        assert [(row["component_id"], row["mole_fraction"]) for row in adopted] == [
            ("CH4", 0.9), ("H2S", 0.1)
        ]
    finally:
        _close(window, app)


def test_switching_weather_preserves_manual_adopted_wind_until_explicit_reapply(tmp_path, app):
    window, _workspace, _aggregate, _gas, _weather, _rose = sources._build_project(tmp_path, app)
    try:
        page = window.scenarios
        page.name.setText("风况重新带入")
        sources._select_sources(page)
        page.wind_speed_edit.setText("4")
        page._adopted_wind_changed()
        rose_index = next(
            index for index in range(page.weather_combo.count())
            if page.weather_combo.itemText(index) == "年度联合风况"
        )
        page.weather_combo.setCurrentIndex(rose_index)
        assert float(page.wind_speed_edit.text()) == 4.0
        assert "手动采用值已保留" in page.weather_summary.text()
        page.wind_condition_combo.setCurrentIndex(1)
        assert float(page.wind_speed_edit.text()) == 4.0
        page._reapply_weather_defaults()
        assert float(page.wind_speed_edit.text()) == 1.0
    finally:
        _close(window, app)


def test_trial_state_records_only_real_stages_and_result_counts(tmp_path, monkeypatch):
    session = sources.M1AggregateMainWindow().session
    session.create("阶段测试")
    workspace = tmp_path / "workspace.json"
    session.save(workspace)
    runs = TrialRuns(workspace)
    from data import standard_scenario
    task = runs.submit("m3", "gaussian_briggs_v1.1", standard_scenario())
    native = {"x_global_m": [[0.0, 1.0], [0.0, 1.0]]}
    monkeypatch.setattr(runs, "_compute", lambda *_: (
        {"payload": native}, (), {}
    ))
    _request, state = runs.execute(task)
    assert state["status"] == "succeeded"
    assert state["stage_history"] == [
        "正在准备输入", "正在启动模型", "正在执行计算",
        "正在保存结果", "正在核对结果完整性", "已完成",
    ]
    assert state["progress"] == {"kind": "grid", "rows": 2, "columns": 2, "nodes": 4}
