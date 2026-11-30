"""Scoped result diagnostics and shared-event-loop GIS lifetime regressions."""
import gc
from types import SimpleNamespace
import weakref
import numpy as np

import pytest
from PySide6.QtCore import QEvent, QTimer, Qt, QEventLoop
from shiboken6 import isValid
from matplotlib.figure import Figure

from test_m6_gis_framework import app, window, no_compute, PROJECT, dispose_test_window
from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.m6_framework import NoticeKind

def satellite(page):
    return next(i for i in range(page.regions.count())
                if page.reader.load(page.regions.itemData(i)).frame.extent == (0.,2440.,0.,1250.))

def test_mismatch_survives_refresh_subpages_and_clears_on_matching_selection(window,app):
    framework=window.results_framework;page=framework.overview
    page.regions.setCurrentIndex(satellite(page));app.processEvents()
    assert page.result_state=='区域不匹配'
    for _ in range(2):
        page.select_source();page.load_region();app.processEvents()
        assert page.result_state=='区域不匹配' and page.static_result is None
        assert '重新计算' in page.result_notice.text()
    for index in (1,2,0):
        framework.tabs.setCurrentIndex(index);app.processEvents()
        assert page.result_state=='区域不匹配'
    other=next(i for i in range(1,page.sources.count())
               if (page.sources.itemData(i,Qt.ItemDataRole.UserRole+3) or {}).get('region_index') is not None)
    page.sources.setCurrentIndex(other);app.processEvents()
    assert page.result_state=='区域不匹配' and '不能叠加' in page.result_notice.text()
    page.switch_to_result_map();app.processEvents()
    assert page.result_state=='可显示' and page.static_result is not None
    assert page._catalog_notice is None
    page.sources.setCurrentIndex(0)
    assert page.result_state=='请选择结果' and page.static_result is None

def test_catalog_error_has_priority_over_mismatch_and_guidance(window,monkeypatch):
    page=window.results_framework.overview
    page._catalog_notice=None
    page._offer_catalog_notice(NoticeKind.ERROR,'读取失败','结果文件缺失：request.json')
    page._offer_catalog_notice(NoticeKind.MISMATCH,'区域不匹配','不能叠加')
    page.sources.setCurrentIndex(0);page.select_source()
    assert page.result_state=='读取失败' and 'request.json' in page.result_notice.text()
    # A successful real matched read, rather than a timer or a forced flag,
    # clears the catalog diagnostic.
    page.sources.setCurrentIndex(1)
    assert page.static_result is not None and page.result_state=='可显示'
    assert page._catalog_notice is None

def test_empty_task_catalog_stays_guidance_not_old_error(window,monkeypatch):
    page=window.results_framework.overview
    page.regions.setCurrentIndex(satellite(page))
    monkeypatch.setattr(page.host.trial_runs(),'list',lambda:[])
    page.load_region();page.select_source()
    assert page.result_state=='请选择结果' and page._catalog_notice is None
    assert page.static_result is None

def test_unreadable_catalog_reason_survives_refresh(window,monkeypatch):
    page=window.results_framework.overview
    def missing():raise FileNotFoundError('missing request.json')
    monkeypatch.setattr(page.host.trial_runs(),'list',missing)
    page.load_region();page.select_source()
    assert page.result_state=='读取失败'
    assert '无法完整读取' in page.result_notice.text()

def test_missing_result_keeps_actual_reason_and_clears_after_restoration(window,monkeypatch):
    page=window.results_framework.overview;provider=page.result_provider;original=provider.read_task
    def missing(*args):raise FileNotFoundError('结果载荷缺失：concentration.npz')
    monkeypatch.setattr(provider,'read_task',missing)
    page.select_source();page.update_controls()
    assert page.static_result is None and page.result_state=='读取失败'
    assert 'concentration.npz' in page.result_notice.text()
    saved_index=page.sources.currentIndex()
    page.sources.setCurrentIndex(0);page.select_source()
    assert page.result_state=='读取失败' and 'concentration.npz' in page.result_notice.text()
    monkeypatch.setattr(provider,'read_task',original);page.select_source()
    page.sources.setCurrentIndex(saved_index)
    assert page.static_result is not None and page.result_state=='可显示'

def test_project_reset_drops_previous_region_error(window,tmp_path,app):
    page=window.results_framework.overview
    page.regions.setCurrentIndex(satellite(page));assert page._catalog_notice is not None
    window.session.create('M6状态隔离');window.session.save(tmp_path/'empty.json')
    window.reset_context();window.navigate(6);app.processEvents()
    assert page._catalog_notice is None and page.static_result is None
    assert '不匹配' not in page.result_notice.text()

