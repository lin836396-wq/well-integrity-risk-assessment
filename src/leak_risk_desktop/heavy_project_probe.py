"""Repeat the cold-source desktop acceptance flow on an isolated imported copy."""
from pathlib import Path
import hashlib
import json
import math
import os
import sys
import time
import traceback

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
from .project_transfer import export_project, import_project
from .scenario_workspace import DEGADIS, STEADY
from .trial_window import TrialMainWindow
from modules.module3_dispersion.degadis.native_input import parse_native_input


def open_scene(page, mode, identity=None):
    for index in range(page.history.count()):
        row = page.history.item(index)
        scene = page.api.load(row.data(Qt.ItemDataRole.UserRole)).document.scenario
        if scene.calculation_mode == mode and (identity is None or scene.scenario_id == identity):
            page.history.setCurrentRow(index)
            page.open_selected()
            assert page.doc.scenario.scenario_id == scene.scenario_id
            return page.doc.scenario
    raise ValueError(f"Missing saved scene for {mode}")


def draw_result(window, task, app):
    import numpy as np
    from .latest_results import current_static_rows
    window.navigate(6)
    page = window.results_framework.overview
    expected = {t for t, _, _ in current_static_rows(window.trial_runs(), window.scenarios.api,
                (page.context.region_id, page.context.version))}
    actual = {page.sources.itemData(i, Qt.ItemDataRole.UserRole + 2)
              for i in range(1, page.sources.count())}
    assert actual == expected and task in actual
    page.sources.setCurrentIndex(page.sources.findData(task, Qt.ItemDataRole.UserRole + 2))
    assert page.static_result.task_id == task
    assert set(page.static_result.layers) == {"gas", "gas_mass"}
    for key in ("gas", "gas_mass"):
        page.layer_controls["gas"].setChecked(key == "gas")
        page.layer_controls["gas_mass"].setChecked(key == "gas_mass")
        page.redraw()
        page.canvas.draw()
        app.processEvents()
        artist = page.result_artists[key]
        assert artist.get_visible() and np.ma.count(artist.get_array()) > 0
        layer = page.static_result.layers[key]
        row, col = np.argwhere(np.isfinite(layer.values) & (layer.values > 0))[0]
        x, y = float(layer.x_m[row,col]), float(layer.y_m[row,col])
        query = page.concentration_query.value_text(key, x, y)
        assert ("vol%" if key == "gas" else "kg/m³") in query, query
        page.fig.savefig(Path(os.environ["WELLSTATIONRISK_SETTINGS_DIR"]).parent / f"{key}.png")
    return page.static_result.layers["gas"].title


def run_scene(w, app, original, name, source_k, expected):
    page = w.scenarios
    values = original.model_parameters.values
    page.new()
    assert page.active_mode == DEGADIS
    assert "重气扩散运行设置" not in [page.tabs.tabText(i) for i in range(page.tabs.count())]
    page.name.setText(name)
    for key in ("mass_release_rate_kg_s", "equivalent_source_radius_m", "source_temperature_k",
                "surface_roughness_length_m", "grid_dx_m", "grid_dy_m"):
        value = source_k - 273.15 if key == "source_temperature_k" else values[key]
        page.editors[key][0].setText(f"{value:g}")
    page.save()
    scene = page.doc.scenario
    assert scene.scenario_id != original.scenario_id
    for key in ("ambient_temperature_k", "wind_speed_at_reference_height_m_s", "wind_reference_height_m",
                "stability_class", "wind_x_m_s", "wind_y_m_s"):
        assert scene.model_parameters.values[key] == values[key], key
    assert math.isclose(scene.model_parameters.values["source_temperature_k"], source_k, rel_tol=0., abs_tol=1e-8)
    fractions = {c["component_id"]: c["mole_fraction"] for c in scene.model_parameters.values["components"]}
    assert fractions == expected
    page.validate()
    assert "已具备准备计算输入的条件" in page.status.text(), page.report.toPlainText()
    page.go_to_calculation()
    w.trial_tasks.run_selected()
    worker = w.trial_workers[-1]
    task = worker.task
    limit = time.monotonic() + 240
    while worker.isRunning():
        assert time.monotonic() < limit, "worker timeout"
        app.processEvents()
        time.sleep(.05)
    app.processEvents()
    runs = w.trial_runs()
    request, state = runs.read(task)
    assert state["status"] == "succeeded", state
    if getattr(sys, "frozen", False):
        solver = Path(sys._MEIPASS) / "solvers" / "degadis"
        assert Path(request["options"]["executable_directory"]) == solver
        assert all(Path(request["options"][k]).parent == solver for k in ("er1_path", "er2_path"))
    folder = runs.root / task
    native = parse_native_input((folder / "dgdiag1.inp").read_bytes())
    assert native["source_rows"][0][4] == source_k
    title = draw_result(w, task, app)
    field = folder / "degadis_field.json"
    digest = hashlib.sha256(field.read_bytes()).hexdigest()
    return scene, task, title, digest, field


