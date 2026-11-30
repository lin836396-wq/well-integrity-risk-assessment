"""Source-term entry, conversion and preservation in the scenario editor."""
import pytest

from leak_risk_desktop.model_advice_panel import transferred_parameters
from leak_risk_desktop.scenario_workspace import STEADY, TRANSIENT, DEGADIS
from test_ui_trial import app, ctx


@pytest.mark.parametrize("mode", [STEADY, TRANSIENT])
def test_transfer_mixture_rate_without_inventing_equivalent_source(mode):
    values = dict(release_rate_kg_s=1.75, release_end_time_s=8.0,
                  hole_radius_m=0.05, source_height_m=2, ambient_temperature_k=290)
    result = transferred_parameters(values, mode, DEGADIS)
    assert result["mass_release_rate_kg_s"] == 1.75
    assert "equivalent_source_radius_m" not in result
    assert "source_temperature_k" not in result


def test_manual_switch_retains_mass_rate_from_editor(ctx, app):
    window, _, _ = ctx
    page = window.scenarios
    assert page.active_mode == STEADY
    page.editors["release_rate_kg_s"][0].setText("1.75")
    page.mode.setCurrentIndex(page.mode.findData(DEGADIS))
    assert page.editors["mass_release_rate_kg_s"][0].text() == "1.75"
    assert page.editors["source_temperature_k"][0].text() == ""
    assert page.editors["equivalent_source_radius_m"][0].text() == ""
    page.dirty = False


def test_source_fields_save_and_validate(ctx, app):
    window, _, _ = ctx
    page = window.scenarios
    page.dirty = False
    page.select_mode(DEGADIS)
    page.new()
    fields = {"mass_release_rate_kg_s": "质量释放率", "equivalent_source_radius_m": "等效面源半径",
              "source_temperature_k": "重气源温度"}
    for key, label in fields.items():
        editor = page.editors[key][0]
        source_tab = next(page.tabs.widget(i) for i in range(page.tabs.count()) if page.tabs.tabText(i) == "泄漏参数")
        assert source_tab.isAncestorOf(editor)
        assert editor.placeholderText() == "请填写" + label
        assert editor.text() == ""
    page.name.setText("源项录入测试")
    page.save()
    with pytest.raises(ValueError) as error:
        page.validate()
    assert all("请填写" + label in str(error.value) for label in fields.values())

    page.edit_current()
    for key, value in zip(fields, ("1.75", "2.25", "-10")):
        page.editors[key][0].setText(value)
    page.save()
    saved = page.api.items()
    latest = max((item.document for _, item, _ in saved if item and
                  item.document.scenario.scenario_id == page.doc.scenario.scenario_id),
                 key=lambda doc: doc.scenario.scenario_version)
    assert [latest.scenario.model_parameters.values[key] for key in fields] == [1.75, 2.25, 263.15]
    assert page.editors["source_temperature_k"][0].text() == "-10"


@pytest.mark.parametrize(("field", "text"), [("mass_release_rate_kg_s", "0"),
                         ("equivalent_source_radius_m", "-1"), ("source_temperature_k", "-273.15"),
                         ("source_temperature_k", "true"), ("mass_release_rate_kg_s", "1e400")])
def test_nonphysical_or_non_numeric_input_rejected(ctx, app, field, text):
    window, _, _ = ctx
    page = window.scenarios
    page.dirty = False
    page.select_mode(DEGADIS)
    page.new()
    editor, definition = page.editors[field]
    editor.setText(text)
    with pytest.raises(ValueError):
        page._editor_model_value(field, editor, definition)
