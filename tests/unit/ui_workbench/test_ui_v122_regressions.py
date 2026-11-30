"""V122 boolean-number edit identity and title fallback regressions; no solving."""
from pathlib import Path
import pytest
from test_ui_p1_scenarios import ctx, valid
from leak_risk_desktop.scenario_workspace import same_input, loads
from modules.module2_scenario.scenario import STEADY, DEGADIS


@pytest.mark.parametrize('key,bad', [('release_rate_kg_s', True), ('source_x_m', False)])
def test_boolean_numeric_collision_preserves_saved_legal_input(ctx, key, bad):
    api, *_ = ctx
    good = valid(api, STEADY)
    saved = api.persist(good)
    snap = api.persist(good, snapshot=True)
    originals = {Path(r.native.path): Path(r.native.path).read_bytes()
                 for r in (api.load(saved), api.load(snap))}
    values = loads(good.scenario_json)['model_parameters']['values']
    assert values[key] == bad and type(values[key]) is not bool
    edited = api.edit(good, parameters={**values, key: bad})
    assert edited.scenario.model_parameters.values[key] is bad
    assert edited.scenario.scenario_version == good.scenario.scenario_version + 1
    assert not api.validate(edited).can_snapshot
    with pytest.raises(ValueError, match='snapshot_blocked'):
        api.persist(edited, snapshot=True)
    assert api.load(saved).document == good  # rejection never changes the saved input
    draft = api.persist(edited)  # existing unfinished-draft semantics, not a valid snapshot
    assert api.load(draft).document.scenario.model_parameters.values[key] is bad
    assert all(path.read_bytes() == raw for path, raw in originals.items())
    fixed = api.edit(edited, parameters=values)
    assert api.validate(fixed).can_snapshot
    assert api.load(api.persist(fixed, snapshot=True)).document == fixed


def test_integer_float_equivalence_and_legal_edit_remain_supported(ctx):
    api, *_ = ctx
    good = valid(api, STEADY)
    values = loads(good.scenario_json)['model_parameters']['values']
    assert api.edit(good, parameters={**values, 'release_rate_kg_s':1}) is good
    changed = api.edit(good, parameters={**values, 'release_rate_kg_s':2})
    assert changed.scenario.scenario_version == good.scenario.scenario_version + 1
    assert api.load(api.persist(changed, snapshot=True)).document == changed


def test_legal_boolean_field_not_rejected(ctx):
    api, *_ = ctx
    doc = valid(api, DEGADIS)
    values = loads(doc.scenario_json)['model_parameters']['values']
    assert values['diagnostic_only'] is True
    assert api.edit(doc, parameters=values) is doc
    assert api.validate(doc).can_snapshot


@pytest.mark.parametrize('left,right,equal', [
    ({'a':[True]}, {'a':[1.0]}, False),
    ({'a':[False]}, {'a':[0.0]}, False),
    ({'a':[1, 0.0]}, {'a':[1.0, 0]}, True),
    ({'a':True}, {'a':True}, True),
])
def test_nested_comparison_preserves_json_boolean_meaning(left, right, equal):
    assert same_input(left, right) is equal


def test_title_fallback_survives_theme_change_without_global_font_change():
    from PySide6.QtWidgets import QApplication, QLabel
    from leak_risk_desktop.visual_theme import apply_application_theme
    app = QApplication.instance() or QApplication([])
    previous = app.font().toString()
    title = QLabel('井站含硫天然气泄漏后果与风险评价系统 H₂S / CH₄')
    title.setObjectName('AppTitle')
    for theme in ('dark', 'light'):
        apply_application_theme(theme)
        title.ensurePolished()
        assert title.font().families()[0] == 'Microsoft YaHei UI'
        assert all(title.fontMetrics().inFontUcs4(ord(c)) for c in '井₂₄')
        assert app.font().toString() == previous
