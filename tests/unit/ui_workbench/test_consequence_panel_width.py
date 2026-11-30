"""Long immutable provenance must not move the controls off their viewport."""
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from leak_risk_desktop.m6_vce import VcePage
from leak_risk_desktop.m6_fireball import FireballPage
from leak_risk_desktop.m6_jet_fire import JetFirePage
from leak_risk_desktop.visual_theme import apply_application_theme


@pytest.mark.parametrize('page_type', [VcePage, FireballPage, JetFirePage])
@pytest.mark.parametrize('width', [840, 1250])
def test_full_fingerprint_wraps_without_hidden_horizontal_scroll(page_type, width):
    app = QApplication.instance() or QApplication([])
    app.setFont(QFont('Microsoft YaHei', 10))
    page = page_type(SimpleNamespace())
    apply_application_theme('dark')
    text = ('本次计算采用的天然气组成：CH4=99.69 mol%；H2S=0.31 mol%。\n'
            '组分指纹：049e5457386afd2d461fbca94f9af974f777421dd6830075c259ae8d952a15d3')
    page.detail.setText(text)
    page.resize(width, 750)
    page.show()
    scroll = page._controls_scroll
    try:
        for advanced in (False, True, False):
            page.advanced_toggle.setChecked(advanced)
            for _ in range(4): app.processEvents()
            # Focus acquisition is the trigger; horizontal scrollbars are hidden.
            scroll.ensureWidgetVisible(page.generate)
            page.generate.setEnabled(True)
            page.generate.setFocus()
            for stage, percent in [('正在准备生成', 1), ('正在回读核验场数据', 86), ('生成完成', 100)]:
                page.set_generation_progress(stage, percent)
                for _ in range(3): app.processEvents()
                assert scroll.horizontalScrollBar().maximum() == 0
                assert scroll.horizontalScrollBar().value() == 0
                assert scroll.widget().x() == 0
                assert scroll.widget().width() == scroll.viewport().width()
                assert page.generate.x() >= 0
                assert page.generate.geometry().right() < scroll.widget().width()
            scroll.ensureWidgetVisible(page.detail)
            for _ in range(3): app.processEvents()
            assert page.detail.text() == text  # No truncation or inserted data characters.
            assert page.detail.height() >= page.detail.heightForWidth(page.detail.width())
        page.hide(); page.show(); app.processEvents()
        assert scroll.horizontalScrollBar().value() == 0
    finally:
        page.close(); page.deleteLater(); app.processEvents()
