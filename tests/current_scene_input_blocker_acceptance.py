"""Focused acceptance for the current user's blocked transient scene.

The original workspace and its Module-1/scenario files are read only.  All new
scenario revisions, immutable snapshots and solver outputs are written beside
the validation-copy workspace prepared by the caller.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "02_软件源代码" / "src"))
sys.path.append(str(ROOT / "内测版交付" / "整套联动内测_V0.1" / "dependencies"))

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton

from leak_risk_desktop.scenario_workspace import TRANSIENT, loads, plain
from leak_risk_desktop.trial_window import TrialMainWindow


ORIGINAL = ROOT / "案例测试" / "测试动态扩散-1.json"
OUTPUT = ROOT / "04_计算与测试结果" / "101_当前场景计算输入阻断修复_V0.4.1"
PROJECT = OUTPUT / "测试动态扩散-1_验证副本.json"
SCENARIO_ID = "SCN-4185C5E1E0EE479F800D2359499E39ED"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def protected_files() -> tuple[Path, ...]:
    workspace = json.loads(ORIGINAL.read_text(encoding="utf-8"))
    paths = [ORIGINAL, Path(workspace["m1_database"])]
    for ref in workspace["scenario_refs"]:
        reference = Path(ref["path"])
        paths.append(reference)
        payload = json.loads(reference.read_text(encoding="utf-8"))
        paths.append(Path(payload["native"]["path"]))
    return tuple(paths)


def wait_until(predicate, timeout_s=300):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QApplication.processEvents()
        QTest.qWait(25)
        if predicate():
            return
    raise AssertionError("等待界面操作完成超时")


def save_window(window, path: Path):
    data = QByteArray()
    buffer = QBuffer(data)
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert window.grab().save(buffer, "PNG")
    buffer.close()
    path.write_bytes(bytes(data))


def open_latest_current_scene(page):
    page.reload_history()
    candidates = []
    for row in range(page.history.count()):
        ref = page.history.item(row).data(Qt.ItemDataRole.UserRole)
        item = page.api.load(ref)
        scenario = item.document.scenario
        if item.kind == "scenario" and scenario.scenario_id == SCENARIO_ID:
            candidates.append((scenario.scenario_version, row, item))
    assert candidates, "当前项目中未找到用户所选动态场景"
    _, row, item = max(candidates, key=lambda value: value[0])
    page.history.setCurrentRow(row)
    page.open_selected()
    return item


def click_pending_warning(page, warning):
    message = warning["message"]
    boxes = []
    for index in range(page.warning_box.count()):
        box = page.warning_box.itemAt(index).widget()
        if (isinstance(box, QCheckBox)
                and box.text() == "我已了解并确认此限制"
                and box.isEnabled() and not box.isChecked()
                and message in box.toolTip()):
            boxes.append(box)
    assert len(boxes) == 1, (warning["code"], len(boxes))
    boxes[0].click()
    QApplication.processEvents()
    confirmed = page.api.validate(page.doc).report["confirmed_warning_codes"]
    assert warning["code"] in confirmed, (warning["code"], confirmed, page.status.text())


def main():
    def step(message):
        print("ACCEPT:", message, flush=True)

    OUTPUT.mkdir(parents=True, exist_ok=True)
    assert PROJECT.exists(), "请先建立当前项目验证副本"
    before_hashes = {str(path): digest(path) for path in protected_files()}

    app = QApplication.instance() or QApplication([])
    window = TrialMainWindow()
    window.resize(1580, 980)
    window.session.open(PROJECT)
    window.reset_context()
    window.show()
    QApplication.processEvents()

    # Open the newest revision from the one and only current user workspace.
    window.navigate(2)
    page = window.scenarios
    saved_item = open_latest_current_scene(page)
    step("opened newest current-scene revision")
    scenario = page.doc.scenario
    assert scenario.scenario_id == SCENARIO_ID
    assert scenario.calculation_mode == TRANSIENT
    old_values = plain(loads(page.doc.scenario_json)["model_parameters"]["values"])
    assert "source_geometry" not in old_values
    historical_check = json.loads(saved_item.validation_json)
    historical_fields = [item["field"] for item in historical_check["report"]["errors"]]
    assert "source_geometry" in historical_fields

    # Runtime validation now supplies only the contract's sole supported point
    # geometry.  The two real engineering confirmations remain blocking.
    check = page.api.validate(page.doc)
    error_fields = [item["field"] for item in check.report["errors"]]
    pending_codes = {
        item["code"] for item in check.report["warnings"]
        if item["requires_confirmation"]
        and item["code"] not in check.report["confirmed_warning_codes"]
    }
    assert "source_geometry" not in error_fields
    assert pending_codes == {
        "light_gas_buoyancy_not_modeled",
        "longitudinal_dispersion_not_modeled",
    }
    assert not check.can_snapshot

    # Exercise the actual "前往计算" button before confirmations.  It must stay
    # on the scene page, preserve values and display concrete actions.
    QTest.mouseClick(page.run_button, Qt.MouseButton.LeftButton)
    QApplication.processEvents()
    step("go-to-calculation showed concrete blockers")
    assert window.current_page == 2
    report_text = page.report.toPlainText()
    assert "需要逐项确认" in report_text
    assert "纵向湍流弥散" in report_text
    assert "轻气或热浮升" in report_text
    action_labels = [button.text() for button in page.issue_panel.findChildren(QPushButton)]
    assert action_labels.count("前往确认") == 2
    window.scenario_scroll.ensureWidgetVisible(page.report)
    save_window(window, OUTPUT / "01_当前场景实际阻断与处理入口.png")

    # Confirm the two actual model limitations through their UI checkboxes.
    # This is performed only in the validation copy and is not a confirmation
    # on behalf of the user in the original project.
    confirmations = 0
    while True:
        current = page.api.validate(page.doc)
        pending = [
            warning for warning in current.report["warnings"]
            if warning["requires_confirmation"]
            and warning["code"] not in current.report["confirmed_warning_codes"]
        ]
        if not pending:
            break
        confirmations += 1
        assert confirmations <= 2, "模型限制确认没有写入当前界面文档"
        step("confirm warning through UI: " + pending[0]["code"])
        click_pending_warning(page, pending[0])

    step("save compatibility-complete current scene")
    page.save_button.click()
    QApplication.processEvents()
    assert not page.dirty
    saved_values = plain(loads(page.doc.scenario_json)["model_parameters"]["values"])
    assert saved_values["source_geometry"] == "point"
    ignored = {"source_geometry", "confirmed_warning_codes", "regime_assessment"}
    old_physical = {key: value for key, value in old_values.items() if key not in ignored}
    new_physical = {key: value for key, value in saved_values.items() if key not in ignored}
    assert old_physical == new_physical
    assert page.api.validate(page.doc).can_snapshot

    # Save -> Go to calculation now automatically creates the exact immutable
    # input snapshot and selects it on the calculation page.
    QTest.mouseClick(page.run_button, Qt.MouseButton.LeftButton)
    QApplication.processEvents()
    step("exact dynamic snapshot selected on calculation page")
    assert window.current_page == 3
    ref = window.trial_tasks.choice.currentData()
    selected = page.api.load(ref)
    assert selected.kind == "snapshot"
    selected_scenario = selected.document.scenario
    assert selected_scenario.scenario_id == SCENARIO_ID
    assert selected_scenario.scenario_version == page.doc.scenario.scenario_version
    assert selected_scenario.calculation_mode == TRANSIENT
    assert "有限持续动态烟羽" in window.trial_tasks.selection.text()
    selected_values = plain(loads(selected.document.scenario_json)["model_parameters"]["values"])
    for key in (
        "calculation_end_time_s", "release_start_time_s",
        "release_end_time_s", "output_interval_s", "source_geometry",
    ):
        assert selected_values[key] == saved_values[key]
    save_window(window, OUTPUT / "02_计算页场景模型与输入一致.png")

    # Run the real transient solver through the calculation-page button.
    before_tasks = {task for task, _, _ in window.trial_runs().list()}
    QTest.mouseClick(window.trial_tasks.start, Qt.MouseButton.LeftButton)
    step("real transient solver started")
    wait_until(lambda: not any(worker.isRunning() for worker in window.trial_workers))
    step("real transient solver finished")
    fresh = [row for row in window.trial_runs().list() if row[0] not in before_tasks]
    assert len(fresh) == 1, fresh
    task_id, request, state = fresh[0]
    assert request["model"] == TRANSIENT
    assert state["status"] == "succeeded", state
    assert state.get("progress", {}).get("frames") == 13, state

    # Read and play the registered real result in Module 6.
    window.navigate(6)
    framework = window.results_framework
    framework.tabs.setCurrentIndex(1)
    framework.gas_tabs.setCurrentIndex(1)
    dynamic = framework.dynamic_page
    dynamic.reload(preferred_task=task_id)
    QApplication.processEvents()
    step("registered result loaded in Module 6")
    assert dynamic.result and dynamic.result.task_id == task_id
    times = tuple(frame.time_s for frame in dynamic._frames())
    assert times == tuple(float(value) for value in range(0, 61, 5)), times
    assert dynamic.result.units == {"h2s": "mg/m³", "gas": "kg/m³"}
    dynamic.speed.setCurrentIndex(dynamic.speed.findData(5))
    QTest.mouseClick(dynamic.play, Qt.MouseButton.LeftButton)
    wait_until(lambda: dynamic.frame_index >= 1, 8)
    QTest.mouseClick(dynamic.pause, Qt.MouseButton.LeftButton)
    held = dynamic.frame_index
    QTest.qWait(500)
    QApplication.processEvents()
    assert dynamic.frame_index == held
    dynamic.timeline.setValue(len(times) // 2)
    QApplication.processEvents()
    assert dynamic.frame_index == len(times) // 2
    save_window(window, OUTPUT / "03_模块6真实动态结果中间帧.png")
    step("play, pause and seek verified")

    # Reopen the copy to prove saved-scene, snapshot and run registration survive.
    window.open_project(str(PROJECT))
    window.navigate(6)
    framework = window.results_framework
    framework.tabs.setCurrentIndex(1)
    framework.gas_tabs.setCurrentIndex(1)
    dynamic = framework.dynamic_page
    dynamic.reload(preferred_task=task_id)
    QApplication.processEvents()
    assert dynamic.result and dynamic.result.task_id == task_id
    assert tuple(frame.time_s for frame in dynamic._frames()) == times
    step("validation copy reopened and result read back")

    after_hashes = {str(path): digest(path) for path in protected_files()}
    assert after_hashes == before_hashes
    first_frame = dynamic.result.frames_by_height[min(dynamic.result.frames_by_height)][0]
    report = {
        "original_workspace": str(ORIGINAL),
        "validation_copy": str(PROJECT),
        "scenario_id": SCENARIO_ID,
        "scenario_name": selected_scenario.scenario_name,
        "original_scenario_version": saved_item.document.scenario.scenario_version,
        "validated_scenario_version": selected_scenario.scenario_version,
        "historical_blocking_fields": historical_fields,
        "runtime_blocking_before_confirmation": sorted(pending_codes),
        "compatibility_default_added": {"source_geometry": "point"},
        "physical_inputs_unchanged": True,
        "task_id": task_id,
        "model": request["model"],
        "time_range_s": [times[0], times[-1]],
        "release_time_s": [selected_values["release_start_time_s"], selected_values["release_end_time_s"]],
        "save_interval_s": selected_values["output_interval_s"],
        "frame_count": len(times),
        "grid_shape": list(first_frame.x_m.shape),
        "units": dynamic.result.units,
        "module6_play_pause_seek_verified": True,
        "original_files_unchanged": True,
        "protected_hashes": before_hashes,
    }
    (OUTPUT / "定向验收结果.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=True, indent=2), flush=True)
    dynamic.stop()
    window.close()
    QApplication.processEvents()


if __name__ == "__main__":
    main()
