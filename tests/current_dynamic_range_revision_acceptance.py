"""Focused acceptance for the active dynamic trial project; never runs a solver."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import tempfile

from PySide6.QtWidgets import QApplication

from leak_risk_desktop.scenario_page import ScenarioFieldError
from leak_risk_desktop.trial_window import TrialMainWindow


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "案例测试" / "测试动态扩散-1.json"
OUT = ROOT / "04_计算与测试结果" / "105_动态场景范围与版本修复_V0.1"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def protected_paths() -> tuple[Path, ...]:
    workspace = json.loads(SOURCE.read_text(encoding="utf-8"))
    paths = [SOURCE, Path(workspace["m1_database"])]
    for collection in ("scenario_refs", "result_refs"):
        for ref in workspace.get(collection, []):
            path = Path(ref["path"])
            if path.is_file():
                paths.append(path)
    return tuple(dict.fromkeys(paths))


def clone_workspace(run_dir: Path) -> Path:
    """Build a self-contained clone with no writable reference to source files."""
    workspace = json.loads(SOURCE.read_text(encoding="utf-8"))
    database_copy = run_dir / "module1.sqlite"
    shutil.copy2(Path(workspace["m1_database"]), database_copy)
    workspace["m1_database"] = str(database_copy)
    if workspace.get("asset_root"):
        asset_copy = run_dir / "assets"
        shutil.copytree(Path(workspace["asset_root"]), asset_copy)
        workspace["asset_root"] = str(asset_copy)

    scenario_dir = run_dir / "scenario_history"
    scenario_dir.mkdir()
    cloned_refs = []
    for ref in workspace.get("scenario_refs", []):
        item = json.loads(Path(ref["path"]).read_text(encoding="utf-8"))
        native_source = Path(item["native"]["path"])
        native_copy = scenario_dir / native_source.name
        shutil.copy2(native_source, native_copy)
        item["native"]["path"] = str(native_copy)
        item["native"]["sha256"] = sha256(native_copy)
        reference_copy = scenario_dir / Path(ref["path"]).name
        reference_copy.write_text(
            json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        cloned = dict(ref)
        cloned["path"] = str(reference_copy)
        cloned["sha256"] = sha256(reference_copy)
        cloned_refs.append(cloned)
    workspace["scenario_refs"] = cloned_refs
    workspace["result_refs"] = []
    workspace_copy = run_dir / SOURCE.name
    workspace_copy.write_text(
        json.dumps(workspace, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return workspace_copy


def close_window(window, app) -> None:
    window.scenarios.confirm_leave = lambda: "discard"
    window.confirm_unsaved = lambda: "discard"
    window.close()
    app.processEvents()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    before = {path: sha256(path) for path in protected_paths()}
    run_dir = Path(tempfile.mkdtemp(prefix="verification-", dir=OUT))
    workspace_copy = clone_workspace(run_dir)

    app = QApplication.instance() or QApplication([])
    window = TrialMainWindow()
    window.session.open(workspace_copy)
    window.reset_context()
    window.navigate(2)
    page = window.scenarios
    page.reload_history()
    assert page.history.count() == 1, "场景页应只列出该场景的最新可编辑修订"
    page.history.setCurrentRow(0)
    page.open_selected()
    original = page.doc.scenario
    assert original.scenario_version == 9
    assert original.model_parameters.values["grid_dx_m"] == 10
    assert original.model_parameters.values["grid_dy_m"] == 10

    page.edit_current()
    assert page.range_mode.currentData() == "map"
    assert all(not editor.isEnabled() for editor in page.range_edits.values())
    page.range_mode.setCurrentIndex(page.range_mode.findData("custom"))
    app.processEvents()
    assert all(editor.isEnabled() for editor in page.range_edits.values())
    expected = {
        "domain_x_min_m": 100.0,
        "domain_x_max_m": 2300.0,
        "domain_y_min_m": 50.0,
        "domain_y_max_m": 1200.0,
        "grid_dx_m": 20.0,
        "grid_dy_m": 10.0,
    }
    for key in ("domain_x_min_m", "domain_x_max_m", "domain_y_min_m", "domain_y_max_m"):
        page.range_edits[key].setText(f"{expected[key]:g}")
    page.editors["grid_dx_m"][0].setText("20")
    page.editors["grid_dy_m"][0].setText("10")
    page.mark()
    page.save()
    saved = page.doc.scenario
    assert saved.scenario_version == original.scenario_version + 1
    for key, value in expected.items():
        assert float(saved.model_parameters.values[key]) == value
    assert page.history.count() == 1

    calculation_tab = next(
        i for i in range(page.tabs.count()) if page.tabs.tabText(i) == "计算设置"
    )
    page.tabs.setCurrentIndex(calculation_tab)
    window.show()
    app.processEvents()
    screenshot = OUT / "01_动态场景自定义计算范围.png"
    assert window.grab().save(str(screenshot))

    # Add a second isolated scene and switch away/back to prove values do not
    # leak between scene identities.  This exists only in the verification copy.
    second = page.api.copy(page.doc)
    second_values = dict(second.scenario.model_parameters.values)
    second_values["domain_x_min_m"] = 0.0
    second = page.api.edit(second, parameters=second_values, name="切换隔离检查")
    page.api.persist(second)
    page.reload_history()
    assert page.history.count() == 2

    def select_scenario(scenario_id: str) -> None:
        for row in range(page.history.count()):
            ref = page.history.item(row).data(0x0100)
            if page.api.load(ref).document.scenario.scenario_id == scenario_id:
                page.history.setCurrentRow(row)
                page.open_selected()
                return
        raise AssertionError("未找到验证场景")

    select_scenario(second.scenario.scenario_id)
    assert float(page.doc.scenario.model_parameters.values["domain_x_min_m"]) == 0.0
    select_scenario(saved.scenario_id)
    assert float(page.doc.scenario.model_parameters.values["domain_x_min_m"]) == 100.0
    close_window(window, app)

    reopened = TrialMainWindow()
    reopened.session.open(workspace_copy)
    reopened.reset_context()
    reopened.navigate(2)
    page = reopened.scenarios
    page.reload_history()
    assert page.history.count() == 2
    select_scenario(saved.scenario_id)
    reopened_values = page.doc.scenario.model_parameters.values
    for key, value in expected.items():
        assert float(reopened_values[key]) == value
    assert page.doc.scenario.scenario_version == saved.scenario_version

    # Simulate the existing UI warning confirmations before preparing input.
    check = page.api.validate(page.doc)
    for warning in check.report["warnings"]:
        if warning["requires_confirmation"]:
            page.doc = page.api.confirm(page.doc, warning["code"], True)
    if page.doc.scenario.scenario_version != saved.scenario_version:
        page.api.persist(page.doc)
        page.saved_docs[page.doc.scenario.scenario_id] = page.doc
    snapshot_ref = page.api.persist(page.doc, snapshot=True)
    snapshot = page.api.load(snapshot_ref)
    native = json.loads(Path(snapshot.native.path).read_text(encoding="utf-8"))
    for key, value in expected.items():
        assert float(native[key]) == value
    assert native["scenario_version"] == page.doc.scenario.scenario_version

    page.edit_current()
    page.range_edits["domain_x_min_m"].setText("500")
    page.range_edits["domain_x_max_m"].setText("400")
    try:
        page.collect()
    except ScenarioFieldError as exc:
        assert exc.field == "domain_x_max_m"
        assert "X上界必须大于X下界" in exc.message
    else:
        raise AssertionError("非法X范围必须被中文校验阻止")
    close_window(reopened, app)

    after = {path: sha256(path) for path in before}
    assert after == before, "当前项目、历史结果或模块1资料被修改"
    report = {
        "source_project": str(SOURCE),
        "verification_copy": str(workspace_copy),
        "source_version": original.scenario_version,
        "saved_version": saved.scenario_version,
        "snapshot_version": native["scenario_version"],
        "saved_values": expected,
        "latest_scene_rows": 1,
        "scene_switch_rows_in_copy": 2,
        "scene_switch_isolated": True,
        "illegal_range_message": "X上界必须大于X下界",
        "solver_started": False,
        "protected_hashes_unchanged": True,
        "screenshot": str(screenshot),
    }
    (OUT / "定向验收结果.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
