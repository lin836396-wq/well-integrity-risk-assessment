"""Real copied scene, no solver: edit/save/check/prepare and restart checks."""
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot, derive_output_times
from leak_risk_desktop.project_transfer import export_project, import_project
from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.workspace import digest

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'04_计算与测试结果/110_动态场景表单修复'


def open_scene(app,project,scenario_id=None):
    window=TrialMainWindow();window.resize(1680,1050);assert window.open_project(str(project));window.navigate(2)
    page=window.scenarios
    for i in range(page.history.count()):
        item=page.api.load(page.history.item(i).data(Qt.ItemDataRole.UserRole))
        if scenario_id is None or item.document.scenario.scenario_id==scenario_id:
            page.history.setCurrentRow(i);page.open_selected();break
    else:raise AssertionError('未找到原场景')
    window.show();app.processEvents();return window,page


def close(app,window):
    window.scenarios.confirm_leave=lambda:'discard';window.confirm_unsaved=lambda:'discard'
    window.close();app.processEvents()


def set_text(editor,text):
    editor.setText(str(text));editor.textEdited.emit(str(text))


def repeat_check(page):
    saved=page.doc
    for _ in range(3):
        page.validate()
        assert not page.dirty and page.doc==saved
        page.host.refresh()
        assert page.host.save_badge.text()=='已保存', page.host.save_badge.text()
    assert page.tabs.tabText(page.tabs.currentIndex())=='检查结果'


def save_prepare(page):
    page.save();assert not page.dirty
    repeat_check(page)
    for warning in page.api.validate(page.doc).report['warnings']:
        if warning['requires_confirmation']:page.confirm(warning['code'],True)
    if page.dirty:page.save()
    repeat_check(page)
    check=page.api.validate(page.doc)
    assert check.can_snapshot, str(check)
    saved=page.doc
    page.snapshot();assert page.doc==saved and not page.dirty
    refs=[(ref,item) for ref,item,error in page.api.items() if not error and item.kind=='snapshot'
          and item.document.scenario.scenario_id==page.doc.scenario.scenario_id
          and item.document.scenario.scenario_version==page.doc.scenario.scenario_version]
    ref,item=refs[-1];raw=json.loads(Path(item.native.path).read_text(encoding='utf-8'))
    vals=page.doc.scenario.model_parameters.values
    for key in ('release_start_time_s','release_end_time_s','calculation_end_time_s','output_interval_s',
                'domain_x_min_m','domain_x_max_m','domain_y_min_m','domain_y_max_m','grid_dx_m','grid_dy_m'):
        assert raw[key]==vals[key],key
    expected=json.loads(page.doc.scenario_json)['model_parameters']['values']
    assert raw['fixed_receptors']==expected['fixed_receptors']
    assert raw['scenario_version']==page.doc.scenario.scenario_version
    times=derive_output_times(GaussianTransientPlumeInputSnapshot.model_validate(raw))
    return dict(version=raw['scenario_version'],times=times,monitors=raw['fixed_receptors'],
                grid=[raw[k] for k in ('domain_x_min_m','domain_x_max_m','domain_y_min_m','domain_y_max_m','grid_dx_m','grid_dy_m')])


