"""Focused display/input acceptance for the compact risk page layout."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication, QLineEdit, QScrollArea

from leak_risk_desktop.trial_window import TrialMainWindow


def capture(window: TrialMainWindow, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    QApplication.processEvents()
    assert window.grab().save(str(path), "PNG")


def main() -> None:
    output = Path(os.environ.get("RISK_LAYOUT_OUTPUT", "risk_layout"))
    app = QApplication.instance() or QApplication([])
    window = TrialMainWindow()
    window.resize(1600, 900)
    window.show()
    window.navigate(5)
    QApplication.processEvents()
    page = window.risk_page
    page.fields["frequency"].setText("1.23456789e-12")
    page.fields["probability"].setText("0.125")
    page.fields["residual"].setText("0.875")
    page.fields["basis"].setText("企业事故统计资料与本次事故分支分析依据")
    QApplication.processEvents()
    page._reflow_compact_fields()

    assert page.compact_column_count == 3
    assert all(edit.width() == 150 for key, edit in page.fields.items() if key != "basis")
    frequency: QLineEdit = page.fields["frequency"]
    assert QFontMetrics(frequency.font()).horizontalAdvance(frequency.text()) + 18 < frequency.width()
    assert page.fields["basis"].width() > 500
    assert frequency.text() == "1.23456789e-12"
    capture(window, output / "风险评价_宽窗口.png")

    window.resize(1366, 768)
    QApplication.processEvents()
    page._reflow_compact_fields()
    assert page.compact_column_count == 2
    assert frequency.text() == "1.23456789e-12"
    capture(window, output / "风险评价_常用窗口.png")

    window.resize(900, 680)
    QApplication.processEvents()
    page._reflow_compact_fields()
    assert page.compact_column_count == 1
    scroll = window.stack.widget(5)
    assert isinstance(scroll, QScrollArea)
    assert scroll.horizontalScrollBar().maximum() == 0
    assert frequency.text() == "1.23456789e-12"
    capture(window, output / "风险评价_窄窗口.png")

    print({
        "wide_columns": 3,
        "normal_columns": 2,
        "narrow_columns": page.compact_column_count,
        "numeric_width": frequency.width(),
        "basis_width_narrow": page.fields["basis"].width(),
        "horizontal_scroll": scroll.horizontalScrollBar().maximum(),
        "input_value": frequency.text(),
    })
    window.close()


if __name__ == "__main__":
    main()
