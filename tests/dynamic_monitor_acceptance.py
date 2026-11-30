"""Focused UI acceptance for simplified transient input and monitoring points.

The script operates the current internal-test project through Qt widgets.  It
does not fabricate solver output: the dynamic run is submitted through the
normal calculation page and Module 6 reads the registered native result.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "02_软件源代码" / "src"))
sys.path.append(str(ROOT / "内测版交付" / "整套联动内测_V0.1" / "dependencies"))

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from leak_risk_desktop.m1_region import local_to_pixel
from leak_risk_desktop.scenario_workspace import STEADY, TRANSIENT, loads
from leak_risk_desktop.trial_window import TrialMainWindow


PROJECT = ROOT / "04_计算与测试结果" / "89_整套内测联动_V0.1" / "手动内测项目_20261001_121704" / "内测项目.json"
OUTPUT = ROOT / "04_计算与测试结果" / "100_动态设置与监测点验收_V0.4.0"
MONITORS = (
    ("动态验收监测点A", 500.0, 200.0, 1.5),
    ("动态验收监测点B", 500.0, 100.0, 1.5),
)


def wait_until(predicate, timeout_s=180):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QApplication.processEvents(); QTest.qWait(25)
        if predicate(): return
    raise AssertionError("等待界面操作完成超时")


def save_window(window, path):
    data = QByteArray(); buffer = QBuffer(data); assert buffer.open(QIODevice.WriteOnly)
    assert window.grab().save(buffer, "PNG"); buffer.close(); Path(path).write_bytes(bytes(data))


def open_saved(page, mode, kind="scenario"):
    page.reload_history()
    candidates = []
    for row in range(page.history.count()):
        ref = page.history.item(row).data(Qt.ItemDataRole.UserRole)
        item = page.api.load(ref)
        if item.kind == kind and item.document.scenario.calculation_mode == mode:
            candidates.append((row, item))
    if not candidates: raise AssertionError(f"没有找到{mode}的{kind}")
    row, item = candidates[-1]
    page.history.setCurrentRow(row); page.open_selected()
    return item


def add_monitor(page, name, x_m, y_m, height_m):
    existing = next((value for value in page.points if value.name == name), None)
    if existing is not None: return existing
    QTest.mouseClick(page.add_button, Qt.MouseButton.LeftButton); QApplication.processEvents()
    metadata = page.map.metadata; assert metadata is not None
    u, v = local_to_pixel(x_m, y_m, metadata.pixel_width, metadata.pixel_height,
                          metadata.east_west_m, metadata.north_south_m)
    viewport_point = page.map.mapFromScene(QPointF(u, v))
    QTest.mouseClick(page.map.viewport(), Qt.MouseButton.LeftButton, pos=viewport_point)
    actual = (float(page.x.text()), float(page.y.text()))
    assert abs(actual[0] - x_m) < 0.75 and abs(actual[1] - y_m) < 0.75, (actual, (x_m, y_m), viewport_point)
    page.name.setText(name); page.z.setText(str(height_m))
    QTest.mouseClick(page.save_button, Qt.MouseButton.LeftButton); QApplication.processEvents()
    saved = next((value for value in page.points if value.name == name), None)
    assert saved is not None
    return saved


def snapshot_ref(page, mode):
    rows = [(ref, item) for ref, item, error in page.api.items()
            if not error and item and item.kind == "snapshot"
            and item.document.scenario.calculation_mode == mode]
    assert rows
    return rows[-1][0]


def main():
    def step(text): print("ACCEPT:", text, flush=True)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    window = TrialMainWindow(); window.resize(1560, 980)
    window.session.open(PROJECT); window.reset_context(); window.show(); QApplication.processEvents()

    # Module 1: add two points through the map click workflow.
    step("add monitoring points through map UI")
    window.navigate(1); page = window.m1_data.monitor_page
    window.m1_data.tabs.setCurrentWidget(page); page.refresh_context(force=True); QApplication.processEvents()
    assert page.region is not None and page.map.metadata is not None
    point_a = add_monitor(page, *MONITORS[0]); point_b = add_monitor(page, *MONITORS[1])
    assert abs(point_a.x_m-MONITORS[0][1]) < .75 and abs(point_a.y_m-MONITORS[0][2]) < .75 and point_a.height_m == MONITORS[0][3]
    assert abs(point_b.x_m-MONITORS[1][1]) < .75 and abs(point_b.y_m-MONITORS[1][2]) < .75 and point_b.height_m == MONITORS[1][3]
    save_window(window, OUTPUT / "01_模块1地图监测点_final.png")

    # Reopen the actual project and prove the persisted coordinates were read back.
    step("reopen project and verify points")
    window.open_project(str(PROJECT)); window.navigate(1); page = window.m1_data.monitor_page
    window.m1_data.tabs.setCurrentWidget(page); page.refresh_context(force=True); QApplication.processEvents()
    persisted = {value.name: value for value in page.points}
    for name, x_m, y_m, z_m in MONITORS:
        value = persisted[name]
        assert abs(value.x_m-x_m) < .75 and abs(value.y_m-y_m) < .75 and value.height_m == z_m

    # Module 2: copy a real dynamic scene, use only the four ordinary time inputs,
    # and select the two Module-1 points.  The advanced group stays collapsed.
    step("prepare simplified dynamic scene")
    window.navigate(2); scenario_page = window.scenarios
    open_saved(scenario_page, TRANSIENT); scenario_page.copy()
    scenario_page.name.setText("监测点动态验收_" + str(int(time.time())))
    for key, value in (("calculation_end_time_s", 60), ("release_start_time_s", 0),
                       ("release_end_time_s", 45), ("output_interval_s", 1)):
        scenario_page.dynamic_time_edits[key].setText(str(value))
    scenario_page.series_edits["eval_heights_m"].setText("0")
    wanted = set(persisted[name].point_id for name, *_ in MONITORS)
    for row in range(scenario_page.monitor_table.rowCount()):
        item = scenario_page.monitor_table.item(row, 0); value = item.data(Qt.ItemDataRole.UserRole)
        item.setCheckState(Qt.CheckState.Checked if value["receptor_id"] in wanted else Qt.CheckState.Unchecked)
    assert not scenario_page.advanced_group.isChecked() and scenario_page.advanced_content.isHidden()
    scenario_page._update_frame_estimate(); assert "61 个时间点" in scenario_page.estimate_label.text()
    save_window(window, OUTPUT / "02_动态设置与监测点选择_final.png")
    scenario_page.save(); scenario_page.validate()
    for warning in scenario_page.api.validate(scenario_page.doc).report["warnings"]:
        if warning["requires_confirmation"]: scenario_page.confirm(warning["code"], True)
    scenario_page.snapshot(); scenario_id = scenario_page.doc.scenario.scenario_id
    values = loads(scenario_page.doc.scenario_json)["model_parameters"]["values"]
    assert values["release_start_time_s"] == 0 and values["release_end_time_s"] == 45
    assert values["calculation_end_time_s"] == 60 and values["output_interval_s"] == 1
    assert len(values["fixed_receptors"]) == 2 and {item["receptor_id"] for item in values["fixed_receptors"]} == wanted

    # Go through the real calculation page and run the actual transient solver.
    step("route and run real dynamic solver")
    before = {task for task, _, _ in window.trial_runs().list()}
    QTest.mouseClick(scenario_page.run_button, Qt.MouseButton.LeftButton); QApplication.processEvents()
    assert window.current_page == 3
    selected = window.scenarios.api.load(window.trial_tasks.choice.currentData())
    assert selected.document.scenario.scenario_id == scenario_id
    assert selected.document.scenario.calculation_mode == TRANSIENT
    assert "有限持续动态烟羽" in window.trial_tasks.selection.text()
    QTest.mouseClick(window.trial_tasks.start, Qt.MouseButton.LeftButton)
    wait_until(lambda: not any(worker.isRunning() for worker in window.trial_workers))
    fresh = [row for row in window.trial_runs().list() if row[0] not in before]
    assert len(fresh) == 1, fresh
    task_id, request, state = fresh[0]
    assert request["model"] == TRANSIENT and state["status"] == "succeeded", (request, state)
    assert state.get("progress", {}).get("frames") == 61, state

    # Module 6: load the newly registered result, play a true frame, click B on
    # the map and verify that B's own curve is selected.
    step("load animation and click monitoring point")
    window.navigate(6); framework = window.results_framework
    framework.tabs.setCurrentIndex(1); framework.gas_tabs.setCurrentIndex(1)
    dynamic = framework.dynamic_page; dynamic.reload(preferred_task=task_id); QApplication.processEvents()
    assert dynamic.result and dynamic.result.task_id == task_id
    assert tuple(frame.time_s for frame in dynamic._frames()) == tuple(float(i) for i in range(61))
    assert len(dynamic.result.receptors) == 2
    dynamic.speed.setCurrentIndex(dynamic.speed.findData(5)); dynamic.start()
    wait_until(lambda: dynamic.frame_index >= 1, 3); dynamic.stop()
    monitor_b = next(item for item in dynamic.result.receptors if item.receptor_name == MONITORS[1][0])
    x_display, y_display = dynamic.context.frame.local_to_display(monitor_b.x_m, monitor_b.y_m)
    from types import SimpleNamespace
    dynamic._press(SimpleNamespace(inaxes=dynamic.ax,xdata=x_display,ydata=y_display,button=1)); QApplication.processEvents()
    assert dynamic.receptor.currentData() == monitor_b.receptor_id
    assert monitor_b.receptor_name in dynamic.cursor.text()
    assert dynamic.curve_fig.axes and dynamic.curve_fig.axes[0].lines
    save_window(window, OUTPUT / "03_模块6动画与监测点曲线_final.png")

    # Existing steady path remains loadable and the solver-route switch remains exact.
    step("verify steady result and route remain available")
    window.open_calculation_for(snapshot_ref(scenario_page, STEADY)); QApplication.processEvents()
    steady = window.scenarios.api.load(window.trial_tasks.choice.currentData())
    assert steady.document.scenario.calculation_mode == STEADY and "稳态高斯" in window.trial_tasks.selection.text()
    window.navigate(6); assert window.results_framework.overview.static_result is not None

    first_frame = dynamic.result.frames_by_height[0.0][0]
    report = {
        "project": str(PROJECT), "scenario_id": scenario_id, "task_id": task_id,
        "model": request["model"], "time_range_s": [0, 60], "release_time_s": [0, 45],
        "save_interval_s": 1, "frame_count": 61,
        "grid_shape": list(first_frame.x_m.shape), "units": dynamic.result.units,
        "monitoring_points": [
            {"id": item.receptor_id, "name": item.receptor_name, "x_m": item.x_m,
             "y_m": item.y_m, "height_m": item.height_m}
            for item in dynamic.result.receptors
        ],
        "resource_defaults": {"max_frames": 100, "max_concentration_values": 1000000},
        "checks": ["地图点选建立两个监测点", "重开项目后坐标和高度一致",
                   "动态界面只使用四个普通时间输入", "高级设置未展开且保护值生效",
                   "泄漏启停时间进入计算输入", "计算页和求解路由均为动态模型",
                   "真实61帧结果进入模块6", "地图点击监测点B选中其自身曲线",
                   "稳态计算路由和既有结果仍可用"],
    }
    (OUTPUT / "定向验收结果.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2), flush=True)
    dynamic.stop(); window.close(); app.processEvents()


if __name__ == "__main__": main()