def main():
    OUT.mkdir(exist_ok=True)
    app=QApplication([])
    if len(sys.argv)>1:
        project=Path(sys.argv[1]);expected=json.loads((project.parent/'expected.json').read_text(encoding='utf-8'))
        window,page=open_scene(app,project,expected['scenario_id'])
        assert json.loads(page.doc.scenario_json)==expected['scenario']
        repeat_check(page);close(app,window)
        print('RESTART PASS');return
    source=ROOT/'案例测试/测试动态扩散-1.json'
    protected=[p for p in source.parent.rglob('*') if p.is_file()]
    before={p:digest(p.read_bytes()) for p in protected}
    package=OUT/'原始动态项目.wsrproject'
    if not package.exists():export_project(source,package)
    project=import_project(package,OUT/('验收副本_'+uuid4().hex[:8]))
    existing={p:digest(p.read_bytes()) for p in project.parent.rglob('*') if p.is_file() and p!=project}
    window,page=open_scene(app,project)
    original_version=page.doc.scenario.scenario_version;sid=page.doc.scenario.scenario_id
    initial_points=json.loads(page.doc.scenario_json)['model_parameters']['values'].get('fixed_receptors',[])
    # Keep all engineering inputs from this real scene; adjust only requested
    # time/grid/range fields on the copy, to stay within existing resource limits.
    page.edit_current()
    for key,value in dict(calculation_end_time_s=60,release_start_time_s=10,release_end_time_s=45,output_interval_s=10).items():
        set_text(page.dynamic_time_edits[key],value)
    for key in ('grid_dx_m','grid_dy_m'):set_text(page.editors[key][0],100)
    results=[dict(case='初始定向设置',**save_prepare(page))]
    for label,changes in [('时长',{'calculation_end_time_s':'70.123456789'}),
                          ('泄漏时间',{'release_start_time_s':12,'release_end_time_s':50}),
                          ('网格',{'grid_dx_m':125,'grid_dy_m':100})]:
        page.edit_current()
        for key,value in changes.items():
            set_text(page.dynamic_time_edits[key] if key in page.dynamic_time_edits else page.editors[key][0],value)
        results.append(dict(case=label,**save_prepare(page)))
    page.edit_current();page.range_mode.setCurrentIndex(page.range_mode.findData('custom'))
    for key,value in dict(domain_x_min_m=100,domain_x_max_m=2300,domain_y_min_m=50,domain_y_max_m=1200).items():
        set_text(page.range_edits[key],value)
    results.append(dict(case='计算范围',**save_prepare(page)))
    assert results[-1]['monitors']==initial_points
    assert results[-1]['times'][-1]==70.123456789
    original_saved=page.doc
    # Existing output-list configuration stays explicit; only an intentional
    # switch to fixed interval removes it. This is an input fixture, not results.
    custom=page.api.copy(page.doc)
    parameters=json.loads(custom.scenario_json)['model_parameters']['values']
    parameters['explicit_output_times_s']=[0,5,19,60]
    custom=page.api.edit(custom,parameters=parameters,name='历史自定义时刻兼容检查')
    custom_ref=page.api.persist(custom)
    page.reload_history()
    for i in range(page.history.count()):
        if page.history.item(i).data(Qt.ItemDataRole.UserRole)==custom_ref:page.history.setCurrentRow(i);break
    page.open_selected();assert page.output_mode.currentData()=='custom'
    assert '自定义' in page.output_mode_note.text() and not page.advanced_group.isChecked()
    repeat_check(page);page.edit_current();set_text(page.dynamic_time_edits['calculation_end_time_s'],80)
    custom_result=save_prepare(page);assert custom_result['times']==(0,5,19,60)
    page.edit_current();page.use_interval_button.click();assert page.dirty
    fixed_result=save_prepare(page);assert fixed_result['times']==tuple(range(0,81,10))
    assert 'explicit_output_times_s' not in json.loads(page.doc.scenario_json)['model_parameters']['values']
    # Genuine edit blocks preparation; failed save retains input and last baseline.
    page.edit_current();set_text(page.dynamic_time_edits['calculation_end_time_s'],90)
    for action in (page.validate,page.snapshot,page.go_to_calculation):
        try:action()
        except ValueError as exc:assert '先保存' in str(exc)
        else:raise AssertionError('未保存修改未被阻止')
    old_saved=page.saved_docs[page.doc.scenario.scenario_id];disk=project.read_bytes()
    original_save=window.session.save
    def fail_save(*args,**kwargs):raise OSError('验证模拟：项目目录暂时不可写')
    window.session.save=fail_save
    try:page.safe(page.save)
    finally:window.session.save=original_save
    assert page.dirty and page.dynamic_time_edits['calculation_end_time_s'].text()=='90'
    assert page.saved_docs[page.doc.scenario.scenario_id]==old_saved and project.read_bytes()==disk
    assert '操作未完成' in page.status.text() and '暂时不可写' in page.status.text()
    window.grab().save(str(OUT/'保存失败保留输入.png'))
    close(app,window)
    window,page=open_scene(app,project,sid)
    assert page.doc==original_saved;repeat_check(page)
    page.tabs.setCurrentIndex(next(i for i in range(page.tabs.count()) if page.tabs.tabText(i)=='动态模拟与监测点'))
    page_scroll=window.stack.currentWidget()
    if hasattr(page_scroll,'verticalScrollBar'):page_scroll.verticalScrollBar().setValue(page_scroll.verticalScrollBar().maximum())
    app.processEvents()
    assert page.editors['explicit_output_times_s'][0].isHidden() and page.editors['fixed_receptors'][0].isHidden()
    assert all(not (page.monitor_table.item(r,c).flags()&Qt.ItemFlag.ItemIsEditable)
               for r in range(page.monitor_table.rowCount()) for c in range(1,5))
    window.grab().save(str(OUT/'动态简化表单.png'))
    repeat_check(page);window.grab().save(str(OUT/'保存后检查通过.png'))
    expected=dict(scenario_id=sid,scenario=json.loads(page.doc.scenario_json))
    (project.parent/'expected.json').write_text(json.dumps(expected,ensure_ascii=False),encoding='utf-8')
    page.go_to_calculation();assert window.current_page==3
    close(app,window)
    subprocess.run([sys.executable,'-B',__file__,str(project)],check=True,timeout=90)
    assert all(digest(p.read_bytes())==v for p,v in before.items())
    assert all(digest(p.read_bytes())==v for p,v in existing.items())
    report=dict(passed=True,source_version=original_version,project=str(project),solver_started=False,
                cases=results,custom_times=custom_result['times'],fixed_times=fixed_result['times'],
                repeat_check_clean=True,restart_parameters_equal=True,unsaved_blocked=True,
                save_failure_retained=True,historical_bytes_unchanged=True,source_bytes_unchanged=True)
    (OUT/'验收结果.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True))


if __name__=='__main__':main()
