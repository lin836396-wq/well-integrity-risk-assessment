"""V126 VCE ground-overpressure map tests; interface consistency, not physics validation."""
from dataclasses import replace
import importlib.util
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QEvent, QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from contracts.m3_input import CoordinateSystem
from leak_risk_desktop.jet_field import FieldSettings
from leak_risk_desktop.m6_gis_data import M1SpatialReader
from leak_risk_desktop.trial_service import TrialRuns, loads, raw, sha
from leak_risk_desktop.vce_field import VceFieldStore
from modules.module4_fire_explosion.tno import dpbar_from_rbar, load_formal_tno_dataset


HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location("vce_helpers", HERE / "test_fire_linked_controls.py")
h = importlib.util.module_from_spec(spec); spec.loader.exec_module(h)
link_spec = importlib.util.spec_from_file_location(
    "vce_link_helpers", HERE.parents[1] / "integration/module3_module4/test_steady_gaussian_vce_link.py"
)
links = importlib.util.module_from_spec(link_spec); link_spec.loader.exec_module(links)


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def case(tmp_path, app):
    window, path, aggregate, *_ = h.sources._build_project(tmp_path, app)
    window.scenarios.dirty = False; window.navigate(4); page = window.fire_page
    page.reload(); h.fill(page, "vce")
    body = page.prepare_body(); runs = window.trial_runs()
    task = runs.submit("m4", "vce", body["inputs"], body["options"], body["metadata"])
    runs.execute(task); assert runs.read(task)[1]["status"] == "succeeded"
    reader = M1SpatialReader(window.session); context = reader.load(reader.list_regions()[0][0])
    yield SimpleNamespace(w=window, path=path, body=body, task=task, runs=runs,
                          context=context, store=VceFieldStore(runs))
    for worker in window.trial_workers: assert worker.wait(15000)
    h.sources._close(window, app); window.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def settings(**values):
    return replace(FieldSettings(nodes_per_axis=11, max_half_width_m=5000), **values)


def test_direct_field_matches_frozen_tno_points_and_preserves_native(case):
    before = {p.name: sha(p.read_bytes()) for p in (case.runs.root / case.task).iterdir() if p.is_file()}
    field = case.store.generate(case.task, case.context, settings())
    _, snapshot, result, _ = case.store.verify(case.task, case.context)
    tno = load_formal_tno_dataset()
    finite = 0
    for i, j in ((0, 0), (2, 5), (5, 5), (5, 7), (8, 8)):
        radius = math.hypot(field["x_m"][j] - snapshot.source_x_m,
                            field["y_m"][i] - snapshot.source_y_m)
        if radius == 0:
            assert np.isnan(field["values_kpa"][i, j])
            continue
        try:
            expected = dpbar_from_rbar(tno, result.r0, radius / result.sachs_length_scale_m) * snapshot.ambient_pressure_pa_a / 1000
        except Exception:
            assert np.isnan(field["values_kpa"][i, j])
        else:
            finite += 1; assert field["values_kpa"][i, j] == pytest.approx(expected, rel=1e-12)
    assert finite
    dataset = field["publication"]["dataset"]
    assert (dataset["quantity"], dataset["unit"], dataset["physical_definition"]) == (
        "overpressure", "Pa", "positive_phase_peak_side_on_overpressure")
    assert field["quality"] == "SCREENING_ONLY"
    assert before == {p.name: sha(p.read_bytes()) for p in (case.runs.root / case.task).iterdir() if p.is_file()}


def test_radii_units_unknown_domain_and_range_controls(case):
    field = case.store.generate(case.task, case.context, settings(initial_half_width_m=1))
    _, snapshot, result, _ = case.store.verify(case.task, case.context)
    assert np.isnan(field["values_kpa"][5, 5])  # R=0 is a TNO singular query, never zero-filled.
    assert field["thresholds_kpa"] == [
        snapshot.overpressure_thresholds.minor_injury_kpa,
        snapshot.overpressure_thresholds.severe_injury_kpa,
        snapshot.overpressure_thresholds.fatality_kpa,
    ]
    for radius, threshold in ((result.minor_injury_radius_m, field["thresholds_kpa"][0]),
                              (result.severe_injury_radius_m, field["thresholds_kpa"][1]),
                              (result.fatality_radius_m, field["thresholds_kpa"][2])):
        value = dpbar_from_rbar(load_formal_tno_dataset(), result.r0,
                                radius / result.sachs_length_scale_m) * snapshot.ambient_pressure_pa_a / 1000
        assert value == pytest.approx(threshold, rel=1e-12)
    assert len(field["history"]) > 1
    edge_radius = result.minor_injury_radius_m
    limited = case.store.generate(case.task, case.context, settings(
        automatic=False, initial_half_width_m=edge_radius, max_half_width_m=edge_radius))
    assert limited["boundary"]["status"] == "possibly_truncated"