def test_cache_hit_and_dirty_reload_rederive_same_mismatch(window,app,monkeypatch):
    framework=window.results_framework;page=framework.overview
    page.regions.setCurrentIndex(satellite(page));assert page.result_state=='区域不匹配'
    framework.select_page(0);assert page.result_state=='区域不匹配'
    # The fixture redirects preference writes to tmp_path. Reuse that same
    # project preference on a reload, not V89's historical sidecar selection.
    import leak_risk_desktop.m6_framework as module
    preferences=page.preferences
    monkeypatch.setattr(module,'ViewPreferences',lambda _session:preferences)
    framework.reload();app.processEvents();assert page.result_state=='区域不匹配'
    assert page.static_result is None

def test_continuous_windows_release_timers_figures_and_maps(app):
    """Several windows in one process/event loop, never process-per-case."""
    gc.collect()
    baseline_figures=sum(isinstance(o,Figure) for o in gc.get_objects())
    baseline_timers=sum(isinstance(o,QTimer) and isValid(o) and o.isActive() for o in gc.get_objects())
    for _ in range(3):
        previous_roots=set(app.topLevelWidgets())
        w=TrialMainWindow();w.open_project(PROJECT);w.navigate(6)
        app.processEvents()
        refs=[weakref.ref(w.results_framework.overview.fig),weakref.ref(w.results_framework.dynamic_page.fig)]
        timer=w.trial_tasks.timer
        assert timer.isActive()
        dispose_test_window(w,app,previous_roots)
        assert not isValid(w) and not isValid(timer)
        del w,timer;gc.collect()
        assert all(r() is None for r in refs)
        assert sum(isinstance(o,Figure) for o in gc.get_objects())<=baseline_figures
        assert sum(isinstance(o,QTimer) and isValid(o) and o.isActive() for o in gc.get_objects())<=baseline_timers

def test_existing_steady_result_and_monitor_chart_keep_native_units(window,app,tmp_path):
    f=window.results_framework;p=f.overview
    assert p.static_result is not None and set(p.static_result.layers)=={'gas','h2s'}
    f.tabs.setCurrentIndex(1);f.gas_tabs.setCurrentIndex(0);app.processEvents()
    chart=f.steady_page
    assert chart.overview.static_result is p.static_result
    for key,unit in (('gas','kg/m³'),('h2s','mg/m³')):
        chart.component.setCurrentIndex(chart.component.findData(key));app.processEvents()
        assert p.static_result.layers[key].unit==unit
        assert chart.fig.axes
        # The fixture has no Module-1 monitoring points. Its honest empty
        # message must remain, rather than synthesizing chart bars.
        if not p.context.monitors:assert chart.notice.text()=='尚未设置监测点'

def test_existing_dynamic_frames_curve_and_real_timer_preserved(window,app):
    f=window.results_framework;f.tabs.setCurrentIndex(1);f.gas_tabs.setCurrentIndex(1);app.processEvents()
    p=f.dynamic_page
    assert p.result is not None and len(p._frames())>=2
    frames=p._frames();assert all(a.time_s<b.time_s for a,b in zip(frames,frames[1:]))
    p.timeline.setValue(0);p.speed.setCurrentIndex(p.speed.findData(5.0))
    loop=QEventLoop();guard=QTimer(window);guard.setSingleShot(True)
    p.timer.timeout.connect(loop.quit);guard.timeout.connect(loop.quit)
    p.start();assert p.playing and p.timer.isActive()
    guard.start(p.timer.interval()+1000);loop.exec();guard.stop();p.timer.timeout.disconnect(loop.quit)
    assert p.frame_index==1 and p._current_frame().time_s==frames[1].time_s
    p.stop();assert not p.playing and not p.timer.isActive()
    if p.result.receptors:
        p.receptor.setCurrentIndex(0)
        for key in ('h2s','gas'):
            p.curve_component.setCurrentIndex(p.curve_component.findData(key));p._redraw_curve()
            series,values=p._curve_values(key)
            if values is not None:
                np.testing.assert_array_equal(p.curve_fig.axes[0].lines[0].get_ydata(),series.layers[key])
                assert p.result.units[key] in p.curve_fig.axes[0].get_ylabel()
    f.tabs.setCurrentIndex(0);app.processEvents()
    assert not p.playing and not p.timer.isActive()

def test_module_reentry_and_lazy_loading_keep_cache_without_extra_reload(window,app,monkeypatch):
    f=window.results_framework;calls=[]
    original=f.reload
    def counted(*args,**kwargs):calls.append('reload');return original(*args,**kwargs)
    monkeypatch.setattr(f,'reload',counted)
    context=f.overview.context
    assert f.dynamic_page.reader is None
    for _ in range(3):window.navigate(0);window.navigate(6);app.processEvents()
    assert calls==[] and f.overview.context is context
    f.tabs.setCurrentIndex(1);f.gas_tabs.setCurrentIndex(1);app.processEvents()
    assert f.dynamic_page.reader is not None
