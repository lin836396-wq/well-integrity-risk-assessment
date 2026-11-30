"""Focused checks for the engineer-facing Module 2 page; no solver is run."""
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from leak_risk_desktop.p1_window import P1MainWindow
from leak_risk_desktop.scenario_engineering_page import EngineeringScenarioPage, FORBIDDEN_VISIBLE_WORDS
from leak_risk_desktop.scenario_workspace import dumps
from modules.module2_scenario.scenario import DEGADIS, GENERATED, STEADY, TRANSIENT
from test_ui_p1_scenarios import ctx, parameters
from test_ui_m2_scene_sources import _build_project, _select_sources, _close


@pytest.fixture
def sourced_window(tmp_path):
    app = QApplication.instance() or QApplication([])
    window, workspace, region, gas, weather, rose = _build_project(tmp_path, app)
    _select_sources(window.scenarios)
    try:
        yield window, app, region, gas
    finally:
        _close(window, app)


@pytest.fixture
def integrated_window(ctx):
    app = QApplication.instance() or QApplication([])
    api, service, records, bundle = ctx
    window = P1MainWindow()
    old_page = window.scenarios
    window.scenario_scroll.takeWidget()
    window.scenarios = EngineeringScenarioPage(window)
    window.scenario_scroll.setWidget(window.scenarios)
    old_page.deleteLater()
    assert window.open_project(api.session.path)
    window.show()
    app.processEvents()
    yield window, app, service, records, bundle
    window.scenarios.confirm_leave = lambda: "discard"
    window.confirm_unsaved = lambda: "discard"
    window.close()
    app.processEvents()


@pytest.fixture(autouse=True)
def no_solver_or_publication(monkeypatch):
    import modules.module3_dispersion.router as m3
    import modules.module4_fire_explosion.publication as m4_publication
    import services.module3_vce_adapter as link

    calls = []

    def forbidden(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("scenario editing must not run or publish")

    monkeypatch.setattr(m3, "route_module3", forbidden)
    monkeypatch.setattr(m4_publication, "publish_m4_effect_field", forbidden)
    monkeypatch.setattr(link, "run_steady_gaussian_vce_link", forbidden)
    yield calls
    assert calls == []


def set_parameters(page, values):
    for key, value in values.items():
        if key in GENERATED or key not in page.editors:
            continue
        editor, definition = page.editors[key]
        text = dumps(value) if definition["kind"] in ("json", "number", "bool") else str(value)
        if hasattr(editor, "setPlainText"):
            editor.setPlainText(text)
        elif hasattr(editor, "setCurrentText"):
            if editor.findText(text) < 0:
                editor.addItem(text)
            editor.setCurrentText(text)
        else:
            editor.setText(text)


def visible_text(page):
    parts = []
    for kind in (QLabel, QPushButton):
        for widget in page.findChildren(kind):
            if widget.isVisibleTo(page):
                parts.extend((widget.text(), widget.toolTip()))
    return "\n".join(parts)


def test_plain_language_layout_states_and_no_developer_terms(integrated_window):
    window, app, *_ = integrated_window
    window.navigate(2)
    page = window.scenarios
    buttons = {item.text() for item in page.findChildren(QPushButton)}
    assert {"新建场景", "复制场景", "编辑场景", "保存场景", "取消", "删除场景"} <= buttons
    assert page.state_label.text() == "当前状态：未选择场景"
    for forbidden in FORBIDDEN_VISIBLE_WORDS:
        assert forbidden not in visible_text(page)
    page.new()
    app.processEvents()
    assert page.state_label.text() == "当前状态：新建"
    assert page.name.hasFocus()
    assert page.run_button is not None and not page.run_button.isEnabled()


def test_representative_new_adopt_override_save_reopen_copy(sourced_window):
    window, app, region, gas = sourced_window
    page = window.scenarios
    page.name.setText("稳态泄漏场景")
    page.collect()
    well = page._regions[page.region_combo.currentData()].stations[0]
    assert page.doc.scenario.source_x_m == well.x_m
    assert page.doc.scenario.source_y_m == well.y_m
    assert page.doc.scenario.gas_mixture_id == gas.composition_id
    assert well.name == page.station_combo.currentText()
    assert gas.name in page.adopted_summary.text()
    assert "代表风速2.5 m/s" in page.adopted_summary.text()
    assert "release_rate_kg_s" not in page.doc.scenario.model_parameters.values

    # A scenario-only change must not alter the Module 1 well record.
    original_x = well.x_m
    page.editors["source_x_m"][0].setText(dumps(original_x + 12.5))
    page.mark()
    page.save()
    assert page.source_catalog.region(region.aggregate_id, region.version).stations[0].x_m == original_x
    assert page.view_state == "view" and not page.dirty
    saved_id = page.doc.scenario.scenario_id
    assert page.doc.scenario.source_x_m == original_x + 12.5

    page.reload_history()
    page.history.setCurrentRow(0)
    page.open_selected()
    assert page.doc.scenario.scenario_id == saved_id
    assert page.doc.scenario.source_x_m == original_x + 12.5
    page.edit_current()
    page.copy()
    assert page.doc.scenario.scenario_id != saved_id
    assert page.doc.scenario.source_x_m == original_x + 12.5
    assert page.state_label.text() == "当前状态：新建"


@pytest.mark.parametrize("mode", [STEADY, TRANSIENT, DEGADIS])
def test_model_specific_fields_remain_separate(integrated_window, mode):
    window, app, *_ = integrated_window
    window.navigate(2)
    page = window.scenarios
    page.confirm_leave = lambda: "discard"
    page.mode.setCurrentIndex(page.mode.findData(mode))
    page.new()
    keys = set(page.editors)
    if mode == STEADY:
        assert "eval_height_m" in keys and "release_start_time_s" not in keys
    elif mode == TRANSIENT:
        assert "release_start_time_s" in keys and "eval_heights_m" in keys
    else:
        assert "diagnostic_only" in keys and "eval_heights_m" not in keys
        assert "不支持从模块1自动带入" not in page.base_label.text()
        for key in ("mass_release_rate_kg_s", "equivalent_source_radius_m", "source_temperature_k"):
            assert page.editors[key][0].isReadOnly()


def test_cancel_restores_saved_values_and_project_switch_clears_context(sourced_window, tmp_path):
    from leak_risk_desktop.workspace import WorkspaceSession

    window, app, *_ = sourced_window
    page = window.scenarios
    page.name.setText("待保存")
    page.save()
    page.edit_current()
    page.name.setText("未保存改名")
    page.mark()
    page.cancel_edit()
    assert page.name.text() == "待保存" and page.view_state == "view"

    other = WorkspaceSession()
    other.create("另一项目")
    other.save(tmp_path / "other.json")
    assert window.open_project(other.path)
    assert page.doc is None and page.history.count() == 0
    assert "尚未选择" in page.assignment_label.text()


def test_incomplete_scene_reports_engineering_problem_without_starting_solver(sourced_window):
    window, app, *_ = sourced_window
    page = window.scenarios
    page.validate()
    text = page.report.toPlainText()
    assert "需要补充或修正" in text
    assert not page.prepare_button.isEnabled()
    for forbidden in FORBIDDEN_VISIBLE_WORDS:
        assert forbidden not in text
