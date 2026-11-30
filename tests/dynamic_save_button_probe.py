"""Targeted actual widget-event probe; never run a solver or save source cases."""
import json
from pathlib import Path
from uuid import uuid4
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QCheckBox
from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.project_transfer import import_project

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'04_计算与测试结果/111_动态保存按钮修复'
OUT.mkdir(exist_ok=True)
app=QApplication([])
project=import_project(ROOT/'04_计算与测试结果/110_动态场景表单修复/原始动态项目.wsrproject',OUT/('复现副本_'+uuid4().hex[:8]))
w=TrialMainWindow();w.resize(1680,1050);w.open_project(str(project));w.navigate(2);w.show();app.processEvents()
p=w.scenarios;p.history.setCurrentRow(0)
button=lambda text:next(b for b in p.findChildren(QPushButton) if b.text()==text)
log=[]
def record(event):
    row=dict(event=event,dirty=p.dirty,state=p.view_state,loading=p.loading,save=p.save_button.isEnabled(),
        readonly=w.session.readonly,time_enabled=p.dynamic_time_edits['calculation_end_time_s'].isEnabled(),
        monitor_enabled=p.monitor_table.isEnabled(),status=p.status.text())
    log.append(row);print(row,flush=True)
QTest.mouseClick(button('打开场景'),Qt.MouseButton.LeftButton);app.processEvents();record('opened')
QTest.mouseClick(p.edit_button,Qt.MouseButton.LeftButton);app.processEvents();record('edit clicked')
editor=p.dynamic_time_edits['calculation_end_time_s'];editor.setFocus()
QTest.keyClick(editor,Qt.Key.Key_A,Qt.KeyboardModifier.ControlModifier);QTest.keyClicks(editor,'310');app.processEvents();record('typed 310')
QTest.mouseClick(button('检查场景'),Qt.MouseButton.LeftButton);app.processEvents();record('check unsaved')
QTest.mouseClick(p.save_button,Qt.MouseButton.LeftButton);app.processEvents();record('save clicked')
QTest.mouseClick(button('检查场景'),Qt.MouseButton.LeftButton);app.processEvents();record('check saved')
warning=next(b for b in p.findChildren(QCheckBox) if b.text()=='我已了解并确认此限制')
warning.setFocus();QTest.keyClick(warning,Qt.Key.Key_Space);app.processEvents();record('warning confirmation toggled')
QTest.mouseClick(button('检查场景'),Qt.MouseButton.LeftButton);app.processEvents();record('check after warning confirmation')
w.grab().save(str(OUT/'按钮状态复现.png'))
(OUT/'按钮状态复现.json').write_text(json.dumps(dict(project=str(project),events=log),ensure_ascii=False,indent=2),encoding='utf-8')
p.confirm_leave=lambda:'discard';w.confirm_unsaved=lambda:'discard';w.close()
