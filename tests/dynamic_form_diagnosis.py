import json
from pathlib import Path
import sys
import traceback
from PySide6.QtWidgets import QApplication
from leak_risk_desktop.project_transfer import export_project, import_project
from leak_risk_desktop.trial_window import TrialMainWindow

root=Path(__file__).resolve().parents[2]
out=root/'04_计算与测试结果/110_动态场景表单修复'
out.mkdir(exist_ok=True)
app=QApplication([])
package=out/'原始动态项目.wsrproject'
if not package.exists():export_project(root/'案例测试/测试动态扩散-1.json',package)
project=import_project(package,out/('诊断副本_'+__import__('uuid').uuid4().hex))
window=TrialMainWindow();window.open_project(str(project));window.navigate(2);window.show();app.processEvents()
page=window.scenarios
page.history.setCurrentRow(0);page.open_selected();app.processEvents()
events=[]
page.execution.textChanged.connect(lambda:events.append(traceback.format_stack(limit=6)))
before=page.doc.model_dump(mode='json')
print('OPEN',page.doc.scenario.scenario_version,page.dirty,flush=True)
page.edit_current()
edit=page.dynamic_time_edits['calculation_end_time_s'];edit.setText(str(float(edit.text())+10));edit.textEdited.emit(edit.text())
page.save();app.processEvents()
print('SAVE',page.doc.scenario.scenario_version,page.dirty,flush=True)
saved=page.doc.model_dump(mode='json')
page.execution.textChanged.connect(lambda:events.append(traceback.format_stack(limit=6)))
page.validate();app.processEvents()
print('CHECK',page.doc.scenario.scenario_version,page.dirty,page.status.text(),flush=True)
print('DOC SAME',saved==page.doc.model_dump(mode='json'),flush=True)
print('SIGNALS',events,flush=True)
for key in ['explicit_output_times_s','fixed_receptors']:
    editor=page.editors[key][0]
    page.tabs.setCurrentIndex(next(i for i in range(page.tabs.count()) if page.tabs.tabText(i)=='计算设置'))
    app.processEvents()
    print('VISIBLE',key,editor.isVisible(),editor.isHidden(),flush=True)
window.grab().save(str(out/'当前诊断界面.png'))
(out/'诊断.json').write_text(json.dumps(dict(project=str(project),saved=saved,checked=page.doc.model_dump(mode='json'),events=events,dirty=page.dirty),ensure_ascii=False,indent=2),encoding='utf-8')
window.confirm_unsaved=lambda:'discard';window.scenarios.confirm_leave=lambda:'discard';window.close()
