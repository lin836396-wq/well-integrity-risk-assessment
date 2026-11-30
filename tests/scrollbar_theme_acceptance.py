"""Focused scrollbar interaction acceptance; never starts a solver.

The test uses the real application widgets and Qt mouse/wheel events.  It
checks both visual themes, both orientations and repeated theme switching.
"""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QScrollBar, QStyle, QStyleOptionSlider, QTableWidgetItem

from leak_risk_desktop.trial_window import TrialMainWindow


ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / "案例测试" / "测试稳态扩散-1.json"
OUTPUT = ROOT / "04_计算与测试结果" / "108_滚动条深色主题修复"


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def slider_rect(bar: QScrollBar):
    option = QStyleOptionSlider()
    bar.initStyleOption(option)
    return bar.style().subControlRect(
        QStyle.ComplexControl.CC_ScrollBar,
        option,
        QStyle.SubControl.SC_ScrollBarSlider,
        bar,
    )


def send_drag(bar: QScrollBar) -> list[int]:
    """Press the handle and send a sequence of held-button move events."""
    bar.setValue(bar.minimum())
    QApplication.processEvents()
    handle = slider_rect(bar)
    start = handle.center()
    horizontal = bar.orientation() == Qt.Orientation.Horizontal
    usable = bar.width() if horizontal else bar.height()
    distance = max(45, usable // 3)
    finish = QPoint(
        min(bar.width() - 2, start.x() + distance) if horizontal else start.x(),
        start.y() if horizontal else min(bar.height() - 2, start.y() + distance),
    )
    QTest.mousePress(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    values = []
    for step in range(1, 7):
        point = QPoint(
            start.x() + (finish.x() - start.x()) * step // 6,
            start.y() + (finish.y() - start.y()) * step // 6,
        )
        local = QPointF(point)
        event = QMouseEvent(
            QMouseEvent.Type.MouseMove,
            local,
            QPointF(bar.mapToGlobal(point)),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(bar, event)
        QApplication.processEvents()
        values.append(bar.value())
    QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, finish)
    QApplication.processEvents()
    assert bar.value() > bar.minimum(), "按住手柄连续拖动后滚动值未变化"
    assert len(set(values)) >= 3, "连续拖动没有产生连续位置变化"
    return values


def send_track_click(bar: QScrollBar) -> int:
    bar.setValue(bar.minimum())
    QApplication.processEvents()
    handle = slider_rect(bar)
    if bar.orientation() == Qt.Orientation.Horizontal:
        point = QPoint(min(bar.width() - 2, handle.right() + 24), handle.center().y())
    else:
        point = QPoint(handle.center().x(), min(bar.height() - 2, handle.bottom() + 24))
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
    QApplication.processEvents()
    assert bar.value() > bar.minimum(), "点击轨道后滚动值未变化"
    return bar.value()


def send_wheel(viewport, bar: QScrollBar, *, pixel: bool = False) -> int:
    bar.setValue(bar.minimum())
    QApplication.processEvents()
    point = viewport.rect().center()
    # Windows precision touchpads reach Qt as high-resolution wheel events;
    # send four small deltas to exercise accumulation without a physical pad.
    repeats = 4 if pixel else 1
    for _ in range(repeats):
        event = QWheelEvent(
            QPointF(point),
            QPointF(viewport.mapToGlobal(point)),
            QPoint(0, -10) if pixel else QPoint(),
            QPoint(0, -30) if pixel else QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.ScrollUpdate,
            False,
        )
        QApplication.sendEvent(viewport, event)
        QApplication.processEvents()
    assert bar.value() > bar.minimum(), ("高分辨率滚动事件" if pixel else "鼠标滚轮事件") + "未生效"
    return bar.value()


def geometry(bar: QScrollBar) -> dict:
    handle = slider_rect(bar)
    horizontal = bar.orientation() == Qt.Orientation.Horizontal
    thickness = bar.height() if horizontal else bar.width()
    handle_length = handle.width() if horizontal else handle.height()
    option = QStyleOptionSlider(); bar.initStyleOption(option)
    hit = bar.style().hitTestComplexControl(
        QStyle.ComplexControl.CC_ScrollBar, option, handle.center(), bar)
    assert 14 <= thickness <= 16, f"滚动条逻辑尺寸异常：{thickness}"
    assert handle_length >= 32, f"滚动手柄长度不足：{handle_length}"
    assert hit == QStyle.SubControl.SC_ScrollBarSlider, "手柄中心没有命中可拖动控件"
    return {
        "orientation": "horizontal" if horizontal else "vertical",
        "thickness": thickness,
        "handle_length": handle_length,
        "range": [bar.minimum(), bar.maximum()],
        "page_step": bar.pageStep(),
    }


def fill_table(table) -> None:
    table.setColumnCount(18)
    table.setRowCount(120)
    table.setHorizontalHeaderLabels([f"列{i + 1}" for i in range(18)])
    for column in range(18):
        table.setColumnWidth(column, 96)
    for row in range(120):
        table.setItem(row, 0, QTableWidgetItem(str(row + 1)))


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    original_hash = digest(PROJECT)
    settings_dir = Path(tempfile.mkdtemp(prefix="scrollbar-theme-", dir=OUTPUT))
    os.environ["WELLSTATIONRISK_SETTINGS_DIR"] = str(settings_dir)
    app = QApplication.instance() or QApplication([])
    window = TrialMainWindow()
    window.resize(1100, 680)
    assert window.open_project(str(PROJECT), readonly=True)
    window.show(); QApplication.processEvents()

    report = {"project": str(PROJECT), "themes": {}, "solver_started": False}
    for theme in ("light", "dark", "light", "dark"):
        index = window.theme_switch.findData(theme)
        window.theme_switch.setCurrentIndex(index)
        QApplication.processEvents()

        # Long form: actual scenario-page outer scroll area.
        window.navigate(2); QApplication.processEvents()
        long_form = window.scenario_scroll
        long_bar = long_form.verticalScrollBar()
        assert long_bar.isVisible() and long_bar.maximum() > 0, "长表单没有形成可滚动区域"

        # Result page: actual Module 6 layer-control scroll area.
        window.navigate(6)
        framework = window.results_framework
        framework.tabs.setCurrentIndex(0)
        framework.overview.reload(); QApplication.processEvents()
        result_area = framework.overview._layer_scroll
        result_bar = result_area.verticalScrollBar()
        assert result_bar.isVisible() and result_bar.maximum() > 0, "结果页图层面板没有形成可滚动区域"

        # Table: actual existing result table, populated only in memory so both
        # vertical and horizontal scrollbars can be interacted with.
        framework.tabs.setCurrentIndex(4)
        framework.select_page(4)
        framework.browser.show(); QApplication.processEvents()
        table = framework.browser.data
        framework.browser.tabs.setCurrentWidget(table)
        table.show()
        fill_table(table); QApplication.processEvents(); QTest.qWait(40); QApplication.processEvents()
        table_v = table.verticalScrollBar(); table_h = table.horizontalScrollBar()
        assert table_v.isVisible() and table_v.maximum() > 0
        assert table_h.isVisible() and table_h.maximum() > 0

        checks = {}
        for name, area, bar in (
            ("长表单纵向", long_form, long_bar),
            ("结果图层纵向", result_area, result_bar),
            ("结果表格纵向", table, table_v),
            ("结果表格横向", table, table_h),
        ):
            checks[name] = geometry(bar)
            checks[name]["drag_values"] = send_drag(bar)
            checks[name]["track_click_value"] = send_track_click(bar)
            if bar.orientation() == Qt.Orientation.Vertical:
                checks[name]["wheel_value"] = send_wheel(area.viewport(), bar)
                checks[name]["high_resolution_scroll_value"] = send_wheel(area.viewport(), bar, pixel=True)
        report["themes"].setdefault(theme, []).append(checks)

        if theme == "dark" and len(report["themes"][theme]) == 1:
            window.navigate(6); framework.tabs.setCurrentIndex(0); QApplication.processEvents()
            scale_tag = "150pct" if window.devicePixelRatioF() > 1.25 else "100pct"
            assert window.grab().save(str(OUTPUT / f"深色主题_结果页滚动条_{scale_tag}.png"))

    assert digest(PROJECT) == original_hash
    report.update({
        "theme_switch_cycles": 4,
        "mouse_drag_events": True,
        "track_click_events": True,
        "wheel_events": True,
        "high_resolution_wheel_events": True,
        "physical_touchpad_verified": False,
        "source_project_unchanged": True,
        "device_pixel_ratio": window.devicePixelRatioF(),
    })
    scale_tag = "150pct" if window.devicePixelRatioF() > 1.25 else "100pct"
    (OUTPUT / f"定向验收结果_{scale_tag}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    window.confirm_unsaved = lambda: "discard"
    window.close(); QApplication.processEvents()
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