@pytest.mark.parametrize("change", ["height", "source", "region", "project", "map", "result", "derived"])
def test_changed_binding_geometry_or_cache_is_rejected(case, change):
    field = case.store.generate(case.task, case.context, settings()); context = case.context
    chosen = settings()
    if change == "height": chosen = settings(evaluation_height_m=1.5)
    elif change == "source":
        request, state = case.runs.read(case.task); request = loads(raw(request).decode())
        request["inputs"]["source_z_m"] = 1.; request["metadata"]["well_adoption"]["final_xyz_m"][2] = 1.
        case.runs.read = lambda _: (request, state)
    elif change == "region": context = replace(context, version=999)
    elif change == "project": case.runs.owner = "another-project"
    elif change == "map": Path(context.map_path).write_bytes(b"changed")
    elif change == "result": (case.runs.root / case.task / "result.json").write_text("{}", encoding="utf-8")
    else: Path(field["path"]).write_text('{"body":{},"sha256":"wrong"}', encoding="utf-8")
    with pytest.raises((ValueError, KeyError)):
        case.store.load(case.task, context, chosen)


def _linked(case):
    request, _ = case.runs.read(case.task)
    snapshot = links.linked_snapshot()
    crs = loads(request["metadata"]["crs"])
    coordinate = CoordinateSystem.model_validate({name: crs.get(name) for name in CoordinateSystem.model_fields})
    snapshot = snapshot.model_copy(update={"coordinate_system": coordinate})
    metadata = {key: request["metadata"][key] for key in ("region_id", "region_version", "crs", "well_adoption")}
    metadata['name']='旧版联动输入'
    m3_task = case.runs.submit("m3", "gaussian_briggs_v1.1", snapshot.model_dump(mode="json"), metadata=metadata)
    case.runs.execute(m3_task); assert case.runs.read(m3_task)[1]["status"] == "succeeded"
    native = loads((case.runs.root / m3_task / "result.json").read_text(encoding="utf-8"))["payload"]
    point = request["inputs"]
    options = dict(explosion_source_id="V126-LINK", explosion_source_x_m=point["source_x_m"],
                   explosion_source_y_m=point["source_y_m"], explosion_source_z_m=0., r0=10)
    link_task = case.runs.submit("link", "steady_vce",
                                dict(snapshot=snapshot.model_dump(mode="json"), result=native), options, metadata)
    case.runs.execute(link_task); assert case.runs.read(link_task)[1]["status"] == "succeeded"
    return m3_task, link_task


def test_frozen_m3_link_preserves_source_limits_and_matches_downstream(case):
    m3_task, task = _linked(case)
    before = {p: sha(p.read_bytes()) for folder in (case.runs.root / m3_task, case.runs.root / task)
              for p in folder.iterdir() if p.is_file()}
    field = case.store.generate(task, case.context, settings())
    _, snapshot, native, _ = case.store.verify(task, case.context)
    source = field["source_metadata"]
    result_doc = loads((case.runs.root / task / "result.json").read_text(encoding="utf-8"))
    assert source["route"] == "m3_steady_gaussian_link"
    assert source["upstream_boundary_status"] == result_doc["summary"]["boundary_completeness_status"]
    assert source["source_task_id"] == m3_task
    assert snapshot.direct_vs_m3 == pytest.approx(result_doc["summary"]["total_flammable_volume_m3"])
    assert native.model_dump(mode="json") == result_doc["downstream_vce_result"]["payload"]
    from leak_risk_desktop.m6_vce import VcePage
    page = SimpleNamespace(request=case.runs.read(task)[0])
    assert VcePage.source_point(page) == (snapshot.source_x_m, snapshot.source_y_m)
    assert before == {p: sha(p.read_bytes()) for folder in (case.runs.root / m3_task, case.runs.root / task)
                      for p in folder.iterdir() if p.is_file()}


