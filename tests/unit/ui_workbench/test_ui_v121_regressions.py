"""V121 source adoption and draft gates, without solving or publishing."""
import pytest
from PySide6.QtWidgets import QApplication

from test_ui_m2_scene_sources import _build_project, _select_sources, _close, no_solver
from leak_risk_desktop.m1_aggregate_window import M1AggregateMainWindow


@pytest.fixture
def scene(tmp_path):
    app = QApplication.instance() or QApplication([])
    values = _build_project(tmp_path, app)
    try:
        yield values, app
    finally:
        _close(values[0], app)


def test_incomplete_draft_persists_but_snapshot_remains_blocked(scene):
    (window, *_), app = scene
    page = window.scenarios
    _select_sources(page)
    page.name.setText("未完成泄漏条件")
    page.save()
    assert not page.dirty
    assert "release_rate_kg_s" not in page.doc.scenario.model_parameters.values
    check = page.api.validate(page.doc)
    assert not check.can_snapshot
    refs = tuple(window.session.document.scenario_refs)
    with pytest.raises(ValueError, match="snapshot_blocked"):
        page.api.persist(page.doc, snapshot=True)
    assert tuple(window.session.document.scenario_refs) == refs


def test_rose_selected_row_and_adopted_values_survive_restart(scene):
    (window, workspace, _region, _gas, _weather, rose), app = scene
    page = window.scenarios
    _select_sources(page, weather_name=rose.name, condition=2)
    assert page.weather_combo.isEnabled() and page.wind_condition_combo.isEnabled()
    assert page.weather_combo.parentWidget() is not None
    page.wind_speed_edit.setText("4")
    page._adopted_wind_changed()
    page.name.setText("南风采用值")
    page.save()
    before = page.doc.scenario.to_json()
    fresh = M1AggregateMainWindow()
    try:
        assert fresh.open_project(workspace)
        fresh.navigate(2)
        p = fresh.scenarios
        p.history.setCurrentRow(0)
        p.open_selected()
        assert p.doc.scenario.to_json() == before
        assert p.weather_combo.currentData().weather_id == rose.weather_id
        assert p.wind_condition_combo.currentData() == ("wind_rose", 1)
        assert float(p.wind_speed_edit.text()) == 4.0
        assert float(p.editors["wind_y_m_s"][0].text()) == 4.0
        assert p.editors["wind_y_m_s"][0].isReadOnly()
        p.edit_current()
        p.collect()
        assert p.doc.scenario.to_json() == before
    finally:
        _close(fresh, app)


def test_invalid_visible_wind_cannot_reuse_previous_vector(scene):
    (window, *_), app = scene
    page = window.scenarios
    _select_sources(page)
    page.wind_speed_edit.setText("不是数值")
    page._adopted_wind_changed()
    with pytest.raises(ValueError, match="风速"):
        page.collect()
    assert page.wind_speed_edit.text() == "不是数值"
