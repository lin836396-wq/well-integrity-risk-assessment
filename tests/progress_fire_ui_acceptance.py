"""Visual acceptance for task progress and responsive Module 4 forms.

This script opens existing projects read-only from a user perspective and never
submits a solver.  It is intentionally separate from the real-run acceptance.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QComboBox, QFormLayout, QLabel, QLineEdit, QVBoxLayout, QWidget
from PySide6.QtGui import QFont, QFontDatabase

from leak_risk_desktop.trial_window import M4_LABELS, TrialMainWindow
from modules.module4_fire_explosion import JetFireInputSnapshot


ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / "案例测试" / "测试稳态扩散-1.json"
BASE_OUTPUT = ROOT / "04_计算与测试结果" / "110_计算进度与模块4紧凑表单_V0.1"
OUTPUT = BASE_OUTPUT / os.environ["WELLSTATIONRISK_ACCEPTANCE_TAG"] if os.environ.get("WELLSTATIONRISK_ACCEPTANCE_TAG") else BASE_OUTPUT


def shot(widget, name):
    path = OUTPUT / name
    assert widget.grab().save(str(path))
    return str(path)


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    os.environ["WELLSTATIONRISK_SETTINGS_DIR"] = str(OUTPUT / "settings")
    app = QApplication.instance() or QApplication([])
    font_id=QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
    families=QFontDatabase.applicationFontFamilies(font_id) if font_id>=0 else []
    app.setFont(QFont(families[0] if families else "Microsoft YaHei",10))
    legacy=QWidget();legacy.setWindowTitle("调整前单列布局复现");legacy.resize(980,900)
    legacy_box=QVBoxLayout(legacy);legacy_box.addWidget(QLabel("火灾爆炸后果 · 调整前单列布局复现"))
    legacy_form=QFormLayout()
    for name,field in JetFireInputSnapshot.model_fields.items():
        if name not in M4_LABELS:continue
        editor=QComboBox() if name=="jet_direction" else QLineEdit()
        if isinstance(editor,QComboBox):editor.addItems(["请选择","垂直","水平"])
        elif field.default is not None and isinstance(field.default,(str,float,int)):editor.setText(str(field.default))
        legacy_form.addRow(M4_LABELS[name],editor)
    legacy_box.addLayout(legacy_form);legacy.show();app.processEvents()
    legacy.grab().save(str(OUTPUT/"01_调整前_单列整行输入_布局复现.png"));legacy.close()

    window = TrialMainWindow()
    window.resize(1600, 920)
    assert window.open_project(str(PROJECT))
    window.show(); app.processEvents()

    records = {"project": str(PROJECT), "screenshots": [], "forms": {}}
    window.navigate(4); app.processEvents()
    page = window.fire_page
    for mode, chinese in (("jet_fire", "喷射火"), ("fireball", "火球"), ("vce", "VCE")):
        page.mode.setCurrentIndex(page.mode.findData(mode)); app.processEvents()
        assert page._form_columns == 2
        records["forms"][mode] = {
            "columns": page._form_columns,
            "fields": list(page.editors),
            "widths": {name: editor.width() for name, editor in page.editors.items()},
            "groups": {key: list(value) for key, value in page.group_fields.items() if value},
        }
        records["screenshots"].append(shot(window, f"02_调整后_{chinese}_宽窗口_浅色.png"))

    window.theme_switch.setCurrentIndex(window.theme_switch.findData("dark")); app.processEvents()
    records["screenshots"].append(shot(window, "03_调整后_VCE_宽窗口_深色.png"))
    window.theme_switch.setCurrentIndex(window.theme_switch.findData("light")); app.processEvents()

    window.resize(900, 720); page.mode.setCurrentIndex(page.mode.findData("jet_fire")); app.processEvents()
    assert page._form_columns == 1
    records["forms"]["jet_fire_narrow"] = {
        "columns": page._form_columns,
        "window": [window.width(), window.height()],
        "horizontal_scrollbar_visible": window.stack.currentWidget().horizontalScrollBar().isVisible(),
    }
    assert not records["forms"]["jet_fire_narrow"]["horizontal_scrollbar_visible"]
    records["screenshots"].append(shot(window, "04_调整后_喷射火_窄窗口_单列.png"))

    window.resize(1600, 920);window.navigate(3);window.trial_tasks.poll();app.processEvents()
    assert window.trial_tasks.tasks.count() > 0
    records["progress_completed"] = {
        "minimum": window.trial_tasks.progress.minimum(),
        "maximum": window.trial_tasks.progress.maximum(),
        "value": window.trial_tasks.progress.value(),
        "text": window.trial_tasks.progress.format(),
    }
    records["screenshots"].append(shot(window, "05_计算页_历史任务完成进度.png"))
    window.theme_switch.setCurrentIndex(window.theme_switch.findData("dark"));app.processEvents()
    records["screenshots"].append(shot(window, "05_计算页_完成进度_深色.png"))
    records["workspace_path_messages"] = [
        {"code": message.code, "text": message.text}
        for message in window.session.messages
        if "missing" in message.code.lower() or "workspace" in message.code.lower()
    ]
    window.confirm_unsaved=lambda:"discard";window.close();app.processEvents()
    (OUTPUT / "界面验收.json").write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(records,ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()
