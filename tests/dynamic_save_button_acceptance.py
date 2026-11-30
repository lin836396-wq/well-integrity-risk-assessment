"""Qt mouse/key-event acceptance of the scene save workflow; no solver calls."""
import json
from pathlib import Path
from uuid import uuid4
from PySide6.QtCore import Qt, QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QCheckBox
from leak_risk_desktop.project_transfer import export_project, import_project
from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.workspace import digest

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'04_计算与测试结果/111_动态保存按钮修复'
OUT.mkdir(exist_ok=True)
source=ROOT/'案例测试/测试动态扩散-1.json'
protected={p:digest(p.read_bytes()) for p in source.parent.rglob('*') if p.is_file()}
package=OUT/('验证源_'+uuid4().hex[:8]+'.wsrproject');export_project(source,package)
project=import_project(package,OUT/('验收副本_'+uuid4().hex[:8]))
historical={p:digest(p.read_bytes()) for p in project.parent.rglob('*') if p.is_file() and p!=project}
app=QApplication([]);w=TrialMainWindow();w.resize(1680,1050)
assert w.open_project(str(project));w.navigate(2);w.show()
p=w.scenarios;events=[]

def pump():
    app.processEvents();app.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()

def button(text):return next(b for b in p.findChildren(QPushButton) if b.text()==text)

def click(text):
    b=button(text);assert b.isEnabled(),text+' is disabled'
    QTest.mouseClick(b,Qt.MouseButton.LeftButton);pump()

def type_value(editor,text):
    assert editor.isEnabled()
    editor.setFocus();QTest.keyClick(editor,Qt.Key.Key_A,Qt.KeyboardModifier.ControlModifier)
    QTest.keyClicks(editor,str(text));pump()

def tab(title):
    bar=p.tabs.tabBar();index=next(i for i in range(bar.count()) if bar.tabText(i)==title)
    QTest.mouseClick(bar,Qt.MouseButton.LeftButton,pos=bar.tabRect(index).center());pump()

def record(label):
    events.append(dict(label=label,state=p.view_state,dirty=p.dirty,save_enabled=p.save_button.isEnabled(),
        version=p.doc.scenario.scenario_version if p.doc else None,status=p.status.text()))

def open_row(row):
    p.history.scrollToItem(p.history.item(row));pump()
    QTest.mouseClick(p.history.viewport(),Qt.MouseButton.LeftButton,pos=p.history.visualItemRect(p.history.item(row)).center())
    click('打开场景')

open_row(0);sid=p.doc.scenario.scenario_id
assert not p.dirty and p.view_state=='view' and not p.monitor_table.isEnabled()
assert all(not e.isEnabled() for e in p.dynamic_time_edits.values())
record('浏览模式统一只读')
click('编辑场景');tab('动态模拟与监测点')
for key,val in dict(calculation_end_time_s=60,release_start_time_s=0,release_end_time_s=45,output_interval_s=10).items():
    type_value(p.dynamic_time_edits[key],val)
tab('计算设置')
for key in ('grid_dx_m','grid_dy_m'):type_value(p.editors[key][0],100)
assert p.dirty and p.save_button.isEnabled() and not p.prepare_button.isEnabled() and not p.run_button.isEnabled()
click('检查场景');assert '请先保存' in p.status.text() and p.save_button.isEnabled();record('修改后检查正确拦截但可保存')
click('保存场景');assert not p.dirty and not p.save_button.isEnabled();record('先保存不要求检查通过')
click('检查场景');assert not p.dirty
# This real checkbox sequence was the formerly deadlocked path.
for _ in range(10):
    boxes=[b for b in p.findChildren(QCheckBox) if b.text()=='我已了解并确认此限制' and b.isEnabled() and not b.isChecked()]
    if not boxes:break
    boxes[0].setFocus();QTest.keyClick(boxes[0],Qt.Key.Key_Space);pump()
    assert p.dirty and p.view_state=='edit' and p.save_button.isEnabled()
    record('确认限制立即启用保存')
else:raise AssertionError('confirmation loop')
click('检查场景');assert '请先保存' in p.status.text() and p.save_button.isEnabled()
click('保存场景');saved=p.doc
for _ in range(3):
    click('检查场景');assert not p.dirty and p.doc==saved
assert p.api.validate(p.doc).can_snapshot
click('准备计算输入');assert not p.dirty and p.doc==saved
refs=[item for ref,item,error in p.api.items() if not error and item.kind=='snapshot'
      and item.document.scenario.scenario_id==sid and item.document.scenario.scenario_version==saved.scenario.scenario_version]