def test_legacy_link_input_recovers_exact_m3_source_without_rewriting_history(case):
    m3_task, task = _linked(case)
    request, _ = case.runs.read(task)
    assert not request['metadata'].get('linked_task_id')
    before = {p: sha(p.read_bytes()) for p in (case.runs.root/task).iterdir() if p.is_file()}
    page = case.w.fire_page
    page.mode.setCurrentIndex(page.mode.findData('steady_vce'))
    page.history.addItem('旧版联动输入', ('task',task))
    page.history.setCurrentIndex(page.history.count()-1)
    page.open_history()
    assert page.steady.currentData() == m3_task
    assert float(page.editors['source_x_m'].text()) == request['options']['explosion_source_x_m']
    assert page.center_mode.currentData() == 'manual'
    assert before == {p: sha(p.read_bytes()) for p in (case.runs.root/task).iterdir() if p.is_file()}


def test_read_restart_and_changed_settings_never_recalculate(case, monkeypatch):
    selected = settings(); field = case.store.generate(case.task, case.context, selected)
    case.store.remember_settings(case.task, case.context, selected)
    from modules.module4_fire_explosion import publication
    monkeypatch.setattr(publication, "publish_m4_effect_field", lambda *a, **k: pytest.fail("read must not evaluate"))
    for store in (case.store, VceFieldStore(TrialRuns(case.path))):
        assert store.selected_settings(case.task, case.context) == selected
        np.testing.assert_equal(store.generate(case.task, case.context, selected)["values_kpa"], field["values_kpa"])
        assert store.load(case.task, case.context, settings(nodes_per_axis=13)) is None


def _wait(worker, app):
    loop = QEventLoop(); deadline = QTimer(); deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit); worker.finished.connect(loop.quit); deadline.start(15000)
    if worker.isRunning(): loop.exec()
    deadline.stop(); app.processEvents(); assert not worker.isRunning()


def test_lazy_page_render_reentry_and_project_reset(case, app):
    window = case.w; framework = window.results_framework
    assert framework.vce_page is None
    window.show(); window.navigate(6); framework.tabs.setCurrentIndex(2); app.processEvents()
    assert framework.vce_page is None
    framework.fire_tabs.setCurrentIndex(2); app.processEvents(); page = framework.vce_page
    assert page.request is not None and page.field is None
    page.nodes.setValue(11); page.start(); worker = page.worker; page.start(); assert page.worker is worker
    _wait(worker, app)
    assert page.field is not None and "kPa" in page.notice.text()
    assert '详细计算来源' in page.detail.text()
    details=[m for m in window.session.messages if m.code=='VCE结果详情']
    assert len(details)==1 and '侧向表表压' in details[0].text and '爆炸中心' in details[0].text
    _,_,native,_=case.store.verify(case.task,case.context)
    assert page.summary_values['minor'].text()==page._shown(native.minor_injury_radius_m,'m')
    assert page.summary_values['severe'].text()==page._shown(native.severe_injury_radius_m,'m')
    assert page.summary_values['fatal'].text()==page._shown(native.fatality_radius_m,'m')
    assert '爆炸中心' in page.summary_values['minor'].toolTip()
    page.draw(reset=True); page.canvas.draw(); assert len(page.fig.axes) == 2
    assert any("爆炸中心" in text.get_text() for text in page.ax.texts)
    assert sum("kPa" in text.get_text() for text in page.ax.texts) >= 3
    framework.fire_tabs.setCurrentIndex(0); framework.fire_tabs.setCurrentIndex(2)
    assert page.field is not None
    framework.reset(); assert page.field is None and page.context is None and page.request is None


def test_project_change_resets_display_only_controls(case, app):
    window = case.w; framework = window.results_framework
    window.show(); window.navigate(6); framework.tabs.setCurrentIndex(2)
    framework.fire_tabs.setCurrentIndex(2); app.processEvents(); page = framework.vce_page
    page.auto.setChecked(False); page.initial.setText('17.5'); page.maximum.setValue(321)
    page.nodes.setValue(31); page.cloud.setChecked(False); page.contours.setChecked(False)
    page.labels.setChecked(False); page.opacity.setValue(73)
    page.advanced_toggle.setChecked(True)
    page._controls_scroll.verticalScrollBar().setValue(page._controls_scroll.verticalScrollBar().maximum())
    page._owner = 'another-workspace'

    page.reset()

    assert page._owner == window.session.document.workspace_id
    assert page.auto.isChecked() and page.initial.text() == ''
    assert page.maximum.value() == page.store_type.default_max_half_width_m
    assert page.nodes.value() == 81
    assert page.cloud.isChecked() and page.contours.isChecked() and page.labels.isChecked()
    assert page.opacity.value() == 45
    assert not page.advanced_toggle.isChecked() and page.advanced_panel.isHidden()
    assert page._controls_scroll.verticalScrollBar().value() == 0
