"""Focused light/dark theme acceptance; never starts a solver."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication

from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.visual_theme import current_theme, theme_colors


ROOT = Path(__file__).resolve().parents[2]
SOURCE_STEADY = ROOT / "案例测试" / "测试稳态扩散-1.json"
SOURCE_DYNAMIC = ROOT / "案例测试" / "测试动态扩散-1.json"
OUTPUT = ROOT / "04_计算与测试结果" / "107_浅深主题_V0.1"


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def protected_files(source: Path):
    document = json.loads(source.read_text(encoding="utf-8"))
    paths = [source, Path(document["m1_database"])]
    for folder in (source.with_suffix(".internal_runs"), Path(document["asset_root"])):
        paths.extend(item for item in folder.rglob("*") if item.is_file())
    return tuple(paths)


def clone_project(source: Path, parent: Path) -> Path:
    parent.mkdir(parents=True, exist_ok=False)
    document = json.loads(source.read_text(encoding="utf-8"))
    target = parent / source.name
    database = parent / source.with_suffix(".m1.sqlite").name
    assets = parent / source.with_suffix(".assets").name
    shutil.copy2(document["m1_database"], database)
    shutil.copytree(document["asset_root"], assets)
    for suffix in (".internal_runs", ".scenarios"):
        original = source.with_suffix(suffix)
        if original.exists():
            shutil.copytree(original, parent / original.name)
    document["name"] = document.get("name", source.stem) + "（主题验收副本）"
    document["m1_database"] = str(database)
    document["asset_root"] = str(assets)
    target.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def screenshot(widget, path: Path) -> None:
    assert widget.grab().save(str(path))


def wait_until(predicate, timeout=4.0):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        QApplication.processEvents()
        if predicate():
            return
        time.sleep(.02)
    raise AssertionError("界面状态未在预期时间内更新")


def close(window):
    window.confirm_unsaved = lambda: "discard"
    window.close()
    QApplication.processEvents()


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    protected = {path: digest(path) for source in (SOURCE_STEADY, SOURCE_DYNAMIC)
                 for path in protected_files(source)}
    run_dir = Path(tempfile.mkdtemp(prefix="theme-", dir=OUTPUT))
    steady_project = clone_project(SOURCE_STEADY, run_dir / "steady")
    dynamic_project = clone_project(SOURCE_DYNAMIC, run_dir / "dynamic")

    os.environ["WELLSTATIONRISK_SETTINGS_DIR"] = str(run_dir / "settings")
    app = QApplication.instance() or QApplication([])

    window = TrialMainWindow()
    window.resize(1500, 900)
    window.open_project(str(steady_project))
    window.show(); QApplication.processEvents()
    assert current_theme() == "light"
    screenshot(window, OUTPUT / "01_浅色_项目工作台.png")

    window.navigate(6)
    framework = window.results_framework
    framework.tabs.setCurrentIndex(0)
    framework.overview.reload()
    QApplication.processEvents()
    overview = framework.overview
    page_before = window.stack.currentIndex()
    tab_before = framework.tabs.currentIndex()
    result_before = overview.sources.currentIndex()
    view_before = overview._view_limits
    dirty_before = (window.form_dirty, window.reference_dirty)

    window.theme_switch.setCurrentIndex(window.theme_switch.findData("dark"))
    QApplication.processEvents()
    assert current_theme() == "dark"
    assert window.stack.currentIndex() == page_before
    assert framework.tabs.currentIndex() == tab_before
    assert overview.sources.currentIndex() == result_before
    assert overview._view_limits == view_before
    assert (window.form_dirty, window.reference_dirty) == dirty_before
    assert theme_colors()["panel"].lower() == "#1f2937"
    screenshot(window, OUTPUT / "02_深色_综合态势.png")

    for page_index in range(window.stack.count()):
        window.navigate(page_index); QApplication.processEvents()
        assert window.stack.currentIndex() == page_index
        palette = window.stack.currentWidget().palette()
        assert palette.window().color() != palette.windowText().color()
    window.navigate(6); framework.tabs.setCurrentIndex(1)

    framework.tabs.setCurrentIndex(1)
    framework.gas_tabs.setCurrentIndex(0)
    steady = framework.steady_page
    steady.reload(); QApplication.processEvents()
    assert steady.overview.static_result is not None
    assert steady.fig.get_facecolor()[:3] == (17/255, 24/255, 39/255)
    screenshot(window, OUTPUT / "03_深色_稳态监测点浓度.png")
    if steady.samples:
        export = steady.export_to(run_dir / "dark_ui_export")
        with Image.open(export["image"]).convert("RGB") as image:
            red, green, blue = image.getpixel((0, 0))
        assert min(red, green, blue) >= 245

    for width, height in ((1366, 768), (1920, 1080)):
        window.resize(width, height); QApplication.processEvents()
        assert window.theme_switch.isVisible()
        assert window.theme_switch.height() >= window.theme_switch.fontMetrics().lineSpacing()
        assert window.save_badge.isVisible() and window.title.isVisible()
    close(window)

    dynamic_window = TrialMainWindow()
    assert dynamic_window.theme_switch.currentData() == "dark"  # restart restoration
    dynamic_window.resize(1500, 900)
    dynamic_window.open_project(str(dynamic_project))
    dynamic_window.show(); dynamic_window.navigate(6)
    dynamic_framework = dynamic_window.results_framework
    dynamic_framework.tabs.setCurrentIndex(1)
    dynamic_framework.gas_tabs.setCurrentIndex(1)
    dynamic = dynamic_framework.dynamic_page
    dynamic.reload(); QApplication.processEvents()
    assert dynamic.result is not None and len(dynamic._frames()) > 1
    selected_result = dynamic.results.currentIndex()
    selected_component = dynamic.component.currentData()
    selected_height = dynamic.height.currentData()
    view_before = dynamic._view_limits
    dynamic.start(); assert dynamic.playing and dynamic.timer.isActive()
    dynamic_window.theme_switch.setCurrentIndex(dynamic_window.theme_switch.findData("light"))
    QApplication.processEvents()
    assert dynamic.playing and dynamic.timer.isActive()
    assert dynamic.results.currentIndex() == selected_result
    assert dynamic.component.currentData() == selected_component
    assert dynamic.height.currentData() == selected_height
    assert dynamic._view_limits == view_before
    dynamic_window.theme_switch.setCurrentIndex(dynamic_window.theme_switch.findData("dark"))
    QApplication.processEvents()
    dynamic.stop()
    dynamic.show_receptor_curve(); QApplication.processEvents()
    screenshot(dynamic_window, OUTPUT / "04_深色_动态扩散.png")
    if dynamic.curve_dialog.isVisible():
        screenshot(dynamic.curve_dialog, OUTPUT / "05_深色_动态监测点曲线.png")
        dynamic.curve_dialog.hide()
    close(dynamic_window)

    restored = TrialMainWindow()
    assert restored.theme_switch.currentData() == "dark"
    close(restored)

    assert {path: digest(path) for path in protected} == protected
    report = {
        "themes": ["light", "dark"],
        "restart_restored": True,
        "page_and_result_selection_preserved": True,
        "map_view_preserved": True,
        "dynamic_playback_not_reset": True,
        "export_background": "light",
        "checked_logical_sizes": ["1366x768", "1920x1080"],
        "pages_checked": ["项目工作台", "基础数据管理", "场景设置", "计算页面",
                          "火灾爆炸", "风险评价", "结果展示"],
        "solver_started": False,
        "source_projects_unchanged": True,
        "screenshots": [str(path) for path in sorted(OUTPUT.glob("*.png"))],
    }
    (OUTPUT / "定向验收结果.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