raw=json.loads(Path(refs[-1].native.path).read_text(encoding='utf-8'))
vals=json.loads(saved.scenario_json)['model_parameters']['values']
for key in ('calculation_end_time_s','release_start_time_s','release_end_time_s','output_interval_s',
            'grid_dx_m','grid_dy_m','domain_x_min_m','domain_x_max_m','domain_y_min_m','domain_y_max_m','fixed_receptors'):
    assert raw[key]==vals[key],key
assert raw['scenario_version']==saved.scenario.scenario_version
record('UI准备输入与刚保存参数版本一致');w.grab().save(str(OUT/'保存检查准备通过.png'))

# Real monitor-selection event, then cancellation restores the saved snapshot.
click('编辑场景');tab('动态模拟与监测点');table=p.monitor_table
table.setCurrentCell(0,0);table.setFocus();QTest.keyClick(table,Qt.Key.Key_Space);pump()
assert p.dirty and p.save_button.isEnabled();record('监测点勾选可保存')
click('保存场景');assert not p.dirty
assert len(json.loads(p.doc.scenario_json)['model_parameters']['values']['fixed_receptors'])==0
click('编辑场景');tab('动态模拟与监测点');table=p.monitor_table
table.setCurrentCell(0,0);table.setFocus();QTest.keyClick(table,Qt.Key.Key_Space);pump()
click('保存场景');assert len(json.loads(p.doc.scenario_json)['model_parameters']['values']['fixed_receptors'])==1
saved=p.doc
click('编辑场景');tab('动态模拟与监测点');type_value(p.dynamic_time_edits['calculation_end_time_s'],77)
click('取消');assert p.doc==saved and not p.dirty and p.dynamic_time_edits['calculation_end_time_s'].text()=='60.0'
record('取消编辑回到保存基准')

# Simulate the already-broken legacy mode, preserving a genuinely typed value.
click('编辑场景');tab('动态模拟与监测点');type_value(p.dynamic_time_edits['calculation_end_time_s'],78)
p.view_state='view';p.edit_button.setEnabled(True);p.save_button.setEnabled(False)
click('编辑场景');assert p.dynamic_time_edits['calculation_end_time_s'].text()=='78' and p.save_button.isEnabled()
record('旧view加dirty状态恢复不重填');click('取消')

# New draft stays saveable even before any validation; invalid fields are reported.
click('新建场景');assert p.view_state=='new' and p.dirty and p.save_button.isEnabled()
click('保存场景');assert p.dirty and p.save_button.isEnabled();record('新建缺项提示不形成禁用循环')
click('取消');assert p.doc is None and not p.dirty
open_row(0);assert p.doc==saved
click('复制场景');type_value(p.name,'Button workflow check');click('保存场景')
other=p.doc.scenario.scenario_id
for target in (sid,other,sid):
    row=next(i for i in range(p.history.count()) if p.api.load(p.history.item(i).data(Qt.ItemDataRole.UserRole)).document.scenario.scenario_id==target)
    open_row(row);assert p.doc.scenario.scenario_id==target and not p.dirty
assert p.doc==saved;record('切换场景后输入不串场')

# Reopen the project through a fresh window and a button click.
w.close();pump();w=TrialMainWindow();w.resize(1680,1050);assert w.open_project(str(project));w.navigate(2);w.show();p=w.scenarios;pump()
row=next(i for i in range(p.history.count()) if p.api.load(p.history.item(i).data(Qt.ItemDataRole.UserRole)).document.scenario.scenario_id==sid)
open_row(row);assert p.doc==saved and not p.dirty;record('重新打开参数一致')
tab('动态模拟与监测点');w.grab().save(str(OUT/'重新打开.png'));w.close();pump()
assert all(digest(p.read_bytes())==v for p,v in protected.items())
assert all(digest(p.read_bytes())==v for p,v in historical.items())
report=dict(passed=True,project=str(project),scenario_id=sid,events=events,snapshot_version=raw['scenario_version'],
    snapshot_parameters={k:raw[k] for k in ('calculation_end_time_s','release_start_time_s','release_end_time_s','output_interval_s','grid_dx_m','grid_dy_m','fixed_receptors')},
    original_and_history_hashes_unchanged=True,solver_started=False)
(OUT/'按钮验收.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=True))
