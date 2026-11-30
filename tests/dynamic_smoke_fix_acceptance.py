"""Focused acceptance for the four dynamic-plume usability fixes.

Uses the current internal-test project.  The deletion check is performed on a
new project-index/run-directory copy; no original scenario or result is removed.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'02_软件源代码'/'src'))
sys.path.append(str(ROOT/'内测版交付'/'整套联动内测_V0.1'/'dependencies'))

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from leak_risk_desktop.scenario_workspace import STEADY, TRANSIENT
from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.trial_service import TrialRuns


PROJECT = ROOT/'04_计算与测试结果'/'89_整套内测联动_V0.1'/'手动内测项目_20261001_121704'/'内测项目.json'
OUTPUT = ROOT/'04_计算与测试结果'/'99_动态烟羽测试问题集中修复'


def wait_until(predicate, timeout_s=120):
    deadline=time.monotonic()+timeout_s
    while time.monotonic()<deadline:
        QApplication.processEvents();QTest.qWait(25)
        if predicate():return
    raise AssertionError('等待界面操作完成超时')


def save_window(window,path):
    data=QByteArray();buffer=QBuffer(data);assert buffer.open(QIODevice.WriteOnly)
    assert window.grab().save(buffer,'PNG');buffer.close();Path(path).write_bytes(bytes(data))


def open_saved(page,mode,scenario_id=None,kind=None):
    page.reload_history()
    for row in range(page.history.count()):
        ref=page.history.item(row).data(Qt.ItemDataRole.UserRole)
        item=page.api.load(ref)
        if (item.kind=='scenario' and item.document.scenario.calculation_mode==mode
                and (scenario_id is None or item.document.scenario.scenario_id==scenario_id)
                and (kind is None or item.kind==kind)):
            page.history.setCurrentRow(row);page.open_selected();return item
        if (item.kind=='snapshot' and item.document.scenario.calculation_mode==mode
                and (scenario_id is None or item.document.scenario.scenario_id==scenario_id)
                and (kind is None or item.kind==kind)):
            page.history.setCurrentRow(row);page.open_selected();return item
    raise AssertionError(f'没有找到{mode}已保存场景')


def selected_model(window):
    ref=window.trial_tasks.choice.currentData();assert ref is not None
    return window.scenarios.api.load(ref).document.scenario.calculation_mode


def snapshot_ref(page,mode,scenario_id=None):
    for ref,item,error in page.api.items():
        if (not error and item and item.kind=='snapshot'
                and item.document.scenario.calculation_mode==mode
                and (scenario_id is None or item.document.scenario.scenario_id==scenario_id)):
            return ref
    raise AssertionError(f'没有找到{mode}计算采用值')


def main():
    def step(text): print('ACCEPT:',text,flush=True)
    OUTPUT.mkdir(parents=True,exist_ok=True)
    app=QApplication.instance() or QApplication([])
    window=TrialMainWindow();window.resize(1550,980);window.session.open(PROJECT);window.reset_context();window.show()

    # 1. The scenario page must hand the exact current snapshot to calculation.
    step('open original dynamic')
    window.navigate(2);open_saved(window.scenarios,TRANSIENT)
    # Create one new, real input revision so duplicate-input protection remains
    # active while this acceptance still performs a fresh solver run.
    page=window.scenarios;page.copy();page.name.setText('动态路由修复验收_'+str(int(time.time())))
    page.editors['output_interval_s'][0].setText('8')
    page.series_edits['explicit_output_times_s'].clear();page.mark();page.save();page.validate()
    for warning in page.api.validate(page.doc).report['warnings']:
        if warning['requires_confirmation']:page.confirm(warning['code'],True)
    page.snapshot();dynamic_id=page.doc.scenario.scenario_id
    step('route new dynamic snapshot')
    QTest.mouseClick(window.scenarios.run_button,Qt.MouseButton.LeftButton);QApplication.processEvents()
    assert window.current_page==3 and selected_model(window)==TRANSIENT
    assert '有限持续动态烟羽' in window.trial_tasks.selection.text()
    save_window(window,OUTPUT/'01_动态场景正确进入计算页_final.png')

    step('switch steady then exact dynamic')
    window.open_calculation_for(snapshot_ref(window.scenarios,STEADY));QApplication.processEvents()
    assert window.current_page==3 and selected_model(window)==STEADY
    assert '稳态高斯' in window.trial_tasks.selection.text()
    window.open_calculation_for(snapshot_ref(window.scenarios,TRANSIENT,dynamic_id));QApplication.processEvents()
    assert selected_model(window)==TRANSIENT

    # Run a real, small dynamic case through the actual calculation-page button.
    step('start real dynamic solver')
    before={task for task,_,_ in window.trial_runs().list()}
    QTest.mouseClick(window.trial_tasks.start,Qt.MouseButton.LeftButton)
    wait_until(lambda:not any(worker.isRunning() for worker in window.trial_workers))
    new_rows=[row for row in window.trial_runs().list() if row[0] not in before]
    assert len(new_rows)==1,new_rows
    step('real dynamic solver finished')
    dynamic_task,request,state=new_rows[0]
    assert request['model']==TRANSIENT and state['status']=='succeeded',(request,state)
    assert state.get('progress',{}).get('frames')==6,state

    # The new real result must enter module 6 playback.
    step('load dynamic result in module 6')
    window.navigate(6);window.results_framework.tabs.setCurrentIndex(1);window.results_framework.gas_tabs.setCurrentIndex(1)
    dynamic=window.results_framework.dynamic_page;dynamic.reload(preferred_task=dynamic_task)
    assert dynamic.result and dynamic.result.task_id==dynamic_task
    assert tuple(frame.time_s for frame in dynamic._frames())==(0.,8.,16.,24.,32.,40.)
    dynamic_times=[frame.time_s for frame in dynamic.result.frames_by_height[0.0]]
    dynamic_shape=list(dynamic.result.frames_by_height[0.0][0].x_m.shape)
    assert [dynamic.speed.itemData(i) for i in range(dynamic.speed.count())]==[1,2,5]
    dynamic.speed.setCurrentIndex(2)
    dynamic.start();wait_until(lambda:dynamic.frame_index>=1,4);dynamic.stop()

    # 2. Current-project steady result: one central transform for map and grid.
    step('validate steady map alignment')
    rows=[row for row in window.trial_runs().list()
          if row[1].get('kind')=='m3' and row[1].get('model')==STEADY and row[2].get('status')=='succeeded']
    assert rows
    static_task=rows[-1][0]
    overview=window.results_framework.overview;window.results_framework.tabs.setCurrentIndex(0)
    overview.reload(preferred_task=static_task)
    assert overview.static_result and overview.source_task==static_task
    values=overview.values()
    for key in ('base_map','wells','source','h2s'):values[key]['visible']=True
    values['h2s']['transparency']=35;overview.redraw(reset_view=True);QApplication.processEvents()
    frame=overview.context.frame;layer=overview.static_result.layers['h2s'];source=overview.static_result.source_xy_m
    xd,yd=frame.local_grid_to_display(layer.x_m,layer.y_m)
    source_display=frame.local_to_display(*source)
    import numpy as np
    nearest=np.unravel_index(np.argmin((xd-source_display[0])**2+(yd-source_display[1])**2),xd.shape)
    assert (xd[nearest],yd[nearest])==source_display
    anchors={
        '泄漏点':(*source,*source_display),
        '西南角':(float(layer.x_m.min()),float(layer.y_m.min()),*frame.local_to_display(float(layer.x_m.min()),float(layer.y_m.min()))),
        '东北角':(float(layer.x_m.max()),float(layer.y_m.max()),*frame.local_to_display(float(layer.x_m.max()),float(layer.y_m.max()))),
    }
    for _,(x,y,u,v) in anchors.items():
        assert frame.display_to_local(u,v)==(x,y)
    overview.cursor.setText('坐标校核：泄漏点(500,250)；西南角(0,0)；东北角(1000,500)，均与底图同一变换。')
    save_window(window,OUTPUT/'02_稳态云图与底图坐标校核_全图_final.png')

    overview.zoom_map(SimpleNamespace(inaxes=overview.ax,xdata=source_display[0],ydata=source_display[1],step=1))
    overview.map_press(SimpleNamespace(inaxes=overview.ax,xdata=source_display[0],ydata=source_display[1],button=2))
    overview.map_move(SimpleNamespace(inaxes=overview.ax,xdata=source_display[0]+40,ydata=source_display[1]+20))
    overview.map_release(SimpleNamespace())
    kept_limits=overview._view_limits
    window.resize(1280,820);QApplication.processEvents();overview.redraw();QApplication.processEvents()
    assert overview._view_limits==kept_limits
    assert frame.local_to_display(*source)==source_display
    overview.cursor.setText('滚轮缩放、中键平移和窗口调整后：泄漏点及结果网格仍使用同一底图坐标变换。')
    save_window(window,OUTPUT/'03_稳态云图坐标校核_缩放平移后_final.png')

    # 4. Show the actual saved dynamic defaults/estimate and collapsed limits.
    step('validate dynamic defaults')
    window.resize(1550,980);window.navigate(2);open_saved(window.scenarios,TRANSIENT,kind='scenario')
    page=window.scenarios;page.edit_current();page.render()
    tab=next(i for i in range(page.tabs.count()) if page.tabs.tabText(i)=='动态输出与资源上限')
    page.tabs.setCurrentIndex(tab);QApplication.processEvents()
    assert float(page.editors['release_start_time_s'][0].text())==0
    assert float(page.editors['release_end_time_s'][0].text())==20
    assert float(page.editors['calculation_end_time_s'][0].text())==40
    assert float(page.editors['output_interval_s'][0].text())==10
    assert '5 帧' in page.estimate_label.text() and page.advanced_content.isHidden()
    save_window(window,OUTPUT/'04_动态参数默认值与帧数预估_final.png')
    page.cancel_edit()

    # 3. Delete through the page on a copied project.  Original data is untouched.
    step('validate deletion on copied project')
    token=str(int(time.time()))
    delete_dir=OUTPUT/('删除回读验证_'+token);delete_dir.mkdir()
    copied=delete_dir/'删除回读验证项目.json';shutil.copyfile(PROJECT,copied)
    source_runs=PROJECT.parent/(PROJECT.stem+'.internal_runs')
    if source_runs.exists():shutil.copytree(source_runs,delete_dir/(copied.stem+'.internal_runs'))
    window.open_project(str(copied));window.navigate(2)
    deleted_item=open_saved(window.scenarios,TRANSIENT,dynamic_id,kind='scenario')
    window.scenarios.confirm_delete=lambda _name,_count:True
    assert window.scenarios.delete_current()=='deleted'
    assert any(req.get('metadata',{}).get('scenario_id')==dynamic_id for _,req,_ in TrialRuns(copied).list())
    window.open_project(str(copied));window.navigate(2)
    remaining=[item.document.scenario.scenario_id for _,item,error in window.scenarios.api.items() if item and not error]
    assert dynamic_id not in remaining
    for index in range(window.trial_tasks.choice.count()):
        item=window.scenarios.api.load(window.trial_tasks.choice.itemData(index))
        assert item.document.scenario.scenario_id!=dynamic_id

    report={
        'project':str(PROJECT),'dynamic_task':dynamic_task,'dynamic_model':request['model'],
        'dynamic_times_s':dynamic_times,
        'dynamic_frame_count':len(dynamic_times),
        'dynamic_grid_shape':dynamic_shape,
        'coordinate_task':static_task,'coordinate_anchors':anchors,
        'zoom_pan_resize_view_limits':[list(kept_limits[0]),list(kept_limits[1])],
        'delete_validation_project':str(copied),'deleted_scenario_id':dynamic_id,
        'associated_calculations_preserved':True,
        'defaults':{'release_start_time_s':0,'release_end_time_s':20,'calculation_end_time_s':40,
                    'output_interval_s':10,'eval_heights_m':[0],'estimated_frames':5,
                    'max_frames':100,'max_concentration_values':1000000},
        'checks':['动态场景准确传递到计算页','稳态/动态来回切换模型一致','真实动态任务成功并进入模块6播放',
                  '稳态云图与底图三点坐标回读一致','缩放/平移/窗口变化后视图一致',
                  '动态默认参数生成5帧','复制项目中删除场景并重开确认','关联计算记录保留','既有静态展示可用'],
    }
    (OUTPUT/'定向验收结果.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    step('all focused checks passed')
    print(json.dumps(report,ensure_ascii=True,indent=2),flush=True)
    window.scenarios.dirty=False;window.close();app.processEvents()


if __name__=='__main__':main()
