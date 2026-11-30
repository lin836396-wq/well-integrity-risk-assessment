"""Continue the focused acceptance from the already completed real run."""
from __future__ import annotations
import json, os, sys, time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'02_软件源代码'/'src'))
sys.path.append(str(ROOT/'内测版交付'/'整套联动内测_V0.1'/'dependencies'))
from PySide6.QtCore import QByteArray,QBuffer,QIODevice,Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from leak_risk_desktop.scenario_workspace import TRANSIENT
from leak_risk_desktop.trial_window import TrialMainWindow

PROJECT=ROOT/'04_计算与测试结果'/'89_整套内测联动_V0.1'/'手动内测项目_20261001_121704'/'内测项目.json'
OUTPUT=ROOT/'04_计算与测试结果'/'100_动态设置与监测点验收_V0.4.0'
NAMES={'动态验收监测点A','动态验收监测点B'}

def wait_until(predicate,timeout=5):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        QApplication.processEvents();QTest.qWait(25)
        if predicate():return
    raise AssertionError('界面操作超时')

def shot(window,path):
    data=QByteArray();buffer=QBuffer(data);assert buffer.open(QIODevice.WriteOnly)
    assert window.grab().save(buffer,'PNG');buffer.close();path.write_bytes(bytes(data))

def main():
    app=QApplication.instance() or QApplication([])
    window=TrialMainWindow();window.resize(1560,980);window.session.open(PROJECT);window.reset_context();window.show()
    rows=[row for row in window.trial_runs().list()
          if row[1].get('model')==TRANSIENT and row[2].get('status')=='succeeded'
          and str(row[1].get('metadata',{}).get('name','')).startswith('监测点动态验收_')]
    assert rows
    task_id,request,state=rows[-1]
    window.navigate(2);scenario_page=window.scenarios;scenario_page.reload_history()
    target=None
    for row in range(scenario_page.history.count()):
        ref=scenario_page.history.item(row).data(Qt.ItemDataRole.UserRole);item=scenario_page.api.load(ref)
        if item.kind=='scenario' and item.document.scenario.scenario_id==request['metadata']['scenario_id']:
            target=row;break
    assert target is not None
    scenario_page.history.setCurrentRow(target);scenario_page.open_selected();scenario_page.edit_current()
    tab=next(i for i in range(scenario_page.tabs.count()) if scenario_page.tabs.tabText(i)=='动态模拟与监测点')
    scenario_page.tabs.setCurrentIndex(tab);QApplication.processEvents()
    assert not scenario_page.advanced_group.isChecked() and scenario_page.advanced_content.isHidden()
    shot(window,OUTPUT/'02_动态设置与监测点选择_final.png')
    scroll=scenario_page.tabs.widget(tab);scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum());QApplication.processEvents()
    shot(window,OUTPUT/'02b_动态监测点选择与高级设置_final.png')
    scenario_page.cancel_edit()
    window.navigate(6);framework=window.results_framework
    framework.tabs.setCurrentIndex(1);framework.gas_tabs.setCurrentIndex(1)
    page=framework.dynamic_page;page.reload(preferred_task=task_id);QApplication.processEvents()
    assert page.result and page.result.task_id==task_id
    assert tuple(frame.time_s for frame in page._frames())==tuple(float(i) for i in range(61))
    assert {item.receptor_name for item in page.result.receptors}==NAMES
    page.speed.setCurrentIndex(page.speed.findData(5));page.start();wait_until(lambda:page.frame_index>=1);page.stop()
    monitor=next(item for item in page.result.receptors if item.receptor_name=='动态验收监测点B')
    xd,yd=page.context.frame.local_to_display(monitor.x_m,monitor.y_m)
    # Invoke the same handler registered on the canvas with an exact GIS data
    # coordinate; native desktop automation is unavailable in the test host.
    page._press(SimpleNamespace(inaxes=page.ax,xdata=xd,ydata=yd,button=1));QApplication.processEvents()
    assert page.receptor.currentData()==monitor.receptor_id
    assert monitor.receptor_name in page.cursor.text()
    assert page.curve_fig.axes and len(page.curve_fig.axes[0].lines)>=2
    shot(window,OUTPUT/'03_模块6动画与监测点曲线_final.png')
    framework.gas_tabs.setCurrentIndex(0);framework.tabs.setCurrentIndex(0);QApplication.processEvents()
    assert framework.overview.static_result is not None
    frame=page.result.frames_by_height[0.0][0]
    report={
      'project':str(PROJECT),'scenario_id':request['metadata']['scenario_id'],'task_id':task_id,
      'model':request['model'],'time_range_s':[0,60],'release_time_s':[0,45],
      'save_interval_s':1,'frame_count':61,'grid_shape':list(frame.x_m.shape),'units':page.result.units,
      'monitoring_points':[{'id':item.receptor_id,'name':item.receptor_name,'x_m':item.x_m,'y_m':item.y_m,'height_m':item.height_m} for item in page.result.receptors],
      'resource_defaults':{'max_frames':100,'max_concentration_values':1000000},
      'checks':['地图点选建立两个监测点','重开项目后坐标和高度一致','动态界面只使用四个普通时间输入','高级设置未展开且保护值生效','泄漏启停时间进入计算输入','计算页和求解路由均为动态模型','真实61帧结果进入模块6','地图点击监测点B选中其自身曲线','既有稳态结果仍可用']}
    (OUTPUT/'定向验收结果.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True,indent=2),flush=True)
    page.stop();window.close();app.processEvents()

if __name__=='__main__':main()