def main(project, output):
    import numpy as np
    from .concentration_hover import ConcentrationQuery
    output = Path(output).resolve()
    output.mkdir(exist_ok=False, parents=True)
    os.environ["WELLSTATIONRISK_SETTINGS_DIR"] = str(output / "preferences")
    try:
        app = QApplication.instance() or QApplication([])
        from .project_locations import write_import_root
        write_import_root(output)
        package = export_project(project, output / "import.wsrproject")
        copy = import_project(package, output / "验收副本")
        w = TrialMainWindow()
        assert w.open_project(str(copy))
        w.resize(1500, 950)
        w.show()
        app.processEvents()
        w.navigate(2)
        gaussian = open_scene(w.scenarios, STEADY)
        original = open_scene(w.scenarios, DEGADIS)
        values = original.model_parameters.values
        w.scenarios.edit_current()
        w.scenarios.name.setText(original.scenario_name + " 连续覆盖验收")
        if os.environ.get('HEAVY_PROBE_TEMPERATURE_K'):
            source_k = float(os.environ['HEAVY_PROBE_TEMPERATURE_K'])
            w.scenarios.editors['source_temperature_k'][0].setText(f'{source_k-273.15:g}')
        w.scenarios.save()
        scene = w.scenarios.doc.scenario
        w.scenarios.validate()
        w.scenarios.go_to_calculation()
        w.trial_tasks.run_selected()
        worker = w.trial_workers[-1]
        deadline = time.monotonic() + 600
        while worker.isRunning():
            assert time.monotonic() < deadline
            app.processEvents()
            time.sleep(.1)
        app.processEvents()
        task = worker.task
        request, state = w.trial_runs().read(task)
        assert state["status"] == "succeeded", state
        native = parse_native_input((w.trial_runs().root / task / 'dgdiag1.inp').read_bytes())
        assert native['source_rows'][0][4] == scene.model_parameters.values['source_temperature_k']
        w.trial_tasks.view_result()
        title = draw_result(w, task, app)
        page = w.results_framework.overview
        page.layer_controls["contours"].setChecked(True)
        page.redraw()
        page.canvas.draw()
        assert page.result_contours
        page.fig.savefig(output / "contours.png")
        direction = np.array([values["wind_x_m_s"], values["wind_y_m_s"]],float)
        direction /= np.linalg.norm(direction)
        source = np.array([values["source_x_m"], values["source_y_m"]])
        queries = {}
        for distance in (330., 348., 370., 500.):
            x,y = source + distance * direction
            text = page.concentration_query.text(float(x),float(y))
            assert "vol%" in text and "kg/m³" in text, text
            queries[str(distance)] = text
        # Exercise the same motion/click path as a desktop retained reading.
        from matplotlib.backend_bases import MouseEvent
        from PySide6.QtTest import QTest
        x,y = source + 370. * direction
        u,v = page.context.frame.local_to_display(float(x),float(y))
        px,py = page.ax.transData.transform((u,v))
        event = MouseEvent('motion_notify_event',page.canvas,px,py)
        page.canvas.callbacks.process('motion_notify_event',event)
        QTest.mouseClick(page.canvas,Qt.MouseButton.LeftButton,pos=page.map_hover.pending[4])
        assert page.map_hover.records
        assert 'vol%' in page.map_hover.records[-1][2] and 'kg/m³' in page.map_hover.records[-1][2]
        page.map_hover.clear()
        field = w.trial_runs().root / task / "degadis_field.json"
        f = json.loads(field.read_text("utf8"))
        assert "beyond_last_station" not in np.asarray(f["status"]).ravel()
        mass = np.asarray(f["total_mass_concentration_kg_m3"],float)
        volume = np.asarray(f["total_volume_concentration_vol_percent"],float)
        assert np.array_equal(np.isfinite(mass), np.isfinite(volume))
        assert np.isnan(mass).any()
        digest = hashlib.sha256(field.read_bytes()).hexdigest()
        assert w.save_project()
        assert w.close()
        w = TrialMainWindow()
        assert w.open_project(str(copy))
        w.resize(1500,950)
        w.show()
        assert draw_result(w, task, app) == title
        assert hashlib.sha256(field.read_bytes()).hexdigest() == digest
        for distance, text in queries.items():
            x,y = source + float(distance)*direction
            assert w.results_framework.overview.concentration_query.text(float(x),float(y)) == text
        w.navigate(2)
        assert open_scene(w.scenarios, STEADY, gaussian.scenario_id).to_json() == gaussian.to_json()
        w.navigate(6)
        page=w.results_framework.overview
        gaussian_index=next(i for i in range(1,page.sources.count())
            if w.trial_runs().request(page.sources.itemData(i,Qt.ItemDataRole.UserRole+2))["model"] == STEADY)
        page.sources.setCurrentIndex(gaussian_index)
        page.layer_controls["gas_mass"].setChecked(False)
        page.layer_controls["gas"].setChecked(True)
        page.redraw();page.canvas.draw()
        assert page.result_artists["gas"].get_visible()
        page.fig.savefig(output / "gaussian.png")
        assert w.close()
        report=dict(project=str(project), frozen=bool(getattr(sys,"frozen",False)),
                    executable=sys.executable, task=task, reopened=True, gaussian_opened=True,
                    coverage=f["coverage_attempts"], queries=queries, field_sha256=digest)
        (output/"verified.json").write_text(json.dumps(report,ensure_ascii=False),encoding="utf8")
        return 0
    except Exception:
        (output/"error.txt").write_text(traceback.format_exc(),encoding="utf8")
        return 1
